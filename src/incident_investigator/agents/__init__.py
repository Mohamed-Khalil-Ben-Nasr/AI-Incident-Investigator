"""Compare fixed evidence, one model agent and a team of specialists."""

import asyncio
import json
import math
import os
import sys

import httpx
from openai import AsyncOpenAI, RateLimitError
from opentelemetry import trace
from pydantic import ValidationError

from incident_investigator.engine import InvalidReportError
from incident_investigator.models import Diagnosis, Incident

from .roles import INSTRUCTIONS, REPORT, SPECIALISTS, Finding, Role, lead

TIMEOUT_SECONDS = 180
MAX_OUTPUT_TOKENS = 4096
TRACER = trace.get_tracer(__name__)
GEMINI_MODEL = "gemini-3.1-flash-lite"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def _quota_ids(body):
    """Inspect only structured quota fields, including list-wrapped errors."""
    if isinstance(body, list):
        for item in body:
            yield from _quota_ids(item)
    elif isinstance(body, dict):
        for key, value in body.items():
            if key in ("quotaId", "quotaMetric", "quota_id", "quota_metric") and isinstance(
                value, str
            ):
                yield value.lower().replace("_", "")
            elif key in ("error", "details", "violations"):
                yield from _quota_ids(value)


def error_kind(error: BaseException) -> str:
    """Keep the quota window if Google identifies it, without logging the response."""
    if isinstance(error, RateLimitError):
        ids = list(_quota_ids(error.body))
        # Both limits can apply. Waiting a minute cannot clear a daily cap.
        if any("perday" in name for name in ids):
            return "DailyRateLimitError"
        if any("perminute" in name for name in ids):
            return "MinuteRateLimitError"
    return type(error).__name__


def gemini_interval() -> float:
    """Conservative pacing; actual quotas depend on the Google project."""
    seconds = float(os.getenv("GEMINI_REQUEST_INTERVAL", "15"))
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("GEMINI_REQUEST_INTERVAL must be a finite nonnegative number.")
    return seconds


def pace_requests(seconds: float):
    # Specialists share this hook, so parallel roles do not burst model requests.
    lock = asyncio.Lock()
    next_request = 0.0

    async def wait(request):
        nonlocal next_request
        async with lock:
            loop = asyncio.get_running_loop()
            await asyncio.sleep(max(0, next_request - loop.time()))
            next_request = loop.time() + seconds

    return wait


def _usage(stats) -> dict[str, int]:
    # The direct API returns usage for one response. The SDK counts every model turn.
    return {
        "requests": getattr(stats, "requests", 1),
        "input_tokens": stats.input_tokens,
        "output_tokens": stats.output_tokens,
    }


async def _fixed(
    client: AsyncOpenAI, model: str, prompt: str, *, gemini: bool = False
) -> tuple[Diagnosis, dict]:
    """The baseline sees exactly one evidence packet and cannot request more data."""
    if gemini:
        response = await client.chat.completions.parse(
            model=model,
            messages=[
                {"role": "system", "content": INSTRUCTIONS + "\n" + REPORT},
                {"role": "user", "content": prompt},
            ],
            response_format=Diagnosis,
            max_tokens=MAX_OUTPUT_TOKENS,
        )
        choice = response.choices[0]
        if choice.finish_reason != "stop" or choice.message.parsed is None:
            raise ValueError("Missing or incomplete diagnosis.")
        return choice.message.parsed, {
            "requests": 1,
            "input_tokens": response.usage.prompt_tokens,
            "output_tokens": response.usage.completion_tokens,
        }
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
    client: AsyncOpenAI,
    model: str,
    role: Role,
    server_args: list[str],
    prompt: str,
    *,
    gemini: bool = False,
) -> tuple[Diagnosis | Finding, dict]:
    from agents import (
        Agent,
        FunctionTool,
        ModelSettings,
        OpenAIChatCompletionsModel,
        OpenAIResponsesModel,
        RunConfig,
        RunHooks,
        Runner,
    )
    from agents.mcp import MCPServerStdio, create_static_tool_filter
    from agents.strict_schema import ensure_strict_json_schema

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
        instructions = INSTRUCTIONS + "\n" + role.task
        observed = False
        evidence_calls = 0

        class ObservationHook(RunHooks):
            async def on_tool_end(self, context, agent, tool, result):
                nonlocal observed, evidence_calls
                if tool.name != "submit_report":
                    observed = True
                    evidence_calls += 1
                    # Reserve the final allowed turn for a report, not more searching.
                    if gemini and evidence_calls >= role.turns - 1:
                        agent.model_settings.tool_choice = "submit_report"

        async def submit(context, arguments):
            return role.output.model_validate_json(arguments).model_dump_json()

        tools = []
        if gemini:
            # A terminal function avoids Google's JSON-mode/function-call conflict.
            # Enable it only after this role has called an evidence tool.
            instructions += "\nFinish by calling submit_report with your complete report."
            tools = [
                FunctionTool(
                    name="submit_report",
                    description="Submit the final validated findings or diagnosis.",
                    params_json_schema=ensure_strict_json_schema(role.output.model_json_schema()),
                    on_invoke_tool=submit,
                    is_enabled=lambda context, agent: observed,
                )
            ]
        agent = Agent(
            name=role.name,
            instructions=instructions,
            model=(OpenAIChatCompletionsModel if gemini else OpenAIResponsesModel)(
                model=model, openai_client=client
            ),
            # Require one observation before a report. The SDK resets tool_choice
            # to automatic after that first call so the role can finish early.
            model_settings=ModelSettings(
                store=None if gemini else False,
                max_tokens=MAX_OUTPUT_TOKENS,
                tool_choice="required",
                parallel_tool_calls=False,
            ),
            mcp_servers=[server],
            output_type=None if gemini else role.output,
            tools=tools,
            reset_tool_choice=not gemini,
            tool_use_behavior={"stop_at_tool_names": ["submit_report"]}
            if gemini
            else "run_llm_again",
        )
        # Keep raw telemetry out of the SDK's hosted traces.
        result = await Runner.run(
            agent,
            prompt,
            max_turns=role.turns,
            run_config=RunConfig(tracing_disabled=True),
            hooks=ObservationHook() if gemini else None,
        )
        output = (
            role.output.model_validate_json(result.final_output)
            if gemini
            else role.output.model_validate(result.final_output)
        )
        return output, _usage(result.context_wrapper.usage)


