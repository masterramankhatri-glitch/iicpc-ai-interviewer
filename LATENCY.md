# Latency and Resource Report — AI Interviewer (v1.1)

Measured on 2026-12-01 with the organisers' official harness (`python3 -m harness`,
`--cmd` stdio mode) against all six sample candidates from the starter kit, on a
shared cloud VM (1.5 vCPU). The evaluation machine (T4 GPU instance) is faster;
every figure below is far inside the limits, so the conclusions carry over.

## Preparation time per candidate — `start()` (limit: 600 s)

Times are the harness's own `latency.json` values for the full `start` call in
stdio mode, so they include process launch and Python interpreter startup.

| Candidate | start() time |
|---|---|
| candidate_01 | 1.58 s |
| candidate_02 | 1.27 s |
| candidate_03 | 1.51 s |
| candidate_04 | 0.97 s |
| candidate_05 | 1.04 s |
| candidate_06 | 1.05 s |

Worst case is ~0.26% of the 10-minute preparation limit.

## Time per suggestion and per other method (limit: 20 s each)

Maximum observed across all six candidates:

| Method | Max time |
|---|---|
| suggest | 0.0004 s |
| asked | 0.0003 s |
| record | 0.0035 s |
| notes | 0.0003 s |
| report | 0.0005 s |

## Ranking — `rank()` (limit: 600 s)

The harness `rank` run over the six candidates (shared ranking job description)
validated cleanly (valid, no problems). `rank()` is deterministic arithmetic over
the finished reports and completes in milliseconds in-process; the entire batch
of 12 interview runs plus the rank run took ~29 s of wall time end to end.

## Memory and VRAM

- **VRAM: 0 MB.** Version 1 uses no GPU and no machine-learning model at all —
  it is a single Python 3.11 process using only the standard library plus the
  `git` CLI. Nothing is loaded onto the GPU.
- **RAM:** the idle system process (started, `start()` answered with an empty
  repository set) peaks at **15.7 MB RSS** (VmHWM, measured 2026-12-01).
  Repository analysis reads files one at a time and keeps only extracted facts,
  so a full interview session stays in the tens of MB — far below the 30 GB RAM
  limit (and below free Colab's ~12 GB). A full-session peak measurement on the
  sample repositories is still to be recorded: an automated security check
  flagged the extracted sample repositories (they contain third-party code and
  git metadata), so further runs against them are paused pending the
  participant's explicit approval.
- If a local LLM is added in a later version, the threat analysis caps it at
  ~3B parameters, 4-bit quantised, version-pinned: in stdio/Docker mode the
  `start()` clock includes process launch and model load inside the 10-minute
  preparation budget.

## Validation summary (same runs)

All 12 interview runs (6 candidates × own job description and shared ranking job
description) and the rank run finished with exit code 0, `valid: true`, zero
problems and zero warnings. A reproducibility run (`harness repro`) produced
identical briefs, suggestions, feedback, notes and reports across two runs.
