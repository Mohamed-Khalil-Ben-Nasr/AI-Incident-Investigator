"""Shared contracts. Benchmark answers live outside the incident snapshot."""

from datetime import timedelta
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class Incident(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    symptom: str = Field(min_length=1, max_length=1000)
    service: str = Field(min_length=1, max_length=128)
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if not timedelta(0) < self.end - self.start <= timedelta(hours=1):
            raise ValueError("Choose a positive time window of at most one hour.")
        return self


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(pattern=r"^[MLT][A-Za-z0-9_.:/-]{1,160}$")
    kind: Literal["metric", "log", "span"]
    service: str = Field(min_length=1, max_length=128)
    timestamp: AwareDatetime
    summary: str = Field(min_length=1, max_length=2000)
    name: str = Field(default="", max_length=256)
    value: float | None = None
    baseline: float | None = None
    unit: str = Field(default="", max_length=64)
    trace_id: str | None = Field(default=None, max_length=128)
    parent_id: str | None = Field(default=None, max_length=160)
    duration_ms: float | None = Field(default=None, ge=0)
    error: bool = False


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    incident: Incident
    observations: list[Observation] = Field(max_length=1000)

    @model_validator(mode="after")
    def check_provenance(self) -> Self:
        seen = set()
        for row in self.observations:
            if row.id in seen:
                raise ValueError(f"Duplicate evidence ID {row.id}")
            seen.add(row.id)
            if not self.incident.start <= row.timestamp <= self.incident.end:
                raise ValueError(f"{row.id} is outside this incident window")
        return self


class Diagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: str | None
    cause: str
    evidence_ids: list[str]
    alternatives: list[str]
    next_steps: list[str]
    status: Literal["likely", "inconclusive"]


class Report(BaseModel):
    incident: Incident
    diagnosis: Diagnosis
    evidence: list[dict]
    stats: dict
