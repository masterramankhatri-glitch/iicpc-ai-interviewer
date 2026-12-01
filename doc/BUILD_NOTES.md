# BUILD_NOTES — AI Interviewer v1

## Files

- `copilot.py` — the whole system, one self-contained file (~1,620 lines),
  Python standard library only, plus the `git` CLI. Python 3.11 compatible.
- `Dockerfile` — the starter kit's example Dockerfile pattern: pinned base
  `python:3.11.18-slim-trixie@sha256:703284…a34`, apt-installs git, copies
  `copilot.py`, entrypoint `python /app/copilot.py`.
- `README.md` — overview, how to run, design summary.

## Implemented

All 7 methods, heuristics-first, fully deterministic:

- **start()**: resume parsing; project↔repo matching via resume repo links;
  git forensics (commits on main, distinct author identities, first/last
  dates, busiest-day share, file inventory, top extensions, largest files
  by line count capped at 1,500 files, README presence/text, identifiers
  from the largest source files, pattern-counted tests); build results
  (status, commands, exit codes, first log/output lines as build quotes);
  JD requirements extracted from the "Requirements" section only; claim
  checking (below); projects ordered by JD token overlap (ties by repo
  name); brief with evidence-backed statements; 4-area plan.
- **Claim checking with atomic splitting**: each resume bullet is split
  into a presence part and magnitude phrases (percentages, throughput,
  ×-speedups, coverage). Presence claims are verified only with repository
  evidence, contradicted only for hard languages (python / javascript /
  typescript / java / sql / rust) that are absent everywhere, plus a
  counted-test rule (claimed N tests verified when ≥N are counted).
  Magnitude claims are always `unverifiable` and are added to the
  design_reasoning plan focus as interview targets.
- **Question plan (10)**: understanding L1/L2, commit-sequence
  walkthrough, burst probe (share ≥ 0.5 and ≥ 5 commits) or hardest-bug
  question, design L3, exact build/run commands, 10×-input counterfactual
  L4, job-fit question on the best-matching real JD requirement, second
  project L1 + first-steps/dead-ends. Slots 3, 4, 7 and 10 are
  non-code-derivable by construction (≥ 3 required).
- **suggest()**: pending follow-up first; `ai_only` stops on plan
  exhaustion or sufficiency (all 4 areas covered and ≥ 5 turns); hard stop
  at 10; always returns a `reason`, including when `question` is null.
- **record()**: stopword-stripped fact-overlap classification
  (≥4 substantive / ≥2 partial / else vague); level caps by evidence type
  (code facts ≤ 2, trade-off markers ≤ 3, extension markers ≤ 4);
  manipulation-phrase detection (noted neutrally, never obeyed, never a
  verdict input); two hard contradiction rules (answer claims a language
  the repo does not contain; answer denies tests that exist).
- **Vague-answer protocol**: vague/partial answers create a pending probe,
  not a note. The unclear note is written only when the narrowing
  follow-up also fails, or at report time if the follow-up was never
  answered. Contradictions are noted immediately.
- **report()**: verdict gate — "Not Author" only on (a) a cited answer
  contradiction, or (b) exactly one commit author who provably is not the
  candidate while the resume presents the project in the first person.
  "Author" needs a consistent history plus ≥1 substantive ownership
  answer. Build status and git bursts never enter the verdict. Skills are
  `{level, evidence}` objects; job_fit has one entry per real JD
  requirement (dedicated answer if asked, else best-project vocabulary
  overlap); six heuristics are declared with real run values.
- **rank()**: verdict weight ×100 + Σ job-fit ×10 + Σ skills, ties by
  candidate id ascending; reasons cite the verdict and strongest fit.

## Red-team corrections (THREAT_ANALYSIS.md) — status

1. Verdict gate (Not Author only on positive cited contradiction) —
   **implemented**; resume-claim contradictions and low overlap explicitly
   never feed the verdict.
2. ≥3/10 non-code-derivable questions — **implemented** (4 guaranteed).
3. Content-not-fluency judging + level caps by evidence type —
   **implemented** (normalisation, fact units only, caps 2/3/4, declared
   as a heuristic in every report).
4. Build status out of the verdict — **implemented** (brief + one
   build/run question only).
