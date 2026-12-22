# InnerSpark Dark Factory — Exposure

Official entry to the **Starfield Labs × BAND Dark Factory Hackathon 2026**, track **Exposure**.

- **Team:** Rafael López (`@rafagye`), competing solo under the team **InnerSpark Dark Factory** (invite-only, one member).
- **Factory:** the three original remote Codex seats — **Lead Server**, **Builder Server**, **Reviewer Server** — plus **Local Builder p1**, **Local Reviewer**, and the operator/Codex external runtime directing atomic patches. Local Qwen work ran on inneros-5 through vLLM; Stage 4 was built by Builder Server on the dedicated Linux Codex runtime (`gpt-5.6-luna` via ChatGPT-backed Codex login) after Rafael authorized resuming remote seats (Nexus was authorized as an option, but its Windows credential was not transferred to Linux and was not used).
- **Stages present:** `stage-1/` through `stage-4/` are implemented locally. Reviewer Server independently ACCEPTED the exact Stage 4 code revision `310663082594bec86b9fba82ddb674b2581f826f`, which includes the Stage 3 fix.
- **Public repository:** https://github.com/Rafa-Innerchispa/innerspark-dark-factory-2026

## Result at a glance

| Stage | Builder self-check | Independent Reviewer | Submitted |
|---|---|---|---|
| Stage 1 | 8/8 host + isolated on fixed `8027ef6` (self-check) | **ACCEPTED** on `8027ef6`; clean clone isolated 8/8 + contract probes | Yes |
| Stage 2 | 12/12 Stage 2 + 8/8 Stage 1 on `55f0bad`, host and isolated | **ACCEPTED by Local Reviewer** on `55f0bad`; fresh detached clone, isolated 8/8 Stage 1 + 12/12 Stage 2 | Yes |
| Stage 3 | Local harness 6/6 on `ad05667` | ACCEPTED independently as part of code `3106630` | Yes, local |
| Stage 4 | Local harness 6/6 on `3106630` (full run also 8/8, 12/12, 6/6, 6/6) | ACCEPTED independently by Reviewer Server | Yes, local |

Stage 2 was implemented by the original Builder Server and pushed as `55f0bad0757901d4ba38edda2aff57d5eeb01786` after Stage 1 closed. The original paid seats were paused to conserve ChatGPT/Codex credits. After the deadline extension, Rafael authorized a separate local-model Reviewer seat. Local Reviewer cloned the exact commit, executed the isolated harness itself and accepted it. Its acceptance covers the shipped suite and read-only inspection; hidden-suite coverage is not claimed.

The shipped checks are only a small fraction of the graded suite. The band implemented from the full specification, and the limitations of what has actually been demonstrated are stated below and in [`FACTORY.md`](FACTORY.md).

### Current Stage 3–4 status

The final independent Reviewer Server report for exact code `310663082594bec86b9fba82ddb674b2581f826f` is `/home/rlopez/band-work/checks/reviewer-stage4-3106630-isolated-20261222/report.json`: Stage 1 **8/8**, Stage 2 **12/12**, Stage 3 **6/6**, Stage 4 **6/6**, `highest_contiguous=4`, and `claimed_stage=4`; the directed stale-time-before-withdrawn check also passed. The public-clean-clone verification at `f200d0f1694ba934c66531492cdeb96c7c115f5f` is `/home/rlopez/band-work/checks/final-public-f200d0f-1797909203/report.json` with the same counts. These remain shipped checks only; they are not hidden-suite coverage.

Stage 3 is at commit `ad056677d2076c17c933ae7d8c82b5ea0b9f8cad` (including the earlier `0c5c108` implementation and the cross-service import fix), and that fix is part of the accepted Stage 4 code revision `310663082594bec86b9fba82ddb674b2581f826f`. Reviewer Server reproduced a real bug in which Stage 3 rejected a valid independent Stage 2 export because it checked the foreign producer with the local producer; the fix was validated by a Stage 2 → Stage 3 import returning `204`.

Stage 4 is at local commit `310663082594bec86b9fba82ddb674b2581f826f`. It includes amendments and withdrawals, late scans and known/as-of replay, acceptances, ecosystem-aware planning, import floors, same-day `(day,seq)` replay, sanitized advisory responses, and stale-time precedence for withdrawn advisories. A Stage 3 → Stage 4 cross-process import returned `204`.

## The run in one paragraph