async def investigate(
    incident: Incident,
    provider: str,
    mode: str,
    model: str,
    server_args: list[str],
    context: list[dict],
    *,
    harness: str = "openai-agents",
) -> tuple[Diagnosis, dict]:
    """Keep each specialist's context separate and account for every model turn."""
    if provider not in {"openai", "gemini"} or mode not in {"fixed", "single", "multi"}:
        raise ValueError("Choose openai or gemini and fixed, single or multi mode.")
    gemini = provider == "gemini"
    if harness == "antigravity":
        if not gemini or mode == "fixed":
            raise ValueError("Antigravity requires Gemini in single or multi mode.")
        try:
            from .antigravity import delegate
        except ImportError:
            raise ValueError("Install Antigravity with uv sync --extra antigravity.") from None
    elif harness != "openai-agents":
        raise ValueError("Unknown agent harness.")
    key_name = "GEMINI_API_KEY" if gemini else "OPENAI_API_KEY"
    if not model.strip() or not os.getenv(key_name, "").strip():
        raise ValueError(f"Set {key_name} and supply a {provider} model ID.")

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
                if role and harness == "antigravity":
                    result, stats = await delegate(client, model, role, server_args, prompt)
                elif role:
                    result, stats = await _delegate(
                        client, model, role, server_args, prompt, gemini=gemini
                    )
                else:
                    result, stats = await _fixed(client, model, prompt, gemini=gemini)
            except Exception:
                span.set_status(trace.StatusCode.ERROR)
                raise
            usage[name] = stats
            span.set_attributes(stats)
            return result

    # Gemini uses Google's Chat Completions endpoint through the same OpenAI SDK.
    # No automatic retries: a free-tier quota failure stops the checkpointed run.
    client_options = {}
    timeout = TIMEOUT_SECONDS
    if gemini:
        client_options = {
            "api_key": os.environ[key_name],
            "base_url": GEMINI_URL,
            "http_client": httpx.AsyncClient(
                event_hooks={"request": [pace_requests(gemini_interval())]}
            ),
        }
        timeout = 600
    try:
        async with (
            asyncio.timeout(timeout),
            AsyncOpenAI(
                max_retries=0 if gemini else 1,
                timeout=90 if gemini else 45,
                **client_options,
            ) as client,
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
        raise RuntimeError(f"Investigation exceeded {timeout} seconds.") from None
    except Exception as error:
        # A raw API error can include rejected evidence, prompt text or credentials.
        while isinstance(error, ExceptionGroup):
            error = error.exceptions[0]
        if isinstance(error, InvalidReportError):
            raise InvalidReportError("The agent failed to produce a valid report.") from None
        if gemini and mode != "fixed":
            from agents import MaxTurnsExceeded

            if isinstance(error, (ValidationError, MaxTurnsExceeded)):
                raise InvalidReportError("The agent failed to produce a valid report.") from None
        # Keep the transport phase (for example ReadTimeout versus ConnectTimeout)
        # without exposing exception messages, request headers or provider bodies.
        kinds = []
        cause = error
        while cause is not None and len(kinds) < 5:
            kinds.append(error_kind(cause))
            cause = cause.__cause__
        raise RuntimeError(
            f"{provider} investigation failed ({' -> '.join(kinds)}). "
            "Check API credentials, model access, MCP connectivity and run limits."
        ) from None

    totals = {
        key: sum(row[key] for row in usage.values())
        for key in ("requests", "input_tokens", "output_tokens")
    }
    return diagnosis, {**totals, "roles": usage}