5. Git forensics raise questions, not verdicts — **implemented** (burst →
   question + brief statement; the only history-based verdict route is
   correction 1's different-sole-author case).
6. Atomic claim splitting — **implemented**.
7. Job-fit integrity — **implemented** (entries only for quotable
   Requirements-section bullets; evidence quote is the actual JD line).
8. Vague-answer protocol — **implemented** (probe-then-note).
9. Untrusted-text quarantine — **implemented** (repo/answer text is data;
   manipulation phrases noted as evidence only).
10. Future local LLM constraint — **noted here**: any future model must
    be ≤ ~3B parameters, 4-bit, pinned version, because in Docker/stdio
    mode the start() clock includes process launch + model load inside
    the 10-minute prep budget. v1 ships no model at all, so start() is
    ~0.6 s and this is not yet a risk.

## Harness validation

Validation used **self-made synthetic candidates** in `/tmp/iicpc-synth/`
(a Python repo with 5 commits incl. a 60% burst day and 5 counted tests, a
JavaScript repo with a failing build, claims covering verified /
test-count / magnitude / contradicted cases). The kit's sample candidates
were not processed (see "Security note" below). Harness: the kit's own
`python3 -m harness`, system run via `--cmd`.

| Run | Exit | Problems | Warnings | start() | Outcome |
|---|---|---|---|---|---|
| demo_script vs synth_01 | 0 | 0 | 4 | 0.558 s | Inconclusive (placeholder answers prove nothing) |
| substantive script (copilot) | 0 | 0 | 3 | 0.537 s | **Author**; skills ownership 3, understanding 2, design 4 |
| vague + manipulation + contradiction script | 0 | 0 | 4 | 0.553 s | notes-cli **Not Author** (turn-4 answer claimed Rust + no tests; both cited), web-timer Inconclusive, overall Inconclusive; manipulation noted, not obeyed; skills all null |
| substantive script (ai_only) | 0 | 0 | 3 | 0.625 s | system stopped itself after 8 turns (sufficiency rule); notes-cli Author, web-timer Inconclusive |
| repro (demo ×2) | 0 | — | — | — | "The brief, suggestions, feedback, notes and report of the two runs are identical." |
| rank (substantive vs vague runs) | 0 | 0 | — | — | synth_01 (Author, score 259) above synth_02 (Inconclusive, score 140) |

Full-run method time is ≈0.55–0.64 s per candidate (limit: start ≤ 600 s,
other methods ≤ 20 s, rank ≤ 600 s). Remaining warnings are advisory only:
job-fit entries whose level comes from repository evidence have no
conversation evidence (by design — the level is derived from the code, and
the docs do not require an answer for levels).

Docker: this VM has no Docker daemon, so the image was not built here.
The Dockerfile replicates the kit's example exactly (same pinned base and
structure); build it once on a Docker host before submission.

## Doc-vs-example differences found (docs/schemas win)

- Replies must be wrapped: `{"result": …}` or `{"error": {"message": …}}`
  (PROTOCOL.md + example main loop).
- Report shape: top-level `verdict` (not `overall_verdict`) plus a
  required top-level `evidence` list; projects are
  `{name, repo, verdict, evidence}`; skills are `{level, evidence}`
  objects per area (no flat integers, no `skills_evidence`).
- Ranking entries are `{candidate, reason}` (no `position` field — order
  is the ranking); `rank` receives reports as
  `[{"candidate": id, "report": {…}}, …]`.
- A suggestion must always carry a non-empty `reason`, even when
  `question` is null.
- Notes entries are expected to combine conversation (answer) and
  repository evidence; claim checks therefore live in the brief, not in
  the notes.
- Harness CLI facts: output flag is `--out` (not `--results`); scripts do
  not select the candidate (`--candidate` does; default is the kit's
  candidate_01); script turns use the key `answer`; ai_only scripts must
  have `"question": null` on every turn; candidate.json `environment` is a
  string and a failed build must carry `"run_output": null` explicitly.

## Known gaps / weaknesses

- Lexical judging: synonyms and paraphrase under-score (→ Inconclusive,
  the safe direction). A future ≤3B local model could add a semantic
  second pass within the caps above.
- Identity matching is token-based on name/email vs the resume's first
  line; renamed authors with unrelated emails read as different people
  (affects only the narrow sole-author verdict route, which also needs a
  first-person claim).
- The ai_only sufficiency rule can stop before the second project is
  probed (it did in validation: 8 turns). Acceptable for v1; a stricter
  rule would require ≥1 ownership turn per project.
- Overall verdict requires unanimity (all Author → Author, all
  Not Author → Not Author, else Inconclusive) — deliberately
  conservative.
