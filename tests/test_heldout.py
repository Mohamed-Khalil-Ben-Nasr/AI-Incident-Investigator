"""Guard the held-out fixtures without teaching the investigator their answers."""

import json
from collections import Counter
from pathlib import Path

from incident_investigator.models import Snapshot

DATA = Path("benchmarks/heldout")
LABELS = json.loads((DATA / "incidents.json").read_text())


def test_dataset_is_separate_and_complete():
    files = [row["file"] for row in LABELS]
    assert Counter(row["status"] for row in LABELS) == {"likely": 20, "inconclusive": 12}
    assert len(set(files)) == len(files)
    assert set(files) == {p.name for p in (DATA / "snapshots").glob("*.json")}
    assert set(files).isdisjoint(p.name for p in Path("examples/incidents").glob("*.json"))
    snapshots = [json.loads((DATA / "snapshots" / name).read_text()) for name in files]
    assert len({s["incident"]["symptom"] for s in snapshots}) == len(files)


def test_labels_reference_observations_without_leaking_into_snapshot():
    for label in LABELS:
        raw = (DATA / "snapshots" / label["file"]).read_text()
        # Snapshot and both of its nested schemas reject unknown fields.
        snapshot = Snapshot.model_validate_json(raw)
        assert label["rationale"].strip() and label["rationale"] not in raw
        if label["status"] == "inconclusive":
            assert label["service"] is None
            assert not label["signals"] and not label["keywords"]
            continue
        observations = {obs.id: obs for obs in snapshot.observations}
        assert label["service"] and label["signals"] and label["keywords"]
        for signal in label["signals"]:
            assert observations[signal].service == label["service"], label["file"]
        for word in label["keywords"]:
            assert word.strip() and word.casefold() == word
