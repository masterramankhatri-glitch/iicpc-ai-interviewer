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

## v2 addendum (2026-12-01)

Measured on the v2 system, deterministic core (no model loaded), on the
real sample candidates after the participant approved sample-data runs:

- **Full-session peak memory (now recorded):** replaying the finished
  demo runs' exact call sequences against `copilot.py` and reading the
  child process VmHWM gives **18,792 kB ≈ 18.4 MB** (candidate_01) and
  **18,752 kB ≈ 18.3 MB** (candidate_06) — the figure v1.1 had to leave
  open. The v2 analysis (per-commit numstat, decision scan, claims log)
  adds only ~3 MB over the v1.1 idle baseline of 15.7 MB.
- **Start latency:** 2.5–5.2 s per candidate across the eight v2 runs
  (demo + ranking job description; harness-measured, includes process
  launch), vs 1.0–1.6 s for v1.1. The increase is the added per-commit
  numstat parsing and the design-decision code scan, on a shared VM;
  the limit is 600 s, so headroom is ~120×. All other methods stay in
  the millisecond range, as in v1.1.
- **With the local model loaded (optional v2 layer):** Qwen2.5-3B
  Q4_K_M loads in 5–19 s on this VM (inside the 600 s preparation
  budget; in Docker/stdio mode the model is loaded lazily on first
  use, and a load failure simply disables it). Peak RSS with the model
  resident was ~3.6 GB here (CPU, mmap); on the T4 machine the weights
  occupy ~2 GB of the 16 GB VRAM. Per-call generation on this
  CPU-starved VM (~1.5 shared cores) is ~1.2–1.6 tokens/s, so live
  calls here mostly hit the 15 s advisory timeout and are discarded —
  by design the deterministic result stands. On the T4 the same 3B
  model generates orders of magnitude faster; per-call output is
  capped at 160–220 tokens.
