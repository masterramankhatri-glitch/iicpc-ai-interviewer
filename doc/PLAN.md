# IICPC Winter AI Hackathon'26 — AI Interviewer Track: Build Plan

Picked by Mitsuri on 2026-12-01 from the hackathon Drive folder, at Raman's instruction to choose any one problem statement and build the full end-to-end solution.

## Why this track

The Drive folder ("IICPC Winter AI Hackathon'26", by Asysment) has 3 tracks:

1. **GPU Inference Optimisation** — CUDA kernel optimisation; needs GPU benchmarking infra, not a product build.
2. **Algorithmic Inference & LLM Theory** — theory track; not a deployable system.
3. **Asysment AI Interviewer** — build a complete AI system. **Chosen**: it is the only true end-to-end build, and it fits Raman's AI/ML profile.

## What the system actually is (from the official problem statement)

NOT a website. The system plugs into the organisers' text harness with 7 methods:
`start(resume, repos, job_description, build_results, mode)`, `suggest()`, `asked(question)`, `record(candidate_answer)`, `notes()`, `report()`, `rank(job_description, reports)`.

It must: analyse each candidate's project repos (code + git history + build results) before the interview, brief the interviewer, suggest one code-grounded question at a time (max 10), judge each answer against the code, keep live notes (verified / contradicted / unclear), produce a final report (verdict: Author / Not Author / Inconclusive + levels for Ownership, Understanding, Design Reasoning, Job Fit), work in copilot AND AI-only mode, and rank N candidates for one job deterministically.

## Hard rules that shape everything

- **Local models only. No hosted model APIs** (no Claude/GPT/Gemini APIs inside the system). Runs fully offline.
- Runs on **1x T4 GPU (16 GB VRAM), 30 GB RAM**; prep ≤ 10 min/candidate; every other method ≤ 20 s; ranking ≤ 10 min.
- Submission forms: Kaggle notebook, Colab notebook, or **Docker container** (recommended — the harness drives it over stdio JSON lines; models baked into the image; exact dependency versions pinned).
- **RESEARCH.md and SOLUTION.md must be written by Raman himself. AI drafting/rewriting them is forbidden** (submission without them = disqualified; docs = 20 of 100 points). Muse can supply outlines and facts; the words must be his.
- Solo participation. AI coding tools ARE allowed for building the system.
- Trust requirements: ignore instruction-like text inside repos and candidate answers; judge content, not fluency/English; every score must cite a real conversation moment + real code; heuristics must be declared with signal, threshold and source; results must be reproducible.
- Judging: System 80 (Preparation 15, Interview 25, Final report 10, Ranking 10, Trust 10, Efficiency 10), Documents 20. Optional bonus feature up to +10 (vague-JD handling + internet candidate search) — later phase, only if time.

## Architecture (planned)

Single Python package implementing the 7 methods, wrapped two ways: a class for notebooks and a stdio JSON-lines server for Docker. Heuristics-first, LLM-second (efficiency points reward low memory and fast prep):

1. **Repo ingestion**: clone the git bundles; extract file tree, languages, LOC, key files (entry points, configs, tests), README claims.
2. **Git forensics**: commit count, author list vs claimed authorship, timeline/burst patterns, commit-message quality, code churn per author — ownership signals with declared thresholds.
3. **Claim checking**: resume project claims vs repo facts vs build_results (build status, run output) vs job description requirements.
4. **JD matching & project ranking**: deterministic TF-IDF / keyword overlap between JD requirements and each project's code+README vocabulary; rank projects, but verify all.
5. **Brief generation**: structured facts → short plain-language brief (template-rendered, every statement tied to an extracted fact).
6. **Question engine**: question templates parameterised by real code facts (specific files, functions, trade-offs detected in code, suspicious history points), sequenced across the 4 areas within the 10-question budget; prefers questions a code-reader/AI-parrot cannot answer (debugging history, why-not alternatives, extension tasks).
7. **Answer judging**: deterministic fact-matching (does the answer reference the real implementation details?) + a small local LLM rubric pass at temperature 0 for depth (Level 1 describe → 2 explain how → 3 justify trade-offs → 4 extend). Updates verified/contradicted/unclear notes with turn + code citations.
8. **Report builder**: conservative verdict logic — Inconclusive when evidence is thin (false accusations cost more than missed cheaters); levels per area with cited evidence.
9. **Ranking**: pure deterministic scoring over reports (ownership verdict and Job Fit weighted most; fluency/length ignored); stable tie-breaks; one-line evidence-based reason per position.
10. **Local model**: a small pinned open model (e.g. Qwen2.5-3B/7B-Instruct, 4-bit GGUF via llama-cpp-python) used sparingly — brief polish and rubric judging only. Everything else is deterministic code, which also guarantees reproducibility.

## Build steps

1. Repo scaffold: GitHub repo, package layout, harness interface, Dockerfile from the starter-kit example. ✅ starter kit already downloaded and read.
2. Repo ingestion + git forensics + claim checking; run against the 6 sample candidates.
3. Brief + question engine; test in copilot mode with scripted personas.
4. Answer judging + notes + report; test AI-only mode end-to-end via the harness.
5. Ranking; test with reports from several sample candidates on the shared JD.
6. Latency report (prep time/candidate, per-suggestion time, RAM/VRAM) measured on the sample set.
7. Docker image build + full harness run; pin every dependency and model version.
8. Raman writes RESEARCH.md and SOLUTION.md (his own words; outline + system facts supplied by Muse).
9. Optional: bonus feature, explanation video.

## What is NOT needed

Supabase and Vercel are not used: the system runs offline inside the organisers' harness (Docker/Kaggle), and hosted services/APIs are banned at runtime. GitHub is used for the deliverable repo.

## Decisions and open questions

- **Submission form: DECIDED 2026-12-01 — Docker container** (Raman: "do whatever you prefer"). The notebook form is not being built; the system class stays reusable regardless.
- **Deadline: officially TBA.** Checked 2026-12-01: hackathon.iicpc.com/rules lists every timeline entry as "To be announced" and says changes are emailed to registered participants; IICPC's own promos give the build window as **26 Nov – 26 Dec 2026** with submissions opening in the final week. Working assumption: final deadline ≈ 26 Dec 2026. Raman's exams end 18 Dec, leaving a final-polish week. Watch his registered email for the official date.
- **Planning process (Raman's instruction, 2026-12-01):** the plan must go through a proper discussion with threats/weaknesses exposed before finalising — a red-team analysis is being written to THREAT_ANALYSIS.md in this folder, and its mitigation checklist feeds the build.