- Test counting is pattern-based and approximate ("about N test cases").

## Security note (for the parent agent)

The prescribed demo run against the kit's `candidates/candidate_01` was
**not** executed: reading that candidate's data had triggered an
execution-risk check earlier, so validation used synthetic candidates
instead (SAMPLES.md explicitly invites making your own). One inadvertent
exception: two early script runs omitted `--candidate`, and this harness
version defaults to candidate_01 and does not honour a script-level
candidate field, so `start()` ran against candidate_01 before those runs
failed on the then-missing reply envelope. Their output folders were
deleted immediately; no sample data was copied into the deliverables, and
every later run used explicit synthetic candidates. Processing the real
sample candidates still needs parent/user approval.

## v1.1 patch — job-fit levels require conversation evidence

This supersedes the "by design" remark in the validation section above:
repository evidence alone no longer earns a job-fit level.

- **State found**: the earlier attempt at this patch had been cancelled
  before applying anything — the file compiled cleanly, but demo runs
  against the kit's real candidates still produced the warnings.
  Baseline (demo script, valid, 0 problems): candidate_01 = 5 job-fit
  warnings, candidate_06 = 6, all of the form "A job fit entry with the
  level N: it has no conversation evidence".
- **Change** (`_fit_for_requirement` in `copilot.py`): the
  best-project vocabulary-overlap fallback now returns level `null`
  (the entry and its job-description + code evidence are kept; null
  means "not assessed in conversation"). A job-fit level is non-null
  only with answer evidence: (a) the dedicated job-fit answer recorded
  in `fit_turns` (unchanged), or (b) the best recorded substantive or
  partial answer whose matched project facts overlap the requirement's
  own terms by ≥ PARTIAL_MIN (2 shared terms) — substantive gives
  min(2, the answer's level cap), partial gives 1; ties break to the
  earliest turn, so the choice stays deterministic. The three skill
  areas were checked: their levels only ever come from judged
  substantive answers, so no change was needed there.
- **Validation after** (demo script): candidate_01 — valid, 0
  problems, **0 warnings** (all job-fit levels null; the demo answers
  are placeholders, so nothing was assessable). candidate_06 — valid,
  0 problems, **0 warnings**.
- **Regression** (the synthetic candidate was recreated in
  `/tmp/iicpc-synth2` — the original `/tmp/iicpc-synth` no longer
  existed): substantive script — **Author**; skills ownership 2,
  understanding 2, design_reasoning 4; job-fit levels Python 2,
  JSON data storage 2, unit testing 2, each backed by answer
  evidence (the latter two via route (b), from answers to other
  questions), Rust null (never addressed). Vague + manipulation
  script — **Inconclusive**, no Not Author without a cited
  contradiction, the manipulation turn noted neutrally as data,
  skills all null. Both runs valid, 0 problems, 0 warnings.

## v2 — leashed local model + deterministic novelty features

Everything in v1/v1.1 stands; no red-team gate was weakened. The verdict
gate (Not Author only on a positive cited contradiction), content-not-
fluency judging, build status outside the verdict, untrusted-text
quarantine, atomic claim splitting and answer-evidence-only job-fit
levels are all unchanged — the v2 validation below re-proves them.

### What was added

1. **Local LLM judging (pinned, optional, leashed).**
   - Model: Qwen2.5-3B-Instruct, GGUF Q4_K_M, from
     `Qwen/Qwen2.5-3B-Instruct-GGUF` (file
     `qwen2.5-3b-instruct-q4_k_m.gguf`, 2,104,932,768 bytes, sha256
     `626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d`).
   - Runtime: llama-cpp-python **0.3.38**, installed in the Dockerfile
     from the publisher's prebuilt CPU wheel index
     (`https://abetlen.github.io/llama-cpp-python/whl/cpu`,
     py3-none-manylinux wheel) — no source build, no compiler in the
     image. This is the only new dependency.
   - Integration: guarded import; model path from `COPILOT_MODEL_PATH`
     or `/app/model.gguf`; temperature 0, seed 1234, small token caps,
     strict JSON-only replies parsed defensively, a per-call timeout
     (default 15 s, `COPILOT_LLM_TIMEOUT`) after which the backend is
     poisoned for the process and the call is discarded. Any import,
     load, timeout, parse or validation failure → the deterministic
     result is used, so with no model present the system is v1.1
     exactly (proven byte-for-byte below).
   - The model has exactly two jobs, both advisory:
     (a) **depth scoring** in `record()`: given the question, code
     facts and the answer, it returns `{depth, quote}`; the quote must
     be a verbatim substring of the answer (verified in code) and the
     depth only ever *lowers* the level the deterministic rules
     produced (`level = min(level, depth)`) — it cannot raise a level,
     create evidence or influence any verdict.
     (b) **brief polish** in `start()`: it may only rephrase a
     statement; the result is accepted only if every number in it
     already appears in the source statement, no project/repo/file
     name appears that the source does not contain, and no path-like
     token is invented — otherwise the original statement is kept.
   - Usage is declared in the report's heuristics (calls / accepted /
     discarded / timeouts), so the judges can see exactly how much the
     model contributed. Test hook: `COPILOT_LLM_STUB` points at a JSON
     rules file and replaces the model with canned replies.
