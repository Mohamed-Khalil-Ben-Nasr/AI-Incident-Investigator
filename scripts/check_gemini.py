"""Isolate Gemini text, function-call and tool-result requests using synthetic data.

Run with uv run --env-file .env python scripts/check_gemini.py.
Only timings, counters and exception types are printed; responses stay private.
"""

import asyncio
import json
import os
import time

import httpx
from openai import AsyncOpenAI

from incident_investigator.agents import GEMINI_MODEL, GEMINI_URL, gemini_interval, pace_requests


async def main():
    model = os.getenv("GEMINI_MODEL", "").strip() or GEMINI_MODEL
    failures = []
    async with AsyncOpenAI(
        api_key=os.environ["GEMINI_API_KEY"],
        base_url=GEMINI_URL,
        max_retries=0,
        timeout=httpx.Timeout(45, connect=10),
        http_client=httpx.AsyncClient(event_hooks={"request": [pace_requests(gemini_interval())]}),
    ) as client:

        async def request(stage, messages, **options):
            start = time.monotonic()
            try:
                response = await client.chat.completions.create(
                    model=model, messages=messages, max_tokens=256, **options
                )
            except Exception as error:
                failures.append(stage)
                chain = []
                cause = error
                while cause is not None and len(chain) < 5:
                    chain.append(type(cause).__name__)
                    cause = cause.__cause__
                print(
                    json.dumps(
                        {
                            "stage": stage,
                            "seconds": round(time.monotonic() - start, 2),
                            "errors": chain,
                            "http_status": getattr(error, "status_code", None),
                        }
                    ),
                    flush=True,
                )
                return None
            print(
                json.dumps(
                    {
                        "stage": stage,
                        "seconds": round(time.monotonic() - start, 2),
                        "finish": response.choices[0].finish_reason,
                        "tokens": response.usage.total_tokens,
                    }
                ),
                flush=True,
            )
            if response.choices[0].finish_reason not in {"stop", "tool_calls"}:
                failures.append(stage)
                return None
            return response.choices[0].message

        await request("text-default", [{"role": "user", "content": "Reply OK."}])
        await request(
            "text-minimal", [{"role": "user", "content": "Reply OK."}], reasoning_effort="minimal"
        )
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "query_metric",
                    "description": "Read a synthetic metric.",
                    "parameters": {
                        "type": "object",
                        "properties": {"service": {"type": "string"}},
                        "required": ["service"],
                        "additionalProperties": False,
                    },
                },
            }
        ]
        messages = [
            {"role": "user", "content": "Call query_metric for payment, then report the value."}
        ]
        message = await request(
            "function", messages, tools=tools, tool_choice="required", reasoning_effort="minimal"
        )
        valid_call = bool(
            message
            and message.tool_calls
            and len(message.tool_calls) == 1
            and message.tool_calls[0].function.name == "query_metric"
        )
        if valid_call:
            try:
                valid_call = json.loads(message.tool_calls[0].function.arguments) == {
                    "service": "payment"
                }
            except (ValueError, TypeError):
                valid_call = False
        if valid_call:
            messages.append(message.model_dump(exclude_none=True))
            for call in message.tool_calls:
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": '{"value": 7}'}
                )
            result = await request("tool-result", messages, tools=tools, reasoning_effort="minimal")
            if result is not None and "7" not in (result.content or ""):
                failures.append("tool-result-value")
        else:
            failures.append("function-arguments")
    print(json.dumps({"status": "failed" if failures else "passed", "failed_checks": failures}))
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
