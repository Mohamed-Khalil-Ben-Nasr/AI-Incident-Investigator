"""Local dashboard. HTTP clients cannot configure backends, file paths, or paid models."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .engine import run
from .knowledge import Knowledge
from .models import Report, Snapshot

app = FastAPI(title="Incident Investigator", version="0.1.0")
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


@app.post("/investigate", response_model=Report)
async def investigate(snapshot: Snapshot):
    knowledge = Knowledge(Path("examples/runbooks"), Path(".investigator/local.db"))
    knowledge.index()
    return await run(snapshot, knowledge)