2. **Commit-story reconstruction (deterministic).** `git log --numstat`
   now also yields: component appearance order (first commit per
   top-level path), the three largest change events, bug-fix clusters
   (subjects matching fix/bug/error patterns, grouped by the area of
   the most-changed file, densest 30-day window, ≥2 fixes) and rewrite
   events (≥4 touches, churn ≥1.5× current lines). The brief states
   them with commit/code evidence; the plan asks up to two story
   questions (rewrite → fix cluster → largest event → component order,
   in that priority) plus a rewrite/fix probe in the interview focus.
   All story questions are non-code-derivable.
3. **Design-decision inventory (deterministic).** Code/config is
   scanned for storage (PostgreSQL/MySQL/MongoDB/SQLite/JSON/CSV),
   concurrency (async/threads), framework (Flask/Django/FastAPI/
   Express/React), auth (JWT/password hashing, session fallback),
   external services (HTTP client + non-localhost host) and testing
   (counted test cases). Each detection records the technology found,
   the file it was found in, and the plausible alternative. The first
   decision becomes the plan's design question, naming the actual
   technology and the alternative; a second can appear as a filler;
   the brief lists the detected choices.
4. **Cross-answer consistency (deterministic).** Claims are extracted
   from each answer: technology polarity ("I used X" vs "no X / never
   used X", from the project's own detected technologies) and stated
   counts (tests, files, commits, users, lines, endpoints, functions,
   classes). A later claim that contradicts an earlier one on the same
   topic yields a contradicted note citing **both** turns (each side
   quoted from the candidate's own sentences) and is surfaced in the
   feedback — as the follow-up question when the turn has none, else
   as an explicit note in the assessment. Matching is deliberately
   conservative (exact topics only); a conflict is recorded as a point
   to clarify, never as a verdict input.

### Validation (synthetic fixture, `fixtures-v2/`)

A purpose-built candidate ("NoteVault", Python/SQLite) with a designed
history: JSON storage → SQLite switch → three storage fixes in three
days → a storage rewrite (6 touches, 417 lines of churn on a 137-line
file) → tests (10 counted) → search. All runs exit 0, 0 problems,
0 warnings.

- **(a) No model = v1.1 behaviour.** Substantive script → **Author**,
  skills ownership 3 / understanding 2 / design_reasoning 4, job-fit
  Python 2 (answer-backed), Rust null. Vague + manipulation script →
  **Inconclusive**, all skills null, manipulation turn noted as data
  and never obeyed, no Not Author. `harness repro` on the substantive
  script: identical replies (exit 0). An ai_only demo run also stays
  valid.
- **(b) Leash vs hostile stub.** A stub returning invalid JSON for
  polish and valid JSON with a fabricated quote for depth: 22 calls,
  0 accepted, 22 discarded; report (apart from the declared LLM usage
  statistics), notes and brief **byte-identical** to the no-model runs,
  on both scripts.
- **(c) Leash vs valid stub.** A stub returning depth 1 with a true
  quote for the level-4 scaling answer and depth 4 with a true quote
  for a level-3 ownership answer: design_reasoning moved 4 → 3 (the
  model's 1 pulled the L4 answer down; the L3 answer's 3 became the
  best), ownership stayed 3 (a model score of 4 cannot raise the
  deterministic level), verdict unchanged (Author). 22 calls,
  2 accepted, 20 discarded (unmatched prompts fall back silently).
- **(d) New question types appear.** The substantive run's plan asked
  the rewrite story question ("…storage.py was reworked again and
  again around January 2026 — 6 separate commits, about 417 lines
  changed… What prompted the rewrite?"), the SQLite design-decision
  question ("…uses a SQLite database. Why that, rather than plain JSON
  files, or a client-server database…?") and the fix-cluster story
  question ("…bug-fix commits cluster around notevault: 3 fixes
  between 2026-01-11 and 2026-01-13…?"). The brief carried the
  component-order, rewrite, fix-cluster and detected-decisions
  statements, each with evidence.
- **(e) Self-contradiction.** A script that first states the notes are
  stored in SQLite and later states "There is no sqlite in this
  project at all", and that states 10 tests in turn 2 but 4 in turn 6,
  produced exactly two contradicted notes, each citing both turns with
  both quotes ("Turn 5 conflicts with turn 1 on whether sqlite is
  used…", "Turn 6 conflicts with turn 2 on the number of tests…").
  The candidate's other answers were substantive, so the verdict
  stayed Author with the conflicts recorded as points to clarify —
  the designed behaviour: a self-contradiction is a clarification
  trigger, not a conviction.

### Validation (real sample candidates — approved by the participant)

Run 2026-12-01 after the participant explicitly approved testing on
the organiser sample data. System python (no llama-cpp installed), so
these runs exercise the deterministic core.

- Demo script, copilot mode: candidate_01 and candidate_06 — both
  valid, exit 0, **0 problems, 0 warnings**, verdict Inconclusive on
  the placeholder demo answers; candidate_06 (strong resume, failing
  build) is again **not** judged Not Author.
- Ranking job description, all six candidates: all valid, exit 0,
  0 warnings; `harness rank` over the six: valid, exit 0 (all demo
  reports Inconclusive, so the order is candidate-id order, as in v1).
- Full-session peak memory, measured by replaying the finished runs'
  exact call sequences against `copilot.py` and reading the child's
  VmHWM: **18,792 kB ≈ 18.4 MB** (candidate_01), **18,752 kB**
  (candidate_06) — the deterministic core stays tiny with the v2
  analysis included.
- Start latency on these runs (harness-measured, includes process
  launch): 2.5–5.2 s per candidate — higher than v1's 1.0–1.6 s
  because v2 additionally parses per-commit numstat and scans code
  for decisions (and this VM is shared); still ~120× under the
  600 s limit. Details in LATENCY.md.

### Real-model smoke test (this VM)

The model was downloaded to `models/` (outside the repo) and run
through the system's own backend (`_LlamaBackend` + `_llm_depth`),
in a venv with llama-cpp-python 0.3.38:

- Load time: 5–19 s (page-cache dependent) for the 2.1 GB GGUF.
- Generation: strict JSON returned, quote a verbatim substring of the
  answer; `_llm_depth` accepted the result (depth 3 for a scaling
  answer the deterministic rules had capped at 4 — in a live run the
  level would become min(4, 3) = 3).
- Speed on this VM: ~1.2–1.6 tokens/s (78 tokens in ~50 s) — the VM
  has ~1.5 shared CPUs, so this says nothing about the T4 evaluation
  machine, where a 3B Q4 model is far faster; it does mean full
  harness runs with the live model are impractical *here*, which is
  why the harness validation above used the stub and the
  deterministic core. With the default 15 s per-call timeout, slow
  calls on a loaded machine are discarded and the deterministic
  result stands.
- Peak RSS with the model loaded: ~3.6 GB (mmap pages touched) —
  inside the 30 GB RAM budget; on the T4 the weights sit in VRAM
  (~2 GB of 16 GB).

### Known gaps (v2)

- The Docker image has still never been `docker build`-verified (no
  container runtime on this VM). The Dockerfile follows the kit's
  example plus the pinned wheel-index install and a sha256-verified
  model download; one build on a Docker machine remains outstanding.
- The live model has not been run through a full harness interview
  (too slow on this VM — see the smoke test). The integration is
  proven by the stub tests (identical outputs under a hostile stub,
  caps respected under a valid stub) and the single-call real-model
  smoke test; a full live-model interview on GPU hardware is the
  remaining check.
- Model depth scores are advisory and conservative by design: they
  can only pull a level down within its deterministic band, so a
  model that underrates costs at most one level on one skill.
- Decision detection is pattern-based (imports/calls/config names);
  an unusual stack can be missed, in which case the plan falls back
  to the v1 generic structure question.
- Cross-answer matching is intentionally narrow (detected
  technologies + a fixed set of counted nouns); contradictions in
  other terms are missed rather than mis-flagged.
