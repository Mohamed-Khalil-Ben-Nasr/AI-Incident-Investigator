"""Compare fixed evidence, one OpenAI agent and a team of specialists."""

import asyncio
import json
import os
import sys

from openai import AsyncOpenAI
from opentelemetry import trace

from incident_investigator.models import Diagnosis, Incident

from .roles import INSTRUCTIONS, REPORT, SPECIALISTS, Finding, Role, lead

TIMEOUT_SECONDS = 180
MAX_OUTPUT_TOKENS = 4096
TRACER = trace.get_tracer(__name__)


def _usage(stats) -> dict[str, int]:
    # The direct API returns usage for one response. The SDK counts every model turn.
    return {
        "requests": getattr(stats, "requests", 1),
        "input_tokens": stats.input_tokens,
        "output_tokens": stats.output_tokens,
    }


async def _fixed(client: AsyncOpenAI, model: str, prompt: str) -> tuple[Diagnosis, dict]:
    """The baseline sees exactly one evidence packet and cannot request more data."""
    response = await client.responses.parse(
        model=model,
        instructions=INSTRUCTIONS + "\n" + REPORT,
        input=prompt,
        text_format=Diagnosis,
        max_output_tokens=MAX_OUTPUT_TOKENS,
        store=False,
    )
    if response.status != "completed" or response.output_parsed is None:
        raise ValueError("Missing or incomplete diagnosis.")
    return response.output_parsed, _usage(response.usage)


async def _delegate(
    client: AsyncOpenAI, model: str, role: Role, server_args: list[str], prompt: str
) -> tuple[Diagnosis | Finding, dict]:
    from agents import Agent, ModelSettings, OpenAIResponsesModel, RunConfig, Runner
    from agents.mcp import MCPServerStdio, create_static_tool_filter

    # Every role gets a separate MCP session. Only the retrieval backend needs
    # extra environment variables. The model API key stays with the parent.
    keys = ("PINECONE_API_KEY", "PINECONE_INDEX_HOST", "PINECONE_NAMESPACE")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    async with MCPServerStdio(
        name="incident",
        params={"command": sys.executable, "args": server_args, "env": env},
        cache_tools_list=True,
        client_session_timeout_seconds=30,
        tool_filter=create_static_tool_filter(allowed_tool_names=list(role.tools)),
    ) as server:
        agent = Agent(
            name=role.name,
            instructions=INSTRUCTIONS + "\n" + role.task,
            model=OpenAIResponsesModel(model=model, openai_client=client),
            # Require one observation before a report. The SDK resets tool_choice
            # to automatic after that first call so the role can finish early.
            model_settings=ModelSettings(
                store=False,
                max_tokens=MAX_OUTPUT_TOKENS,
                tool_choice="required",
                parallel_tool_calls=False,
            ),
            mcp_servers=[server],
            output_type=role.output,
        )
        # Keep raw telemetry out of the SDK's hosted traces.
        result = await Runner.run(
            agent, prompt, max_turns=role.turns, run_config=RunConfig(tracing_disabled=True)
        )
        return role.output.model_validate(result.final_output), _usage(result.context_wrapper.usage)


async def investigate(
    incident: Incident,
    provider: str,
    mode: str,
    model: str,
    server_args: list[str],
    context: list[dict],
) -> tuple[Diagnosis, dict]:
    """Keep each specialist's context separate and account for every model turn."""
    if provider != "openai" or mode not in {"fixed", "single", "multi"}:
        raise ValueError("Choose openai and fixed, single or multi mode.")
    if not model.strip() or not os.getenv("OPENAI_API_KEY", "").strip():
        raise ValueError("Set OPENAI_API_KEY and supply an OpenAI model ID.")

    usage = {}
    packet = {"incident": incident.model_dump(mode="json")}

    async def run(role: Role | None = None) -> Diagnosis | Finding:
        name = role.name if role else "fixed"
        # Provider exceptions can contain raw input. Record only counters in spans.
        with TRACER.start_as_current_span(
            f"agent.{name}", record_exception=False, set_status_on_exception=False
        ) as span:
            prompt = json.dumps(packet)
            try:
                if role:
                    result, stats = await _delegate(client, model, role, server_args, prompt)
                else:
                    result, stats = await _fixed(client, model, prompt)
            except Exception:
                span.set_status(trace.StatusCode.ERROR)
                raise
            usage[name] = stats
            span.set_attributes(stats)
            return result

    try:
        async with (
            asyncio.timeout(TIMEOUT_SECONDS),
            AsyncOpenAI(max_retries=1, timeout=45) as client,
        ):
            if mode == "fixed":
                packet["evidence"] = context
                report = await run()
            else:
                if mode == "multi":
                    # TaskGroup joins all three branches and cancels siblings on failure.
                    async with asyncio.TaskGroup() as group:
                        tasks = {r.name: group.create_task(run(r)) for r in SPECIALISTS}
                    packet["findings"] = {
                        name: task.result().model_dump() for name, task in tasks.items()
                    }
                report = await run(lead(multi=mode == "multi"))
            diagnosis = Diagnosis.model_validate(report)
    except TimeoutError:
        raise RuntimeError(f"Investigation exceeded {TIMEOUT_SECONDS} seconds.") from None
    except Exception as error:
        # A raw API error can include rejected evidence, prompt text or credentials.
        while isinstance(error, ExceptionGroup):
            error = error.exceptions[0]
        raise RuntimeError(
            f"OpenAI investigation failed ({type(error).__name__}). "
            "Check API credentials, model access, MCP connectivity and run limits."
        ) from None

    totals = {
        key: sum(row[key] for row in usage.values())
        for key in ("requests", "input_tokens", "output_tokens")
    }
    return diagnosis, {**totals, "roles": usage}
