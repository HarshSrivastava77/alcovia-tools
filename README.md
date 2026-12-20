# Alcovia tools

An HTTP tool service for student roadmaps, sessions, progress and support.
Python 3.12+, FastAPI, Pydantic v2; immutable JSON fixtures and a local JSONL journal.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.12+.
From this directory, start one worker:

```sh
uv run python -m app
```

Base URL: `http://127.0.0.1:8000`. First run installs locked dependencies;
runtime needs no keys or network. Optional `.env` settings appear in `.env.example`.

```sh
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run pytest --cov=app --cov-report=term-missing
curl -X POST http://127.0.0.1:8000/reset
```

`GET /tools` describes all eight tools and argument schemas. Call
`POST /tools/<name>` with `{"caller_id":"ST001","role":"teen","args":{...}}`.
Success is `{"ok":true,"data":{...}}`. Errors use the assignment envelope:
HTTP 400 invalid_request, 403 forbidden, 404 not_found, 409 needs_clarification.
Unexpected failures return a safe envelope with HTTP 500.

Decisions and findings:

- Identity is supplied by the trusted calling app. Teens access themselves;
  parents and coaches require reciprocal dataset links. Multiple children and
  both parents work. Unknown/inaccessible session IDs receive the same refusal.
  IDs are case-sensitive at the boundary; surrounding whitespace is trimmed.
- Outputs allowlist fields; contacts and internal notes never leave the service.
  Embedded instructions remain inert. Name matching normalizes case/whitespace.
- `meta.json` fixes time and timezone. ISO offsets/Z compare as instants;
  legacy progress dates and the uniquely matching lowercase reference normalize.
  Upcoming means scheduled and strictly future; past means elapsed, non-cancelled.
  Unfiltered sessions retain recorded statuses, including cancellations.
- Identical sessions collapse; conflicting IDs require clarification. Missing
  roadmaps return not_found; missing progress returns an empty list. A newer log
  explicitly naming a done milestone as pending triggers roadmap clarification.
- FAQs use latest effective visible versions, meaningful keyword ranking and
  coach-only internal entries. Tied contradictory versions are withheld.
- Current rescheduling policy requires 12 hours before both old and new times,
  three successful moves per student per local action month, active enrollment,
  and no overlap for student or mentor. Adjacent intervals are allowed. Winter
  closure recurs December 30–January 3, inclusive, covering entire appointments.
- `actions_log.jsonl` atomically adds one record per success and replays on
  restart. One lock serializes reads, writes and reset. Failed writes preserve
  state. Reset clears the journal and restores fixtures; hashes verify originals.
  Tasks/feedback remain local. Use one process; reset is for local evaluation.
