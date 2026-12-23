"""Optional comparison with the installed OpenAI Codex CLI on synthetic data."""

import asyncio
import json
import tempfile
from pathlib import Path

from .agents.roles import INSTRUCTIONS, REPORT
from .models import Diagnosis, Incident


async def investigate(incident: Incident, model: str, packet: list[dict]):
    # A preselected packet allows comparison without asking for any CLI tool permissions.
    with tempfile.TemporaryDirectory() as directory:
        schema = Path(directory) / "schema.json"
        output = Path(directory) / "diagnosis.json"
        schema.write_text(json.dumps(Diagnosis.model_json_schema()))
        args = [
            "codex",
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--disable",
            "shell_tool",
            "--disable",
            "apps",
            "--disable",
            "multi_agent",
            "-c",
            'web_search="disabled"',
            "--output-schema",
            str(schema),
            "--output-last-message",
            str(output),
            "--json",
        ]
        if model:
            args.extend(["--model", model])
        prompt = "\n".join(
            [
                INSTRUCTIONS,
                REPORT,
                "Use only this evidence packet. Do not use tools or access files.",
                json.dumps({"incident": incident.model_dump(mode="json"), "evidence": packet}),
            ]
        )
        proc = await asyncio.create_subprocess_exec(
            *args,
            "-",
            cwd=directory,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(prompt.encode()), timeout=180)
        except (TimeoutError, asyncio.CancelledError) as exc:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise RuntimeError("Codex timed out.") from None
        if proc.returncode or not output.exists():
            # The event stream and stderr may contain the entire incident.
            error = (stdout + stderr).lower()
            if b"usage limit" in error or b"quota" in error:
                raise RuntimeError("Codex usage limit reached.")
            raise RuntimeError("Codex failed. Check login status and CLI version.")
        usage = {}
        for line in stdout.splitlines():
            event = json.loads(line)
            if event.get("type") == "turn.completed":
                usage = event.get("usage") or {}
        return Diagnosis.model_validate_json(output.read_bytes()), usage
