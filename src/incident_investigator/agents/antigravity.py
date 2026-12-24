"""Run a role in Google's local Antigravity harness using the same Gemini client."""

import json
import os
import secrets
import sys
import tempfile
from contextlib import asynccontextmanager

from aiohttp import web
from google.antigravity import Agent, LocalOpenAIAgentConfig, policy, types
from openai import AsyncOpenAI
from pydantic import ValidationError

from incident_investigator.engine import InvalidReportError

from . import MAX_OUTPUT_TOKENS
from .roles import INSTRUCTIONS, Role


def stream_reply(reply) -> web.Response:
    """Antigravity reads streaming deltas. Send one complete delta with the original calls."""
    choice = reply.choices[0]
    delta = choice.message.model_dump(exclude_none=True)
    for i, call in enumerate(delta.get("tool_calls", [])):
        call["index"] = i
    frame = {
        "id": reply.id,
        "created": reply.created,
        "object": "chat.completion.chunk",
        "model": reply.model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": choice.finish_reason}],
    }
    return web.Response(
        text=f"data: {json.dumps(frame)}\n\ndata: [DONE]\n\n", content_type="text/event-stream"
    )


class GeminiBridge:
    """Restrict the local harness to one model, role and paced Gemini connection."""

    def __init__(self, client: AsyncOpenAI, model: str, role: Role):
        self.client = client
        self.model = model
        self.role = role
        self.stats = dict(requests=0, input_tokens=0, output_tokens=0)
        self.failure = None

    async def complete(self, request: web.Request) -> web.Response:
        body = await request.json()
        # Check the budget after reading the body. Two overlapping requests
        # must not both reserve the final turn while awaiting their payloads.
        if self.failure or self.stats["requests"] >= self.role.turns:
            raise web.HTTPForbidden()
        if body["model"] != self.model:
            raise web.HTTPForbidden()
        try:
            # Antigravity also advertises MCP resource discovery. The experiment
            # exposes only the same evidence functions as the Agents SDK.
            tools = {t["function"]["name"]: t for t in body["tools"]}
            allowed = [tools[f"mcp_incident_{name}"] for name in self.role.tools]
            if any(m["role"] == "tool" for m in body["messages"]):
                allowed.append(tools["finish"])
            self.stats["requests"] += 1
            choice = "required"
            if self.stats["requests"] == self.role.turns:
                choice = {"type": "function", "function": {"name": "finish"}}
            reply = await self.client.chat.completions.create(
                model=self.model,
                messages=body["messages"],
                tools=allowed,
                tool_choice=choice,
                parallel_tool_calls=False,
                max_tokens=MAX_OUTPUT_TOKENS,
            )
            self.stats["input_tokens"] += reply.usage.prompt_tokens
            self.stats["output_tokens"] += reply.usage.completion_tokens
            return stream_reply(reply)
        except Exception as error:
            # Only the caller sees the failure type. Never proxy a provider error body.
            self.failure = error
            raise web.HTTPBadGateway() from None

    @asynccontextmanager
    async def serve(self):
        # Only a per-role loopback URL is handed to the SDK. It cannot select
        # another provider, request a fallback model or set the upstream headers.
        path = "/" + secrets.token_urlsafe(32) + "/v1"
        app = web.Application()
        app.router.add_post(path + "/chat/completions", self.complete)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1, handler_cancellation=True)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            yield f"http://127.0.0.1:{runner.addresses[0][1]}{path}"
        finally:
            await runner.cleanup()


def configuration(model: str, url: str, role: Role, server_args: list[str], directory: str):
    names = list(role.tools)
    server = types.McpStdioServer(
        name="incident",
        command=sys.executable,
        args=server_args,
        timeout_seconds=30,
        enabled_tools=names,
        force_all_tools_eager=True,
        env={
            k: os.environ[k]
            for k in ("PINECONE_API_KEY", "PINECONE_INDEX_HOST", "PINECONE_NAMESPACE")
            if k in os.environ
        },
    )
    return LocalOpenAIAgentConfig(
        model=model,
        base_url=url,
        app_data_dir=directory,
        workspaces=[directory],
        save_dir=directory,
        env={"GEMINI_API_KEY": "", "GOOGLE_API_KEY": "", "OPENAI_API_KEY": ""},
        capabilities=types.CapabilitiesConfig(
            enabled_tools=[], enable_subagents=False, mcp_max_output_bytes=1048576
        ),
        mcp_servers=[server],
        policies=[
            policy.deny_all(),
            policy.allow(server, names),
            policy.allow(types.BuiltinTools.FINISH),
        ],
        system_instructions=types.CustomSystemInstructions(
            text=INSTRUCTIONS
            + "\n"
            + role.task
            + "\nFinish by calling finish with your complete report."
        ),
        response_schema=role.output,
        retry_config=types.RetryConfig(
            api_retry=types.ModelAPIRetryConfig(max_retries=0),
            model_output_retry=types.ModelOutputRetryConfig(max_retries=0),
        ),
        budget_config=types.BudgetConfig(max_model_calls=role.turns),
    )


async def delegate(
    client: AsyncOpenAI, model: str, role: Role, server_args: list[str], prompt: str
):
    bridge = GeminiBridge(client, model, role)
    with tempfile.TemporaryDirectory() as directory:
        async with bridge.serve() as url:
            config = configuration(model, url, role, server_args, directory)
            try:
                async with Agent(config) as agent:
                    response = await agent.chat(prompt)
                    output = await response.structured_output()
            except Exception:
                if bridge.failure:
                    raise bridge.failure from None
                raise
    if bridge.failure:
        raise bridge.failure from None
    try:
        return role.output.model_validate(output), bridge.stats
    except ValidationError:
        raise InvalidReportError("Antigravity did not finish with the required schema.") from None
