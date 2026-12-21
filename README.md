# InnerSpark Dark Factory — Exposure

Official entry to the **Starfield Labs × BAND Dark Factory Hackathon 2026**, track **Exposure**.

- **Team:** Rafael López (`@rafagye`), competing solo under the team **InnerSpark Dark Factory** (invite-only, one member).
- **Factory:** three distinct remote Codex seats collaborating in one BAND room: **Lead Server**, **Builder Server**, and **Reviewer Server**.
- **Stages submitted:** `stage-1/ only`.
- **Public repository:** https://github.com/Rafa-Innerchispa/innerspark-dark-factory-2026

## Result at a glance

| Stage | Builder self-check | Independent Reviewer | Submitted |
|---|---|---|---|
| Stage 1 | 8/8 host + isolated on fixed `8027ef6` (self-check) | **ACCEPTED** on `8027ef6`; clean clone isolated 8/8 + contract probes | Yes |

Stage 2 was implemented by Builder and pushed as `55f0bad` after Stage 1 closed. Builder's final isolated run on that commit passed Stage 1 8/8 and Stage 2 12/12, but independent Reviewer acceptance was not completed before the operator paused the run to conserve model credits. Stage 2 is therefore excluded from the submitted tree and is not claimed.

The shipped checks are only a small fraction of the graded suite. The band implemented from the full specification, and the limitations of what has actually been demonstrated are stated below and in [`FACTORY.md`](FACTORY.md).

## The run in one paragraph

At **14:48:27 UTC on 21 December 2026**, Rafael sent the only human message into a new BAND room named **InnerSpark Official Dark Factory Run - Exposure**. The room was fresh, the result repository was empty, and the dedicated runtime's consolidated memory was empty. Lead Server opened only Stage 1, handed Builder Server the complete task and the complete 314-line Stage 1 specification in two numbered messages, and later handed the exact committed revision to Reviewer Server. Reviewer Server reproduced the work independently. No human hints, approvals, corrections, or reruns were sent after the dispatch. The full unedited room export is [`room.json`](room.json).

## How to read this repository

| Path | What it is | Who produced it |
|---|---|---|
| `README.md` | Team, track, status, and reading guide. | Rafael / operator, after the run |
| [`FACTORY.md`](FACTORY.md) | Stand-alone description of the factory: seats, setup, mandates, workflow, design choices, measured cost, failure handling, and limits. | Rafael / operator, after the run |
| `mandates/` | One generic standing mandate per real remote seat, named after the seat and starting with its effective harness, model, and effort. | Operator from the configured roles; unchanged in substance during the run |
| `room.json` | Official **Download full session** export from the BAND console for the submitted room, saved unchanged. | BAND |
| `usage.json` | Token counts per model read from the dedicated Codex session logs by the supplied `harness usage` command. No transcript is included. | Harness |
| `stage-1/` | Complete Stage 1 service: `Dockerfile`, `RUN.md`, and dependency-free Python source. | Builder Server only |


All commits under `stage-1/` (and any later stage folder listed above) are the seats' commits. Their history has not been amended, squashed, rebased, or rewritten. Root documentation and submission metadata were added by Rafael/operator after the autonomous work; no human edited the service implementation.

## Run Stage 1

From the repository root, follow [`stage-1/RUN.md`](stage-1/RUN.md). In short:

```sh
docker build -t innerspark-exposure-stage1 ./stage-1
docker run --rm -e PORT=8000 -p 8000:8000 innerspark-exposure-stage1
curl -fsS http://127.0.0.1:8000/health
```

The image needs no outbound network at run time. It stores state under `/data`, which survives a container restart.

## Reproduce the verification

Use the official kickoff checkout at commit `eaa253c6a54a2c5bb65bc094519f5508f76f1979` and its prepared `.venv`:

```sh
.venv/bin/python -m harness check /path/to/this/clean/clone --track exposure
.venv/bin/python -m harness run --track exposure \
  --repo /path/to/this/clean/clone --stage 1 --mode isolated \
  --out /path/to/a/new/output-directory
```

On the final accepted revision `8027ef6b7e137d336aa8f67fa8ac5712deb3c27d`, Reviewer Server observed:

- `stage 1: pass`, `claimed stage: 1 on the shipped checks`, 8/8 checks from a fresh detached clean clone in isolated Docker mode; the expected Stage 2 overshoot probe failed.
- Seven direct authorization-order probes passed: `401 unauthenticated`, `403 forbidden`, `422 validation_failed` only after authorization, and `404 not_found` for authorized unknown IDs.
- A seeded 30-day simulator quarter (50 deployments, 5 teams, 20 packages, 100 advisories) passed 950 calls with 0.2341 s slowest observed request and no audit divergence.
- A restart preserved state and replay of a stored `409 stale_time` refusal; reuse of the same key with another body remained `409 idempotency_key_reuse`.
- An invalid signed import returned `422 validation_failed` without changing state; reset replacement and a valid export/import round-trip restored the exact exported state.

Builder Server's own host-mode run used the prepared kickoff `.venv` and passed 8/8 on the fixed revision. Reviewer's system `python3` lacked `pytest` for host collection; that environment error and its log are preserved, not hidden. The grading-relevant isolated Docker run passed.

## What was reused

- BAND `0.6.3` for the room, seats, tasks, and official room export.
- Codex `0.179.0`, dedicated to this workspace, with the model and permissions listed in each mandate and in `FACTORY.md`.
- The organisers' kickoff repository, specification, tests, and harness, unchanged.
- The base image `python:3.12-slim` named in `stage-1/Dockerfile`; the service itself uses only the Python standard library.
- No code, conversations, or results from any earlier project, the local Windows seats, or the non-official preparation room were used as product code or as evidence for the submitted run.

## Honest limitations

- **Only Stage 1 is submitted.** No later stage is claimed. The shipped Stage 1 sample is a tiny fraction of the held-back graded suite; Reviewer's targeted probes and seeded simulator reduce risk but do not prove every hidden case.
- **Cost:** the three seats ran on the dedicated ChatGPT-backed Codex login with `gpt-5.6-luna`; this was neither a local model nor Nexus. The supplied harness has no price row for that model, so `usage.json` is unpriced. No dollar cost or credit saving is invented.
- **Host harness environment:** Reviewer's plain system `python3` lacked `pytest`, so its host-mode collection failed and is preserved. Isolated Docker verification, which is how judging runs, passed; Builder's host run with the prepared `.venv` also passed.
- **One process deviation:** during a broad tooling lookup, Reviewer's `rg` output exposed a few lines from a later-stage spec before Stage 1 closed. They were not used in code, requirements, or handoffs; the room log is unedited and the deviation is disclosed in `FACTORY.md`.
