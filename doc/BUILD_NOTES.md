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
