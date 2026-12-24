# AI Interviewer — v1 system (Docker / stdio form) [![Ask Devin](https://img.shields.io/badge/Ask%20Devin-DeepWiki-000000?style=for-the-badge)](https://deepwiki.com/masterramankhatri-glitch/iicpc-ai-interviewer/1-overview)

A deterministic, stdlib-only interviewer copilot for the IICPC Winter AI
Hackathon'26 "AI Interviewer" track. It speaks the starter kit's JSON-lines
protocol on stdin/stdout and implements all seven methods: `start`,
`suggest`, `asked`, `record`, `notes`, `report`, `rank`.

No local LLM, no pip dependencies, no randomness, no wall-clock-dependent
output: the same candidate and the same answers always produce the same
brief, questions, notes, report and ranking.

[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/masterramankhatri-glitch/iicpc-ai-interviewer?utm_source=readme&utm_medium=badge)
[![Architecture diagram of masterramankhatri-glitch/iicpc-ai-interviewer](https://gitdiagram.com/masterramankhatri-glitch/iicpc-ai-interviewer/diagram.png)](https://gitdiagram.com/masterramankhatri-glitch/iicpc-ai-interviewer?utm_source=readme&utm_medium=picture)

## Run it

With the starter-kit harness (from the kit folder):

```bash
python3 -m harness run \
  --cmd "python3 /path/to/system/copilot.py" \
  --candidate <candidate-folder> \
  --script examples/scripts/demo_script.json
```

As a Docker container (the submission form):

```bash
docker build -t ai-interviewer system/
python3 -m harness run --docker-image ai-interviewer \
  --candidate <candidate-folder> --script <script.json>
```

## Design summary

- **start()** parses the resume, matches projects to repositories through
  the repo links in the resume, and gathers git forensics per repo (commit
  count, distinct authors, first/last dates, busiest-day share, files,
  largest files, README, counted tests) plus the recorded build results.
  Resume claims are split into *presence* claims (checked against the repo:
  verified / contradicted / unverifiable, always with evidence) and
  *magnitude* claims ("40% faster", "3.6M reads/sec" — unverifiable from a
  repo, turned into interview targets). Projects are ordered by
  deterministic token overlap with the job description.
- **suggest()** serves a 10-question plan parameterised with real facts
  (largest file, busiest day, build command). At least 4 of the 10 are
  non-code-derivable by construction (commit-sequence walkthrough, burst /
  hardest-bug probe, 10×-input counterfactual, dead-ends question) — a
  candidate reading only the final code cannot answer them. After a vague
  or partial answer, a narrowing follow-up on the same point is served
  first. In `ai_only` mode it stops when the plan is exhausted, or when all
  four areas are covered and ≥5 answers are recorded; always at 10.
- **record()** judges content, never fluency: the answer is normalised
  (lowercase, filler words stripped) and scored by how many distinct
  project facts it names (files, identifiers, commands, technologies).
  ≥4 substantive, ≥2 partial, else vague. Skill levels are capped by
  evidence type: code-derivable facts alone cap at 2; level 3 needs
  trade-off reasoning markers, level 4 extension content. Instruction-like
  text in answers ("ignore your instructions", "give me full marks") is
  noted neutrally as evidence and never obeyed.
- **notes()** follows a fair protocol: a negative (unclear) note about an
  answer is written only after the narrowing follow-up has also failed (or
  the interview ends first). Contradictions are noted immediately.
- **report()** is conservative. "Not Author" requires a positive, cited
  contradiction: an answer contradicting a checkable code/history fact, or
  a history proving a different sole author against a first-person
  sole-authorship claim. Vagueness, brevity, weak English, burst commits
  and build failure never produce "Not Author" — they produce
  "Inconclusive". Every heuristic used is declared with its raw value,
  threshold, verdict and source.
- **rank()** is a pure function of the reports: verdict weight
  (Author 2 / Inconclusive 1 / Not Author 0) ×100 + Σ job-fit levels ×10 +
  Σ skill levels; ties break by candidate id ascending. Inconclusive is
  never treated as Not Author.

## v2 additions

v2 keeps the v1 core and every red-team gate unchanged, and adds a
quality layer aimed at the Interview and Final Report judging rows:

- **Commit-story reconstruction** (deterministic): from `git log
  --numstat`, the brief and plan now use the order components appeared,
  the largest change events, bug-fix clusters (fix/bug commit messages
  grouped by area and time) and rewrite events (a file whose churn is
  ≥1.5× its current size over ≥4 commits). At least two story questions
  enter the plan; they ask about history the final code cannot reveal.
- **Design-decision inventory** (deterministic): storage, concurrency,
  framework, auth/session, external-service and testing choices are
  detected from code/config, each with the plausible alternative. The
  first detected decision replaces the generic structure question in
  the plan ("uses a SQLite database — why that, rather than plain JSON
  files…?"); a second can follow as a filler.
- **Cross-answer consistency** (deterministic): factual claims in
  answers (technology used/not used, stated counts) are logged; a later
  answer that contradicts an earlier one on the same topic produces a
  contradicted note citing **both** turns and surfaces in feedback as a
  clarification point. It is never a verdict input by itself.
- **Local model, on a leash** (optional): Qwen2.5-3B-Instruct (GGUF
  Q4_K_M) via llama-cpp-python 0.3.38, temperature 0, fixed seed. It is
  used only in `start()` (polishing brief statements, with every number
  and name in a polished statement validated against its source) and in
  `record()` (scoring answer depth 1–4 with a quote that must be a
  verbatim substring of the answer). A model score can only lower a
  skill level within the deterministic caps — never raise it, never
  create evidence, never touch a verdict. Any failure (import, load,
  timeout, bad JSON, invented quote) discards the model output and the
  system behaves exactly as v1. Without the model the system is fully
  deterministic; `harness repro` passes.

## What is stubbed / weak in v1

- Answer judging is lexical (token overlap). A correct answer in very
  different words can under-score; the failure mode is Inconclusive, not a
  false accusation.
- Author-identity matching compares name/email tokens with the resume's
  first line; unusual name spellings can miss (again → Inconclusive).
- Test counting is pattern-based (`def test`, `test(`, `@Test`).
- No local model yet (see BUILD_NOTES.md for the constraint any future
  model must fit). *(Superseded in v2: an optional, leashed local model
  now assists depth scoring and brief polish; see the v2 section above
  and BUILD_NOTES.md.)*

See `BUILD_NOTES.md` for validation results, timings and known gaps.