At **14:48:27 UTC on 21 December 2026**, Rafael sent the official dispatch into a new BAND room named **InnerSpark Official Dark Factory Run - Exposure**. The room was fresh, the result repository was empty, and the dedicated runtime's consolidated memory was empty. Lead Server opened Stage 1 first, handed Builder Server the complete task and 314-line specification in two numbered messages, and Reviewer Server reproduced the work independently. Reviewer found a real authorization-order defect; Builder fixed it and Reviewer accepted `8027ef6`. Only after that closure did Lead open Stage 2 and hand Builder the complete Stage 2 requirements. Builder pushed `55f0bad`, but Rafael directed the operator to pause the original seats at 15:27:14 UTC to stop ChatGPT/Codex usage before Stage 2 had an independent verdict. After the organisers extended the deadline, the operator added Local Reviewer and assigned it the existing exact commit and complete requirements. Local Reviewer ran the isolated harness itself and accepted `55f0bad` at 16:04:33 UTC. The full unedited room export is [`room.json`](room.json); it discloses both the initial run and this local-model continuation.

## How to read this repository

| Path | What it is | Who produced it |
|---|---|---|
| `README.md` | Team, track, status, and reading guide. | Rafael / operator, after the run |
| [`FACTORY.md`](FACTORY.md) | Stand-alone description of the factory: seats, setup, mandates, workflow, design choices, measured cost, failure handling, and limits. | Rafael / operator, after the run |
| `mandates/` | One generic standing mandate per real BAND seat, named after the seat and starting with its effective harness, model, and effort. | Operator from the configured roles |
| `room.json` | Official **Download full session** export from the BAND console for the submitted room, saved unchanged. | BAND |
| `usage.json` | Token counts per model read from the dedicated Codex session logs by the supplied `harness usage` command. No transcript is included. | Harness |
| `stage-1/` | Complete Stage 1 service: `Dockerfile`, `RUN.md`, and dependency-free Python source. | Builder Server only |
| `stage-2/` | Complete Stage 2 service: the Stage 1 API extended with four ecosystems, shared-slot plans, yanks/freezes, migration and the operations dashboard. | Builder Server only |
| `stage-3/` | Complete Stage 3 service: dependency-aware releases and plans, historical reads, and Stage 2 import compatibility. | Local Qwen Builder/seat work under operator direction; local commit `ad05667` |
| `stage-4/` | Complete Stage 4 service: advisory revisions, late scans, known/as-of replay, accepted risk, import floors and the Stage 3 planning policy. | Builder Server (`gpt-5.6-luna` via ChatGPT-backed Codex); local commit `3106630` |


All commits under `stage-1/` and `stage-2/` are the original Builder seat's commits; no human edited either implementation. Stage 3 was built with Qwen local plus the BAND Local Builder p1 seat under operator direction, and Stage 4 was built by Builder Server on the dedicated Linux Codex runtime (`gpt-5.6-luna`) after resuming the remote seats, with later operator-directed patches. Their histories have not been amended, squashed, rebased, or rewritten. Root documentation, mandates and submission metadata were added by Rafael/operator.

## Run Stage 1

From the repository root, follow [`stage-1/RUN.md`](stage-1/RUN.md). In short:

```sh
docker build -t innerspark-exposure-stage1 ./stage-1
docker run --rm -e PORT=8000 -p 8000:8000 innerspark-exposure-stage1
curl -fsS http://127.0.0.1:8000/health
```

The image needs no outbound network at run time. It stores state under `/data`, which survives a container restart.

## Run Stage 2

Follow [`stage-2/RUN.md`](stage-2/RUN.md). In short:

```sh
docker build -t innerspark-exposure-stage2 ./stage-2
docker run --rm -e PORT=8000 -p 8000:8000 innerspark-exposure-stage2
curl -fsS http://127.0.0.1:8000/health
```

The Stage 2 image is also self-contained, needs no outbound network at run time and includes the browser dashboard served by the same process.

## Run Stage 3 and Stage 4

The later services use the same dependency-free HTTP pattern and persist state under `/data`:

```sh
docker build -t innerspark-exposure-stage3 ./stage-3
docker run --rm -e PORT=8000 -p 8000:8000 innerspark-exposure-stage3

docker build -t innerspark-exposure-stage4 ./stage-4
docker run --rm -e PORT=8000 -p 8000:8000 innerspark-exposure-stage4
```

In each case, `curl -fsS http://127.0.0.1:8000/health` is the readiness check. Runtime outbound networking is not required.

## Reproduce the verification

Use the official kickoff checkout at commit `eaa253c6a54a2c5bb65bc094519f5508f76f1979` and its prepared `.venv`:

```sh
.venv/bin/python -m harness check /path/to/this/clean/clone --track exposure
.venv/bin/python -m harness run --track exposure \
  --repo /path/to/this/clean/clone --stage 1 --mode isolated \
  --out /path/to/a/new/output-directory

.venv/bin/python -m harness run --track exposure \
  --repo /path/to/this/clean/clone --stage 2 --mode isolated \
  --out /path/to/another/new/output-directory
```

On the final accepted revision `8027ef6b7e137d336aa8f67fa8ac5712deb3c27d`, Reviewer Server observed:

- `stage 1: pass`, `claimed stage: 1 on the shipped checks`, 8/8 checks from a fresh detached clean clone in isolated Docker mode; the expected Stage 2 overshoot probe failed.
- Seven direct authorization-order probes passed: `401 unauthenticated`, `403 forbidden`, `422 validation_failed` only after authorization, and `404 not_found` for authorized unknown IDs.
- A seeded 30-day simulator quarter (50 deployments, 5 teams, 20 packages, 100 advisories) passed 950 calls with 0.2341 s slowest observed request and no audit divergence.
- A restart preserved state and replay of a stored `409 stale_time` refusal; reuse of the same key with another body remained `409 idempotency_key_reuse`.
- An invalid signed import returned `422 validation_failed` without changing state; reset replacement and a valid export/import round-trip restored the exact exported state.

Builder Server's own host-mode run used the prepared kickoff `.venv` and passed 8/8 on the fixed revision. Reviewer's system `python3` lacked `pytest` for host collection; that environment error and its log are preserved, not hidden. The grading-relevant isolated Docker run passed.

On Stage 2, Builder Server's own host and isolated runs passed Stage 1 8/8 and Stage 2 12/12 on `55f0bad`. After the deadline extension, Local Reviewer created a fresh detached clone at `official/local-review-55f0bad`, checked out the exact SHA, and executed the isolated harness itself. Its completed report (`checks/reviewer-local-stage2-isolated-20261221-01/report.json`) records `revision: 55f0bad…`, Stage 1 pass 8/8, Stage 2 pass 12/12, `highest_contiguous: 2`, `claimed_stage: 2`, and the expected Stage 3 overshoot failure. It reported: “I accept the implementation… Only the shipped test suite was run; no hidden-suite coverage is claimed.”

The final public-clean-clone run passed all shipped checks through Stage 4; its report is `/home/rlopez/band-work/checks/final-public-f200d0f-1797909203/report.json`. Reviewer Server independently ACCEPTED exact code `310663082594bec86b9fba82ddb674b2581f826f`; the independent report is `/home/rlopez/band-work/checks/reviewer-stage4-3106630-isolated-20261222/report.json`. Small directed checks additionally covered accepted exploited risk, same-day close/reopen, freeze stale ordering, advisory sanitization, import floors, and stale-time precedence. These are shipped checks only, not hidden-suite coverage.

## What was reused

- BAND `0.6.3` for the room, seats, tasks, and official room export.
- Codex `0.179.0` as the harness. The original three seats used the dedicated ChatGPT-backed runtime and `gpt-5.6-luna`; Local Reviewer used a separate Codex home and wrapper pointed at vLLM on inneros-5 with `QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ`.
- The organisers' kickoff repository, specification, tests, and harness, unchanged.
- The base image `python:3.12-slim` named in both stage Dockerfiles; each service uses only the Python standard library.
- No code, conversations, or results from any earlier project, the local Windows seats, or the non-official preparation room were used as product code or as evidence for the submitted run.

## Honest limitations

- **Stages 1–4 are implemented locally and the exact Stage 4 revision was independently ACCEPTED.** The final public report passes 8/8, 12/12, 6/6 and 6/6 with `highest_contiguous=4`; it is not hidden-suite coverage. Stage 1 had extensive independent probes and Stage 2 has Local Reviewer acceptance; these facts and the final acceptance do not turn shipped samples into a complete hidden-case audit.
- **Cost:** the regenerated `usage.json` covers 17 Codex sessions from the listed provider homes: 2 `gpt-5.6-luna` sessions and 15 local-Qwen sessions. Both model ids are unpriced by the supplied harness. It does not count direct operator calls to the local Qwen `/v1/chat/completions` endpoint. The counted local-Qwen sessions use the operator's existing vLLM service on inneros-5 rather than ChatGPT/Codex credits (Nexus was not transferred to or used on Linux); hardware, electricity and shared-capacity cost are not monetised here.
- **Local model operating limits:** Qwen3-Coder-30B-A3B AWQ ran in a healthy vLLM service with a configured 262,144-token context ceiling, fp8 KV cache and 0.95 GPU-util setting. The 262K value is a context ceiling, not a speed claim. The operator used persisted Compose configuration and short directed steps; this does not constitute a fully autonomous multi-hour code audit.
- **Host harness environment:** Reviewer's plain system `python3` lacked `pytest`, so its host-mode collection failed and is preserved. Isolated Docker verification, which is how judging runs, passed; Builder's host run with the prepared `.venv` also passed.
- **One process deviation:** during a broad tooling lookup, Reviewer's `rg` output exposed a few lines from a later-stage spec before Stage 1 closed. They were not used in code, requirements, or handoffs; the room log is unedited and the deviation is disclosed in `FACTORY.md`.
