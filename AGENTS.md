# Continuing work in this repository

- Start with `.investigator/HANDOFF.md` when available and `git status --short --branch`. On a fresh clone, read the latest milestone in `PROGRESS.md`. Open only the files needed for the next step.
- Keep the local handoff short and current. Replace it at each checkpoint with the objective, verified state, work in progress, blockers, exact next command and relevant paths. Append significant decisions, results and limitations to `PROGRESS.md`.
- Run `.venv/bin/python scripts/compare_agents.py --status` before resuming a paid comparison. Check the requested scope and previous failures first. Keep keys, raw provider responses and private incident data out of logs and Git.
- Distinguish scripted API tests, deterministic replay, live model calls and captured demo telemetry in every report. Keep implementation and comments easy to explain.
