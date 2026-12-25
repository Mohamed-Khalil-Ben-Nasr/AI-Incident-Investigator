"""Local dashboard with background AI investigations and server-side credentials."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agents import GEMINI_MODEL
from .engine import InvalidReportError, run
from .guided import Connection, Guided, prepare_index, remove_upload, sources
from .models import Report, Snapshot


@asynccontextmanager
async def lifespan(app):
    app.state.jobs = {}
    app.state.tasks = set()
    yield
    for task in app.state.tasks:
        task.cancel()
    await asyncio.gather(*app.state.tasks, return_exceptions=True)


app = FastAPI(title="Incident Investigator", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")))
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).with_name("dashboard.html"))


@app.get("/examples")
def examples():
    return [
        {"id": file.stem, "snapshot": Snapshot.model_validate_json(file.read_bytes())}
        for file in sorted(Path("examples/incidents").glob("*.json"))
    ]


@app.get("/sample-report", response_model=Report)
def sample_report():
    return Report.model_validate_json(Path("examples/reports/codex.json").read_bytes())


@app.get("/demo-report", response_model=Report)
def demo_report():
    return Report.model_validate_json(Path("examples/reports/demo-codex.json").read_bytes())


@app.post("/capture")
def capture_dashboard(connection: Connection, x_dashboard: Literal["local"] = Header()):
    # A cross-origin HTML form cannot supply this header. Keep CORS disabled.
    return connection.read()


@app.post("/investigate", response_model=Report)
async def investigate(snapshot: Snapshot | Guided):
    with sources(snapshot) as (incident, knowledge):
        await asyncio.to_thread(knowledge.index)
        return await run(incident, knowledge)


@app.get("/configuration")
def configuration():
    # The operator chooses the provider. Browsers never receive credentials.
    provider = os.getenv("INVESTIGATOR_PROVIDER", "gemini")
    if provider not in {"gemini", "openai"}:
        raise HTTPException(503, "Set INVESTIGATOR_PROVIDER to gemini or openai.")
    return {
        "provider": provider,
        "ai_enabled": bool(os.getenv(f"{provider.upper()}_API_KEY", "").strip()),
        "pinecone_enabled": all(
            os.getenv(key, "").strip() for key in ("PINECONE_API_KEY", "PINECONE_INDEX_HOST")
        ),
        "harnesses": ["openai-agents", "antigravity"]
        if provider == "gemini"
        else ["openai-agents"],
    }


async def investigate_agent(job, snapshot, provider, mode, harness, retrieval):
    try:
        async with asyncio.timeout(1200):
            with sources(snapshot, retrieval) as (incident, knowledge):
                try:
                    job["stage"] = "Indexing runbooks"
                    job["chunks"] = await asyncio.to_thread(prepare_index, knowledge)
                    job["stage"] = "Running agents"
                    report = await run(
                        incident,
                        knowledge,
                        provider=provider,
                        mode=mode,
                        harness=harness,
                        model=os.getenv(f"{provider.upper()}_MODEL", "").strip()
                        or (GEMINI_MODEL if provider == "gemini" else ""),
                        variant="hybrid" if retrieval == "pinecone" else "bm25",
                    )
                finally:
                    if knowledge.namespace:
                        try:
                            await asyncio.to_thread(remove_upload, knowledge)
                            job["upload_removed"] = True
                        except Exception:
                            job["upload_removed"] = False
                            job["cleanup_namespace"] = knowledge.namespace
            job.update(status="completed", report=report.model_dump(mode="json"))
    except InvalidReportError:
        job.update(status="failed", error="The agent's report failed evidence validation.")
    except TimeoutError:
        job.update(status="failed", error="Investigation exceeded the 20-minute time limit.")
    except Exception as exc:
        if "DailyRateLimitError" in str(exc):
            job.update(
                status="failed", error="Gemini daily quota exhausted. Try after the daily reset."
            )
            return
        if job.get("stage") == "Indexing runbooks":
            job.update(
                status="failed",
                error="Runbook indexing failed. Check the search backend and try again.",
            )
            return
        # Provider exception messages can contain prompts, URLs or credentials.
        job.update(
            status="failed",
            error="AI investigation failed. Check provider quota, credentials and retrieval configuration.",
        )


@app.post("/agent-investigations", status_code=202)
async def start_agent(
    snapshot: Snapshot | Guided,
    mode: Literal["single", "multi"] = "single",
    harness: Literal["openai-agents", "antigravity"] = "openai-agents",
    retrieval: Literal["local", "pinecone"] = "local",
):
    if isinstance(snapshot, Guided) and retrieval == "pinecone" and not snapshot.runbooks:
        raise HTTPException(422, "Add a Markdown guide to use Pinecone.")
    config = configuration()
    if not config["ai_enabled"]:
        raise HTTPException(
            503, "Configure the provider API key on the server and restart with .env loaded."
        )
    if config["provider"] == "openai" and not os.getenv("OPENAI_MODEL", "").strip():
        raise HTTPException(503, "Set OPENAI_MODEL on the server.")
    if harness not in config["harnesses"]:
        raise HTTPException(422, "Antigravity requires the Gemini provider.")
    if retrieval == "pinecone" and not config["pinecone_enabled"]:
        raise HTTPException(503, "Configure Pinecone credentials and index host on the server.")
    jobs = app.state.jobs
    if any(job["status"] == "running" for job in jobs.values()):
        raise HTTPException(409, "An AI investigation is already running. Wait for it to finish.")
    # Keep memory bounded. Reports are temporary and disappear on server restart.
    while len(jobs) >= 20:
        del jobs[next(iter(jobs))]
    job_id = uuid4().hex
    job = jobs[job_id] = {"id": job_id, "status": "running"}
    task = asyncio.create_task(
        investigate_agent(job, snapshot, config["provider"], mode, harness, retrieval)
    )
    app.state.tasks.add(task)
    task.add_done_callback(app.state.tasks.discard)
    return job


@app.get("/agent-investigations/{job_id}")
def agent_status(job_id: str):
    job = app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(
            404, "Investigation not found. It may have expired or the server restarted."
        )
    return job
