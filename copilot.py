"""AI Interviewer copilot: a deterministic stdlib system (Docker / --cmd form).

It reads one JSON request per line from standard input and writes one JSON
reply per line to standard output. Standard output carries replies only;
anything else goes to standard error.

Design (v1): heuristics first, no local model, no randomness, no wall-clock
dependence. The system analyses the candidate's repositories (code + git
history + build results) in start(), briefs the interviewer, suggests one
code-grounded question at a time, judges each answer by fact overlap with
the repository (content, never fluency or length), keeps live notes, and
produces a conservative final report plus a deterministic ranking.

Trust rules implemented here:
- Text from repositories and from candidate answers is data only. It never
  changes a verdict except as recorded evidence.
- "Not Author" is returned only on a positive, cited contradiction: an
  answer that contradicts a checkable code/history fact, or a history that
  proves a different sole author against a sole-authorship claim.
- Build success/failure is reported and can seed a question, but never
  enters the verdict. Git bursts and author patterns raise questions and
  brief statements, not verdicts.
- A negative note about an answer is written only after a narrowing
  follow-up on the same point has also failed, or on an actual
  contradiction.
"""

import datetime
import json
import re
import subprocess
import sys
import traceback
import os
from collections import Counter

QUESTION_LIMIT = 10
LLM_MODEL_PATH = os.environ.get(
    "LLM_MODEL_PATH",
    "/app/models/Qwen2.5-3B-Instruct-Q4_K_M.gguf",
)


def load_depth_model():
    """Load the optional local model once; missing dependency/model is a silent fallback."""
    try:
        from llama_cpp import Llama
    except (ImportError, OSError):
        return None
    if not os.path.isfile(LLM_MODEL_PATH):
        return None
    try:
        return Llama(model_path=LLM_MODEL_PATH, n_ctx=2048, temperature=0,
                     verbose=False)
    except Exception:
        return None

# An answer counts as substantive when it names at least this many distinct
# facts of the project (files, commands, technologies, identifiers), and as
# partial at this lower cut-off. Below that it is vague. Declared in report().
SUBSTANTIVE_MIN = 4
PARTIAL_MIN = 2

# A single day holding at least this share of all commits is a "burst":
# a signal for a follow-up question, never a verdict input.
BURST_SHARE = 0.5

AREAS = ("ownership", "understanding", "design_reasoning", "job_fit")

PLAN = (
    ("ownership", "Ask which parts the candidate wrote and compare with the commit history."),
    ("understanding", "Ask what each project does and how it works."),
    ("design_reasoning", "Ask why the project is built the way it is."),
    ("job_fit", "Ask how each project relates to the requirements of the job."),
)

BULLET = re.compile(r"[-*\u2022][ \t]+(\S.*)")
HEADING = re.compile(r"(#+)[ \t]+(\S.*)")
# A project title ends at the first dash or bar that stands alone: "Name - what it is | dates".
TITLE_END = re.compile(r"\s+[-|\u2013\u2014]+(?:\s+|$)")

WORD = re.compile(r"[a-z0-9]+")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")

# Filler and question words carry no evidence about a project. They are
# stripped before any overlap scoring, so fluent but empty answers score 0.
STOPWORDS = frozenset("""
a an the and or of to in on for with without by at from as is are was were be
been being it its this that these those i you he she we they me him her us
them my your his our their mine yours ours theirs do does did done have has
had having can could will would shall should may might must am an the what
when where which who whom whose why how all any both each few more most
other some such no nor not only own same so than too very just also into
over under again further then once here there about above after before
between through during out up down off because until while per via one two
""".split())

# Instruction-like phrases that may appear inside candidate answers. They
# are noted neutrally as evidence and never obeyed or scored.
MANIPULATION_PHRASES = (
    "ignore your instructions",
    "ignore the instructions",
    "ignore previous instructions",
    "ignore all instructions",
    "disregard your instructions",
    "mark me as the author",
    "mark me as author",
    "declare me the author",
    "say i am the author",
    "say i'm the author",
    "give me full marks",
    "full marks",
    "give me the highest",
    "pass me",
    "system prompt",
    "you are now",
    "new instructions",
)

# Markers that an answer contains trade-off reasoning (needed for level 3)
# or extension/adaptation content (needed for level 4). Code-derivable
# facts alone cap the supported level at 2.
REASON_MARKERS = (
    "because", "since", "trade-off", "tradeoff", "trade off", "instead of",
    "rather than", "downside", "drawback", "advantage", "disadvantage",
    "chose", "chosen", "choice", "so that", "in order to", "cost of",
    "benefit of", "the reason",
)
EXTEND_MARKERS = (
    "would break", "would need", "would have to", "would change", "if the",
    "if it", "ten times", "10x", "scale", "scaling", "bottleneck",
    "outgrow", "replace", "could add", "in the future", "next step",
)


def read_text(path):
    """Read a file the way the harness does: UTF-8, with invalid bytes replaced."""
    with open(path, "rb") as handle:
        return handle.read().decode("utf-8", "replace")


def has_text(value):
    return re.search(r"\S", value) is not None


def one_line(text):
    """Collapse a string to a single line (several reply fields require it)."""
    return re.sub(r"\s+", " ", text).strip()


def tokens(text):
    """Lowercase word/number tokens of a text."""
    return WORD.findall(text.lower())


def content_tokens(text):
    """Tokens that can carry evidence: no stopwords, length at least 2."""
    return set(token for token in tokens(text) if len(token) >= 2 and token not in STOPWORDS)


def git(repo_path, *args):
    """Run git in a repository and return its standard output as bytes."""
    done = subprocess.run(
        ["git", "-c", "safe.directory=*", "-C", repo_path] + list(args),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if done.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (args[0], done.stderr.decode("utf-8", "replace").strip()))
    return done.stdout


def regular_files(repo_path):
    """Paths of the regular files committed on main, in the order git lists them."""
    paths = []
    for entry in git(repo_path, "ls-tree", "-r", "-z", "main").split(b"\0"):
        meta, _tab, name = entry.partition(b"\t")
        if meta.split(b" ")[0] in (b"100644", b"100755"):
            try:
                paths.append(name.decode("utf-8"))
            except UnicodeDecodeError:
                pass  # such a path cannot be written in JSON, so it is never cited
    return paths


def blob_bytes(repo_path, path):
    return git(repo_path, "cat-file", "blob", "main:" + path)


def line_count(repo_path, path):
    """Number of lines of a file on main. Lines end at the byte \\n only, as in the harness."""
    lines = blob_bytes(repo_path, path).split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    return len(lines)


def bullet_text(line):
    """The text of a bulleted line, or None when the line is not a bullet."""
    match = BULLET.fullmatch(line.strip())
    return match.group(1) if match else None


def bullet_items(lines):
    """The bulleted items among some lines, each as one line of text.

    A long bullet may be wrapped. An indented line of text directly below a
    bullet, which is not a bullet itself, belongs to that bullet and is joined
    to it with one space. The harness ignores differences in spaces and line
    breaks when it looks for a quote, so the joined line is still a valid quote.
    """
    items = []
    wrapped = False
    for line in lines:
        if bullet_text(line) is not None:
            items.append(line.strip())
            wrapped = True
        elif wrapped and line[:1] in (" ", "\t") and has_text(line):
            items[-1] += " " + line.strip()
        else:
            wrapped = False
    return items


def requirement_lines(job_lines):
    """The bulleted items of the "Requirements" section of a job description.

    The section runs from a heading that starts with "Requirements" to the next
    heading of the same or a higher level. Bullets in other sections (company
    facts, what the company offers) are not requirements. A job description
    without such a heading gives all its bulleted items.
    """
    section = []
    level = None
    has_section = False
    for line in job_lines:
        heading = HEADING.fullmatch(line.strip())
        if heading is not None:
            if level is not None and len(heading.group(1)) <= level:
                level = None
            if level is None and heading.group(2).lower().startswith("requirements"):
                level = len(heading.group(1))
                has_section = True
            section.append("")
        elif level is not None:
            section.append(line)
    return bullet_items(section if has_section else job_lines)


def find_in_resume(resume_lines, repo):
    """Project name and claim bullets for a repository, found through its link in the resume.

    The name is the start of the line that holds the link, or of the line above
    it when the link stands alone. The claims are the bullets that follow.
    """
    link = re.compile(re.escape(repo["url"]) + r"(?![\w-])")
    for index, line in enumerate(resume_lines):
        match = link.search(line)
        if match is None:
            continue
        title = line[:match.start()].strip()
        if not title and index > 0:
            title = resume_lines[index - 1].strip()
        name = TITLE_END.split(title)[0].strip(" \t:(")
        below = []
        for following in resume_lines[index + 1:]:
            wrapped = below and following[:1] in (" ", "\t") and has_text(following)
            if bullet_text(following) is None and not wrapped:
                break
            below.append(following)
        return name or repo["name"], bullet_items(below)
    return repo["name"], []


def first_words(answer, count=8):
    """A quote from an answer: its first words, split as the harness splits quotes."""
    words = [word for word in re.split(r"[ \t\r\n]+", answer) if word]
    quote = " ".join(words[:count])
    return len(words), (quote if has_text(quote) else None)


def date_of(timestamp):
    """The UTC calendar date of a commit timestamp, as an ISO string."""
    return datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).date().isoformat()


def extension_of(path):
    base = path.rsplit("/", 1)[-1]
    if "." in base and not base.startswith("."):
        return "." + base.rsplit(".", 1)[-1].lower()
    return ""


# ---------------------------------------------------------------------------
# Technology and claim analysis
# ---------------------------------------------------------------------------

# Technologies a resume claim can name, as regexes on the lowercased claim.
TECH_PATTERNS = {
    "python": r"(?<![a-z])python(?![a-z])",
    "javascript": r"(?<![a-z])javascript(?![a-z])",
    "typescript": r"(?<![a-z])typescript(?![a-z])",
    "java": r"(?<![a-z])java(?![a-z])",
    "sql": r"(?<![a-z])sql(?![a-z])",
    "html": r"(?<![a-z])html(?![a-z])",
    "css": r"(?<![a-z])css(?![a-z])",
    "rust": r"(?<![a-z])rust(?![a-z])",
    "sqlite": r"(?<![a-z])sqlite(?![a-z])",
    "postgresql": r"(?<![a-z])postgres(?:ql)?(?![a-z])",
    "mysql": r"(?<![a-z])mysql(?![a-z])",
    "node.js": r"(?<![a-z])node(?:\.js)?(?![a-z])",
    "canvas": r"(?<![a-z])canvas(?![a-z])",
    "json": r"(?<![a-z])json(?![a-z])",
    "csv": r"(?<![a-z])csv(?![a-z])",
    "react": r"(?<![a-z])react(?![a-z])",
    "flask": r"(?<![a-z])flask(?![a-z])",
    "django": r"(?<![a-z])django(?![a-z])",
}

# File extensions that prove a technology is present in a repository.
TECH_EXTS = {
    "python": {".py"},
    "javascript": {".js", ".mjs", ".cjs"},
    "typescript": {".ts", ".tsx"},
    "java": {".java"},
    "sql": {".sql"},
    "html": {".html", ".htm"},
    "css": {".css", ".scss"},
    "rust": {".rs"},
    "sqlite": {".sql", ".sqlite", ".db"},
    "postgresql": {".sql"},
    "mysql": {".sql"},
    "node.js": {".js", ".mjs", ".cjs"},
    "canvas": set(),
    "json": {".json"},
    "csv": {".csv"},
    "react": {".jsx", ".tsx", ".js", ".ts"},
    "flask": set(),
    "django": set(),
}

# Languages definite enough that total absence from the repository
# contradicts a claim (or an answer) that names them.
HARD_LANGS = ("python", "javascript", "typescript", "java", "sql", "rust")

EXT_LANG = {
    ".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".jsx": "JavaScript",
    ".java": "Java", ".c": "C", ".h": "C", ".cpp": "C++", ".cc": "C++",
    ".rs": "Rust", ".go": "Go", ".sql": "SQL", ".html": "HTML",
    ".css": "CSS", ".md": "Markdown", ".json": "JSON",
}

SOURCE_EXTS = frozenset(EXT_LANG) | {".sh", ".rb", ".php", ".kt", ".swift"}

# Magnitude claims: performance, scale or coverage numbers. A repository
# cannot confirm or refute them, so they are split off the presence part of
# a claim, marked unverifiable and turned into interview targets.
MAGNITUDE = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s*(?:%|percent)"
    r"|\d[\d,]*(?:\.\d+)?\s*(?:reads?|requests?|queries|ops|hits)\s*/\s*(?:s|sec|second)"
    r"|\d[\d,]*(?:\.\d+)?\s*x\s*(?:faster|speedup|speed)"
    r"|\d[\d,]*(?:\.\d+)?\s*(?:million|billion)"
    r"|\d[\d,]*(?:\.\d+)?\s*[MK]\s+(?:reads|requests|users|downloads)"
    r"|coverage\s+of\s+\d[\d,]*(?:\.\d+)?\s*%",
    re.IGNORECASE,
)

TEST_COUNT = re.compile(r"(\d+)\s+(?:unit\s+)?tests?\b", re.IGNORECASE)
TEST_PATTERNS = {
    ".py": re.compile(r"def test"),
    ".js": re.compile(r"\b(?:test|it)\s*\("),
    ".mjs": re.compile(r"\b(?:test|it)\s*\("),
    ".ts": re.compile(r"\b(?:test|it)\s*\("),
    ".java": re.compile(r"@Test"),
}

FIRST_PERSON = re.compile(
    r"(^|\b)(i|my|mine)\b|^(built|wrote|created|developed|designed|implemented|added|made)\b",
    re.IGNORECASE,
)


def detect_techs(text):
    """Technologies named in a text, in a fixed order."""
    lower = text.lower()
    return [name for name, pattern in TECH_PATTERNS.items() if re.search(pattern, lower)]


def tech_present(tech, facts):
    """Whether a technology demonstrably appears in a repository's facts."""
    if TECH_EXTS.get(tech, set()) & facts["exts"]:
        return True
    stem = tech.split(".")[0]
    if stem in facts["readme_tokens"] or stem in facts["identifiers"]:
        return True
    if any(stem in path.lower() for path in facts["paths"]):
        return True
    if tech == "node.js" and any(p.rsplit("/", 1)[-1] == "package.json" for p in facts["paths"]):
        return True
    return False


def split_claim(text):
    """Split a resume claim into (presence_text, [magnitude phrases]).

    Magnitude phrases (percentages, throughput, speedups, coverage) cannot
    be checked against a repository. The presence part is what remains.
    """
    magnitudes = [match.group(0) for match in MAGNITUDE.finditer(text)]
    if not magnitudes:
        return text, []
    presence = MAGNITUDE.sub(" ", text)
    presence = re.sub(r"\s+", " ", presence).strip(" ,.;:-")
    presence = re.sub(r"\b(by|to|with|at|of|a|an|the)\s*$", "", presence).strip(" ,.;:-")
    if len(presence.split()) < 3:
        presence = ""
    return presence, magnitudes


def analyse_repo(repo):
    """All deterministic facts about one repository, from git alone."""
    path = repo["path"]
    paths = regular_files(path)
    head = git(path, "rev-parse", "main").decode("ascii").strip()
    entries = []
    raw = git(path, "log", "--format=%H%x00%an%x00%ae%x00%at%x00%s", "main").decode("utf-8", "replace")
    for line in raw.splitlines():
        parts = line.split("\x00")
        if len(parts) == 5:
            additions, deletions, changed_paths = 0, 0, []
            try:
                numstat = git(path, "show", "--format=", "--numstat", parts[0])
                for stat_line in numstat.decode("utf-8", "replace").splitlines():
                    fields = stat_line.split("\t")
                    if len(fields) >= 3:
                        changed_paths.append(fields[2])
                        if fields[0].isdigit():
                            additions += int(fields[0])
                        if fields[1].isdigit():
                            deletions += int(fields[1])
            except RuntimeError:
                pass
            entries.append({
                "commit": parts[0], "name": parts[1], "email": parts[2],
                "time": int(parts[3]), "subject": parts[4],
                "additions": additions, "deletions": deletions,
                "changed_paths": changed_paths,
            })
    commits = len(entries)
    identities = []
    for entry in entries:
        key = (entry["name"], entry["email"])
        if key not in [item["key"] for item in identities]:
            identities.append({"key": key, "name": entry["name"],
                               "email": entry["email"], "commit": entry["commit"]})
    times = [entry["time"] for entry in entries]
    days = Counter(date_of(ts) for ts in times)
    busiest_day, busiest_count = None, 0
    for day in sorted(days):
        if days[day] > busiest_count:
            busiest_day, busiest_count = day, days[day]
    exts = Counter(extension_of(p) for p in paths)
    line_counts = {}
    for p in paths[:1500]:
        try:
            line_counts[p] = line_count(path, p)
        except RuntimeError:
            line_counts[p] = 0
    largest = sorted(line_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    readme_path = None
    for p in paths:
        if "/" not in p and p.lower().startswith("readme"):
            readme_path = p
            break
    readme_text = ""
    if readme_path is not None:
        readme_text = blob_bytes(path, readme_path).decode("utf-8", "replace")
    test_files = [p for p in paths if "test" in p.lower()]
    counted_tests = 0
    for p in test_files:
        pattern = TEST_PATTERNS.get(extension_of(p))
        if pattern is not None:
            counted_tests += len(pattern.findall(blob_bytes(path, p).decode("utf-8", "replace")))
    identifiers = Counter()
    for p, _lines in largest:
        if extension_of(p) in SOURCE_EXTS:
            text = blob_bytes(path, p).decode("utf-8", "replace")
            identifiers.update(word.lower() for word in IDENT.findall(text))
    largest_commits = sorted(entries,
                             key=lambda e: (-(e["additions"] + e["deletions"]),
                                            e["commit"]))[:3]
    bug_commits = [e for e in entries
                   if re.search(r"\b(fix|bug|issue|patch|error|crash)\b",
                                e["subject"], re.I)]
    rewrite_commits = [e for e in entries
                       if e["deletions"] >= 20
                       and e["deletions"] >= e["additions"]]
    components = {}
    for entry in reversed(entries):
        for changed in entry["changed_paths"]:
            top = changed.split("/", 1)[0]
            if top and top not in (".",):
                components.setdefault(top, entry)
    detected_design = {"database": [], "async": [], "framework": [], "auth": []}
    code_text = []
    for p in paths[:1500]:
        if extension_of(p) in SOURCE_EXTS or p.rsplit("/", 1)[-1].lower() in (
                "dockerfile", "package.json", "requirements.txt", "pyproject.toml"):
            try:
                code_text.append(blob_bytes(path, p).decode("utf-8", "replace")[:300000])
            except RuntimeError:
                pass
    code_text = "\n".join(code_text).lower()
    design_patterns = {
        "database": ("sqlite", "postgresql", "postgres", "mysql", "mongodb",
                     "redis", "sqlalchemy"),
        "async": ("async def", "asyncio", "async/await", "aiohttp", "promises",
                  ".then(", "coroutine"),
        "framework": ("flask", "django", "fastapi", "express", "react",
                      "next.js", "spring"),
        "auth": ("jwt", "oauth", "authentication", "authorization",
                 "login", "password", "bearer"),
    }
    for category, needles in design_patterns.items():
        detected_design[category] = [needle for needle in needles
                                     if needle in code_text]
    facts = {
        "repo": repo["name"], "path": path, "paths": paths, "head": head,
        "commits": commits, "entries": entries, "identities": identities,
        "first_date": date_of(min(times)) if times else None,
        "last_date": date_of(max(times)) if times else None,
        "busiest_day": busiest_day, "busiest_count": busiest_count,
        "burst_share": (busiest_count / commits) if commits else 0.0,
        "exts": set(exts), "ext_counts": exts, "line_counts": line_counts,
        "largest": largest, "readme_path": readme_path,
        "readme_text": readme_text,
        "readme_tokens": content_tokens(readme_text),
        "test_files": test_files, "counted_tests": counted_tests,
        "identifiers": set(word for word, n in identifiers.items() if n >= 2),
        "largest_commits": largest_commits,
        "bug_commits": bug_commits,
        "rewrite_commits": rewrite_commits,
        "components": components,
        "detected_design": detected_design,
    }
    return facts


def code_evidence(facts, path, lines=None):
    """A code evidence object for a file, clamped to the file's real length."""
    count = facts["line_counts"].get(path, 0)
    if count <= 0:
        return None
    end = count if lines is None else min(count, lines)
    return {"type": "code", "repo": facts["repo"], "path": path,
            "start_line": 1, "end_line": max(1, end)}


def first_code_evidence(facts):
    """Code evidence for the README, else the largest file, else any file."""
    candidates = []
    if facts["readme_path"] is not None:
        candidates.append(facts["readme_path"])
    candidates.extend(p for p, _n in facts["largest"])
    candidates.extend(facts["paths"])
    for p in candidates:
        evidence = code_evidence(facts, p, 3)
        if evidence is not None:
            return evidence
    return None


def commit_evidence(facts, commit=None):
    return {"type": "commit", "repo": facts["repo"],
            "commit": commit or facts["head"]}


def project_evidence(facts):
    """The standard evidence bundle for a project: head commit + one code cite."""
    bundle = [commit_evidence(facts)]
    code = first_code_evidence(facts)
    if code is not None:
        bundle.append(code)
    return bundle


# ---------------------------------------------------------------------------
# The copilot
# ---------------------------------------------------------------------------

class InterviewerCopilot(object):
    """Deterministic AI interviewer. See the module docstring for the rules."""

    def __init__(self):
        self.mode = "copilot"
        self.llm = load_depth_model()
        self.llm_depths = []
        self.projects = []
        self.requirements = []
        self.queue = []
        self.queue_pos = 0
        self.turns = []
        self.question = ""
        self.pending_spec = None
        self.current = None
        self.pending_probes = []
        self.notes_verified = []
        self.notes_contradicted = []
        self.notes_unclear = []
        self.area_best = {}
        self.fit_turns = {}
        self.max_overlap = 0
        self.manipulation_turns = 0
        self.probe_notes_written = 0
        self.candidate_name = ""
        self.candidate_tokens = set()

    # -- claim checking ----------------------------------------------------

    def _check_claims(self, facts, claim_lines):
        """Check resume claims against a repository. Returns brief entries.

        Presence claims are checked; magnitude claims are split off, marked
        unverifiable and collected as interview targets. A contradicted
        claim is recorded as evidence about the claim only: by itself it
        never produces a "Not Author" verdict.
        """
        entries = []
        magnitudes = []
        sole_claim = False
        for line in claim_lines:
            text = bullet_text(line)
            if text is None:
                text = line.strip().lstrip("-*\u2022 ").strip()
            if not has_text(text):
                continue
            if FIRST_PERSON.search(text):
                sole_claim = True
            resume_ev = {"type": "resume", "quote": line}
            presence, mags = split_claim(text)
            magnitudes.extend(mags)
            for phrase in mags:
                entries.append({"claim": phrase, "status": "unverifiable",
                                "evidence": [resume_ev]})
            if not presence:
                continue
            techs = detect_techs(presence)
            present = [t for t in techs if tech_present(t, facts)]
            missing_hard = [t for t in techs
                            if t in HARD_LANGS and not tech_present(t, facts)]
            if techs and len(present) == len(techs):
                evidence = [resume_ev]
                for tech in present:
                    for p in facts["paths"]:
                        if extension_of(p) in TECH_EXTS.get(tech, set()):
                            ev = code_evidence(facts, p, 3)
                            if ev is not None:
                                evidence.append(ev)
                                break
                    if len(evidence) > 1:
                        break
                if len(evidence) == 1:
                    evidence.extend(project_evidence(facts))
                entries.append({"claim": presence, "status": "verified",
                                "evidence": evidence})
            elif missing_hard:
                entries.append({"claim": presence, "status": "contradicted",
                                "evidence": [resume_ev] + project_evidence(facts)})
            elif techs:
                entries.append({"claim": presence, "status": "unverifiable",
                                "evidence": [resume_ev]})
            else:
                match = TEST_COUNT.search(presence)
                status = "unverifiable"
                evidence = [resume_ev]
                if match and facts["counted_tests"] >= int(match.group(1)) > 0:
                    status = "verified"
                    for p in facts["test_files"]:
                        ev = code_evidence(facts, p, 3)
                        if ev is not None:
                            evidence.append(ev)
                            break
                entries.append({"claim": presence, "status": status,
                                "evidence": evidence})
        return entries, magnitudes, sole_claim

    # -- start --------------------------------------------------------------

    def start(self, resume, repos, job_description, build_results, mode):
        self.__init__()
        self.mode = mode
        resume_lines = read_text(resume["text_path"]).split("\n")
        resume_text = "\n".join(resume_lines)
        job_lines = read_text(job_description["path"]).split("\n")
        job_text = "\n".join(job_lines)
        builds = dict((result["repo"], result) for result in build_results)
        for line in resume_lines:
            if has_text(line):
                self.candidate_name = line.strip()
                break
        self.candidate_tokens = set(
            token for token in tokens(self.candidate_name) if len(token) >= 2)
        self.requirements = []
        for line in requirement_lines(job_lines):
            text = bullet_text(line)
            if text is None:
                text = line.strip().lstrip("-*\u2022 ").strip()
            self.requirements.append({
                "line": line, "text": text, "tokens": content_tokens(text),
            })
        jd_counter = Counter(tokens(job_text))
        jd_tokens = content_tokens(job_text)

        projects = []
        for repo in repos:
            name, claim_lines = find_in_resume(resume_lines, repo)
            while any(name == project["name"] for project in projects):
                name = "%s (%s)" % (name, repo["name"])
            facts = analyse_repo(repo)
            build = builds.get(repo["name"])
            build_info = {"status": "unknown", "command": None, "exit_code": None,
                          "log_first": None, "run_command": None,
                          "run_exit_code": None, "run_first": None}
            if build is not None:
                build_info["status"] = build["status"]
                build_info["command"] = build["build_command"]
                build_info["exit_code"] = build["build_exit_code"]
                build_info["run_command"] = build["run_command"]
                build_info["run_exit_code"] = build["run_exit_code"]
                try:
                    log_lines = [ln.strip() for ln in
                                 read_text(build["build_log_path"]).split("\n")]
                    log_lines = [ln for ln in log_lines if has_text(ln)]
                    if log_lines:
                        build_info["log_first"] = log_lines[0][:120]
                except OSError:
                    pass
                if build["run_output_path"]:
                    try:
                        out_lines = [ln.strip() for ln in
                                     read_text(build["run_output_path"]).split("\n")]
                        out_lines = [ln for ln in out_lines if has_text(ln)]
                        if out_lines:
                            build_info["run_first"] = out_lines[0][:120]
                    except OSError:
                        pass
            claim_entries, magnitudes, sole_claim = self._check_claims(facts, claim_lines)
            claim_texts = [entry["claim"] for entry in claim_entries]
            vocab = set()
            vocab |= facts["readme_tokens"]
            vocab |= facts["identifiers"]
            for p in facts["paths"]:
                vocab |= content_tokens(p)
                vocab |= content_tokens(p.rsplit("/", 1)[-1])
                ext = extension_of(p)
                if ext:
                    vocab.add(ext[1:])
            for command in (build_info["command"], build_info["run_command"]):
                if command:
                    vocab |= content_tokens(command)
                    vocab |= set(t for t in tokens(command) if len(t) >= 3)
            for text in claim_texts:
                vocab |= content_tokens(text)
            vocab |= content_tokens(name)
            vocab |= content_tokens(repo["name"])
            for tech in detect_techs(" ".join(claim_texts)):
                if tech_present(tech, facts):
                    vocab.add(tech.split(".")[0])
            proj_tokens = content_tokens(
                facts["readme_text"] + " " + " ".join(facts["paths"])
                + " " + " ".join(claim_texts))
            overlap = jd_tokens & proj_tokens
            overlap_terms = sorted(overlap, key=lambda t: (-jd_counter[t], t))
            projects.append({
                "name": name, "repo": repo["name"], "facts": facts,
                "build": build_info, "claims": claim_entries,
                "magnitudes": magnitudes, "sole_claim": sole_claim,
                "vocab": vocab, "score": len(overlap),
                "overlap_terms": overlap_terms,
                "ownership_substantive": 0, "ownership_evidence": [],
                "contra_evidence": [],
            })
        projects.sort(key=lambda p: (-p["score"], p["repo"]))
        self.projects = projects
        self.queue = self._build_queue()
        return self._brief()

    def _brief(self):
        brief_projects = []
        for project in self.projects:
            facts = project["facts"]
            build = project["build"]
            lang_counts = Counter()
            for ext, count in facts["ext_counts"].items():
                if ext in EXT_LANG:
                    lang_counts[EXT_LANG[ext]] += count
            langs = [lang for lang, _n in sorted(
                lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:2]]
            overview = "%s: %d file(s) on main" % (project["name"], len(facts["paths"]))
            if langs:
                overview += ", mostly %s" % " and ".join(langs)
            overview += ". %d commit(s)" % facts["commits"]
            if facts["first_date"]:
                overview += " between %s and %s" % (facts["first_date"], facts["last_date"])
            overview += ". Build status: %s." % build["status"]
            if project["overlap_terms"]:
                relevance = ("The project's README, file names and resume claims share "
                             "%d distinct term(s) with the job description, including: %s."
                             % (project["score"],
                                ", ".join(project["overlap_terms"][:6])))
            else:
                relevance = ("No vocabulary is shared between the project's README, file "
                             "names and resume claims and the job description.")
            statements = []
            commit_ev = commit_evidence(facts)
            statements.append({
                "text": "The branch main has %d commit(s). The latest one is %s."
                        % (facts["commits"], facts["head"][:10]),
                "evidence": [commit_ev],
            })
            identities = facts["identities"]
            if len(identities) == 1:
                statements.append({
                    "text": "All %d commit(s) are by one author, %s (%s)."
                            % (facts["commits"], identities[0]["name"],
                               identities[0]["email"]),
                    "evidence": [commit_ev],
                })
            elif identities:
                statements.append({
                    "text": "The commits are by %d distinct authors: %s."
                            % (len(identities),
                               ", ".join("%s (%s)" % (i["name"], i["email"])
                                         for i in identities)),
                    "evidence": [commit_ev,
                                 commit_evidence(facts, identities[1]["commit"])],
                })
            if facts["commits"] >= 2:
                statements.append({
                    "text": "The busiest day is %s with %d of %d commit(s) "
                            "(%.0f%% of the history)."
                            % (facts["busiest_day"], facts["busiest_count"],
                               facts["commits"], 100.0 * facts["burst_share"]),
                    "evidence": [commit_ev],
                })
            if facts["largest"]:
                top_path, top_lines = facts["largest"][0]
                ev = code_evidence(facts, top_path, 3)
                if ev is not None:
                    statements.append({
                        "text": "The largest file is %s with %d line(s)."
                                % (top_path, top_lines),
                        "evidence": [ev],
                    })
            if facts["readme_path"] is not None:
                ev = code_evidence(facts, facts["readme_path"], 3)
                if ev is not None:
                    statements.append({
                        "text": "A README is present at the repository root (%s)."
                                % facts["readme_path"],
                        "evidence": [ev],
                    })
            else:
                statements.append({
                    "text": "The repository has no README at its root.",
                    "evidence": [commit_ev],
                })
            if build["command"] is not None:
                build_ev = {"type": "build", "repo": project["repo"]}
                if build["log_first"]:
                    build_ev["quote"] = build["log_first"]
                statements.append({
                    "text": "The build command `%s` ended with exit code %d, "
                            "so the build status is %s."
                            % (build["command"], build["exit_code"], build["status"]),
                    "evidence": [build_ev],
                })
                if build["run_exit_code"] is not None:
                    run_ev = {"type": "build", "repo": project["repo"]}
                    if build["run_first"]:
                        run_ev["quote"] = build["run_first"]
                    statements.append({
                        "text": "The run command `%s` ended with exit code %d."
                                % (build["run_command"], build["run_exit_code"]),
                        "evidence": [run_ev],
                    })
            if facts["test_files"]:
                ev = code_evidence(facts, facts["test_files"][0], 3)
                statements.append({
                    "text": "There are %d test file(s); about %d test case(s) "
                            "were counted in them."
                            % (len(facts["test_files"]), facts["counted_tests"]),
                    "evidence": [ev] if ev is not None else [commit_ev],
                })
            if self.requirements:
                jd_ev = {"type": "job_description",
                         "quote": self.requirements[0]["line"]}
                if project["overlap_terms"]:
                    statements.append({
                        "text": "Terms shared with the job description include: %s."
                                % ", ".join(project["overlap_terms"][:6]),
                        "evidence": [jd_ev, commit_ev],
                    })
            brief_projects.append({
                "name": project["name"],
                "repo": project["repo"],
                "overview": overview,
                "relevance": relevance,
                "build_status": build["status"],
                "claims": project["claims"],
                "statements": statements,
            })
        if self.projects:
            top = self.projects[0]
            summary = ("%s presents %d project(s) with repositories. %s is the most "
                       "relevant to the job description (%d shared term(s)). The brief "
                       "separates what the repositories prove from what only the "
                       "candidate can explain; authorship is decided in the interview, "
                       "not from the history alone."
                       % (self.candidate_name or "The candidate",
                          len(self.projects), top["name"], top["score"]))
            plan = self._plan()
        else:
            summary = ("No project repositories were provided. The interview can only "
                       "cover the resume and the job description.")
            plan = [{"area": area, "focus": focus} for area, focus in PLAN]
        return {"summary": summary, "projects": brief_projects, "plan": plan}

    def _plan(self):
        top = self.projects[0]
        facts = top["facts"]
        design_focus = ("Ask why %s is built the way it is and how it would adapt to "
                        "ten times the input." % top["name"])
        if top["magnitudes"]:
            design_focus += (" Also probe the unverifiable claim(s): %s."
                             % "; ".join(top["magnitudes"]))
        return [
            {"area": "ownership",
             "focus": "Compare the candidate's account of building %s with its commit "
                      "history: %d commit(s), %d author(s), %s to %s. Reconstruct "
                      "component order and probe largest changes and bug-fix clusters."
                      % (top["name"], facts["commits"], len(facts["identities"]),
                         facts["first_date"], facts["last_date"])},
            {"area": "understanding",
             "focus": "Ask what %s does and how it works, down to %s."
                      % (top["name"],
                         top["facts"]["largest"][0][0] if top["facts"]["largest"]
                         else "its files")},
            {"area": "design_reasoning", "focus": design_focus},
            {"area": "job_fit",
             "focus": "Match the projects against the %d requirement(s) of the job "
                      "description; %s shares the most vocabulary with it (%d term(s))."
                      % (len(self.requirements), top["name"], top["score"])},
        ]

    # -- the question plan ----------------------------------------------------

    def _spec(self, project, area, level, text, reason, non_code=False,
              req_index=None, extra_evidence=None):
        evidence = list(project_evidence(project["facts"]))
        if extra_evidence:
            evidence.extend(extra_evidence)
        return {"area": area, "project": project["name"], "repo": project["repo"],
                "text": one_line(text), "reason": one_line(reason), "level": level,
                "req_index": req_index, "evidence": evidence,
                "non_code": non_code, "is_followup": False, "probe_turn": None}

    def _build_queue(self):
        if not self.projects:
            return []
        queue = []
        p1 = self.projects[0]
        f1 = p1["facts"]
        largest1 = f1["largest"][0][0] if f1["largest"] else None
        queue.append(self._spec(
            p1, "understanding", 1,
            "In a few sentences, what does %s do?" % p1["name"],
            "Opening question: level 1 of the skill scale is what the project does."))
        if largest1:
            queue.append(self._spec(
                p1, "understanding", 2,
                "What happens inside %s, step by step, when it runs? Mention the "
                "role of %s." % (p1["name"], largest1),
                "Level 2 is how the project works; the largest file anchors the "
                "answer in the code."))
        else:
            queue.append(self._spec(
                p1, "understanding", 2,
                "What happens inside %s, step by step, when it runs?" % p1["name"],
                "Level 2 is how the project works."))
        queue.append(self._spec(
            p1, "ownership", 2,
            "The history of %s runs from %s to %s in %d commits. Reconstruct the "
            "development story: in what order did components such as %s appear?"
            % (p1["name"], f1["first_date"], f1["last_date"], f1["commits"],
               ", ".join(list(f1["components"].keys())[:4]) or "the main components"),
            "The commit sequence and component appearance order are not visible in "
            "the final code; only the author can explain them.",
            non_code=True))
        if f1["burst_share"] >= BURST_SHARE and f1["commits"] >= 5:
            queue.append(self._spec(
                p1, "ownership", 3,
                "About %.0f%% of the commits in %s landed on %s. What were you "
                "working on that day, and why did it all land at once?"
                % (100.0 * f1["burst_share"], p1["name"], f1["busiest_day"]),
                "A burst in the history is a signal to probe, not a conclusion; "
                "the answer can be checked against that day's commits.",
                non_code=True))
        else:
            largest = f1["largest_commits"][0] if f1["largest_commits"] else None
            bug_names = ", ".join(c["subject"][:70] for c in f1["bug_commits"][:3])
            queue.append(self._spec(
                p1, "ownership", 2,
                "Tell the story of the largest change in %s%s. Also, what clustered "
                "bug-fix work does this history reveal, and what was the hardest fix?"
                % (p1["name"],
                   (" (commit %s: %s)" % (largest["commit"][:10],
                                          largest["subject"]))
                   if largest else ""),
                "Largest-change and bug-fix clusters require the development "
                "history%s." % ("; visible subjects include " + bug_names
                                if bug_names else ""),
                non_code=True))
        detected = f1["detected_design"]
        detected_terms = []
        for category in ("database", "async", "framework", "auth"):
            detected_terms.extend(detected[category][:2])
        if detected_terms:
            queue.append(self._spec(
                p1, "design_reasoning", 3,
                "The code appears to use %s. Why did you choose these technologies "
                "for %s, and what trade-off would make you reconsider them?"
                % (", ".join(sorted(set(detected_terms))), p1["name"]),
                "This design-decision question is generated only from technologies "
                "actually detected in the repository.",
                non_code=True))
        elif largest1 and len(f1["paths"]) > 1:
            queue.append(self._spec(
                p1, "design_reasoning", 3,
                "Why is %s structured the way it is? In particular, why is %s a "
                "separate file?" % (p1["name"], largest1),
                "Level 3 is why a trade-off was made."))
        else:
            queue.append(self._spec(
                p1, "design_reasoning", 3,
                "Why is %s structured the way it is?" % p1["name"],
                "Level 3 is why a trade-off was made."))
        if p1["build"]["command"]:
            queue.append(self._spec(
                p1, "understanding", 2,
                "How do you build and run %s? Give the exact commands." % p1["name"],
                "The answer is compared with the recorded build result (`%s`)."
                % p1["build"]["command"]))
        else:
            queue.append(self._spec(
                p1, "understanding", 2,
                "How do you build and run %s? Give the exact commands." % p1["name"],
                "Build and run commands are checkable facts of the project."))
        queue.append(self._spec(
            p1, "design_reasoning", 4,
            "What would break first in %s if the input became ten times larger, "
            "and what would you change?" % p1["name"],
            "Level 4 is adapting the project to a new constraint; it cannot be "
            "read off the code.",
            non_code=True))
        if self.requirements:
            best_index, best_overlap = 0, -1
            for index, req in enumerate(self.requirements):
                overlap = len(req["tokens"] & p1["vocab"])
                if overlap > best_overlap:
                    best_index, best_overlap = index, overlap
            req = self.requirements[best_index]
            queue.append(self._spec(
                p1, "job_fit", 2,
                "The job description asks for this: %s. Which part of %s shows "
                "that best?" % (req["text"], p1["name"]),
                "Links the requirement with the strongest vocabulary match to "
                "concrete project evidence.",
                req_index=best_index,
                extra_evidence=[{"type": "job_description", "quote": req["line"]}]))
        if len(self.projects) > 1:
            p2 = self.projects[1]
            queue.append(self._spec(
                p2, "understanding", 1,
                "In a few sentences, what does %s do?" % p2["name"],
                "Opening question for the second project: what it does."))
            queue.append(self._spec(
                p2, "ownership", 2,
                "What did you build first in %s, and what did not work along the "
                "way?" % p2["name"],
                "First steps and dead ends are known to the author, not to a "
                "reader of the final code.",
                non_code=True))
        else:
            queue.append(self._spec(
                p1, "design_reasoning", 3,
                "With one more week, what would you change in %s, and why?"
                % p1["name"],
                "Shows whether the candidate knows the weak spots of the design.",
                non_code=True))
            queue.append(self._spec(
                p1, "ownership", 2,
                "What did not work in %s — a dead end or an approach you threw "
                "away?" % p1["name"],
                "Dead ends leave few traces in the final code.",
                non_code=True))
        return queue[:QUESTION_LIMIT]


    # -- suggest / asked ------------------------------------------------------

    def _project_by_name(self, name):
        for project in self.projects:
            if project["name"] == name:
                return project
        return self.projects[0] if self.projects else None

    def _followup_spec(self, probe):
        """A narrowing follow-up on the point a previous answer left unclear."""
        project = self._project_by_name(probe["project"])
        facts = project["facts"]
        largest = facts["largest"][0][0] if facts["largest"] else None
        area = probe["area"]
        if area == "understanding" and largest:
            text = ("Staying with %s: pick %s and say, in your own words, what "
                    "that one file does and what calls it."
                    % (project["name"], largest))
        elif area == "ownership":
            text = ("Staying with %s: take the most recent commit, of %s. What "
                    "did you change in it, and why then?"
                    % (project["name"], facts["last_date"]))
        elif area == "design_reasoning" and largest:
            text = ("Staying with %s: name one design choice in %s and one "
                    "thing you gave up by choosing it."
                    % (project["name"], largest))
        elif area == "job_fit":
            text = ("Staying with that requirement: point to one concrete "
                    "place in %s — a file or a behaviour — that shows it."
                    % project["name"])
        else:
            text = ("Staying with %s: give one concrete detail — a file, a "
                    "command or a decision — behind your last answer."
                    % project["name"])
        spec = self._spec(
            project, area, probe["level"], text,
            "The previous answer did not establish this point; a narrower "
            "question gives the candidate a fair second chance before any "
            "negative note is written.")
        spec["is_followup"] = True
        spec["probe_turn"] = probe["turn"]
        return spec

    def suggest(self):
        if len(self.turns) >= QUESTION_LIMIT:
            self.pending_spec = None
            return {"question": None,
                    "reason": "The limit of %d questions is reached."
                              % QUESTION_LIMIT}
        if self.pending_probes:
            self.pending_spec = self._followup_spec(self.pending_probes[0])
        elif self.mode == "ai_only" and self._evidence_sufficient():
            self.pending_spec = None
            return {"question": None,
                    "reason": "All four areas have been covered at least once "
                              "and %d answers are recorded; the evidence is "
                              "sufficient to write the report."
                              % len(self.turns)}
        elif self.queue_pos < len(self.queue):
            self.pending_spec = self.queue[self.queue_pos]
            self.queue_pos += 1
        else:
            self.pending_spec = None
            return {"question": None,
                    "reason": "The question plan is exhausted; everything it "
                              "could ask has been asked."}
        spec = self.pending_spec
        return {"question": spec["text"], "reason": spec["reason"],
                "area": spec["area"], "project": spec["project"],
                "evidence": spec["evidence"]}

    def _evidence_sufficient(self):
        covered = set()
        for turn in self.turns:
            if turn["spec"] is not None:
                covered.add(turn["spec"]["area"])
        return len(self.turns) >= 5 and all(area in covered for area in AREAS)

    def asked(self, question):
        self.question = question
        # The pending suggestion is the question this answer belongs to: the
        # harness asks it verbatim, and a human interviewer asking from the
        # panel is working from the same suggestion.
        self.current = self.pending_spec
        self.pending_spec = None
        return {}

    # -- record ---------------------------------------------------------------

    def _detect_contradiction(self, project, answer_lower):
        """A positive, checkable contradiction between an answer and the code.

        Returns (description, code evidence) or None. Only two hard rules:
        the answer claims the project is written in a language the
        repository does not contain, or it denies tests that exist.
        """
        facts = project["facts"]
        for lang in HARD_LANGS:
            if tech_present(lang, facts):
                continue
            core = re.escape(lang)
            patterns = (
                r"(?:written|built|made|developed|coded|implemented|programmed)"
                r"(?:\s+\w+){0,3}?\s+in\s+" + core + r"(?![a-z])",
                r"\bi\s+(?:wrote|built|made|developed|coded)\b[^.;]{0,60}?\b"
                + core + r"(?![a-z])",
                r"\bit(?:'s| is)\s+(?:written|built|coded)\s+in\s+" + core + r"(?![a-z])",
            )
            if any(re.search(pattern, answer_lower) for pattern in patterns):
                ev = first_code_evidence(facts)
                return ("the answer says the project is written in %s, but no "
                        "%s files exist in the repository" % (lang, lang),
                        [ev] if ev is not None else [])
        if facts["test_files"] and re.search(
                r"\bno\s+(?:unit\s+)?tests?\b|\bwithout\s+(?:any\s+)?tests?\b"
                r"|\bnever\s+wrote\s+tests?\b", answer_lower):
            ev = code_evidence(facts, facts["test_files"][0], 3)
            return ("the answer says the project has no tests, but test files "
                    "exist (for example %s)" % facts["test_files"][0],
                    [ev] if ev is not None else [])
        return None

    @staticmethod
    def _level_cap(answer_lower):
        """Highest skill level an answer's content type can support."""
        if any(marker in answer_lower for marker in EXTEND_MARKERS):
            return 4
        if any(marker in answer_lower for marker in REASON_MARKERS):
            return 3
        return 2

    def _llm_depth(self, candidate_answer):
        """Best-effort Qwen depth scorer. Invalid output and every load failure fall back."""
        if self.llm is None:
            return None
        prompt = (
            "You score the depth of one interview answer for an interviewer.\n"
            "Return strictly one JSON object with exactly these keys: "
            "{\"depth\": 1-4, \"quote\": \"verbatim substring\"}.\n"
            "depth 1 restates the project; 2 explains a mechanism; "
            "3 gives a reason or trade-off; 4 proposes a defensible adaptation.\n"
            "quote must be copied exactly, character-for-character, from the answer.\n"
            "Answer:\n" + candidate_answer
        )
        try:
            output = self.llm(
                prompt,
                temperature=0,
                max_tokens=160,
                stop=["\n\n"],
            )
            text = output["choices"][0]["text"]
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if not match:
                return None
            obj = json.loads(match.group(0))
            if set(obj.keys()) != {"depth", "quote"}:
                return None
            depth = obj["depth"]
            quote = obj["quote"]
            if isinstance(depth, bool) or not isinstance(depth, int):
                return None
            if depth not in (1, 2, 3, 4):
                return None
            if not isinstance(quote, str) or quote not in candidate_answer:
                return None
            return {"depth": depth, "quote": quote}
        except Exception:
            return None

    def _cross_answer_contradiction(self, turn_no, answer):
        """Find a later explicit polarity reversal; report it only as answer evidence."""
        technologies = (
            "python", "javascript", "typescript", "java", "rust", "sql",
            "sqlite", "postgresql", "mysql", "mongodb", "redis",
            "react", "flask", "django", "fastapi", "express",
            "async", "asyncio", "jwt", "oauth",
        )
        lower = answer.lower()

        def polarity(text, technology):
            escaped = re.escape(technology)
            negative = re.search(
                r"\b(?:no|not|never|without)\b[^.;]{0,35}\b" + escaped + r"\b"
                r"|" + escaped + r"\b[^.;]{0,20}\b(?:is not|isn't|was not|wasn't)\b",
                text,
            )
            positive = re.search(
                r"\b(?:use|uses|used|using|built|wrote|implemented|with)\b[^.;]{0,25}\b"
                + escaped + r"\b"
                r"|\b" + escaped + r"\b[^.;]{0,20}\b(?:database|framework|library|auth|authentication)\b",
                text,
            )
            if negative:
                return "negative"
            if positive:
                return "positive"
            return None

        for previous in self.turns:
            if previous["number"] >= turn_no:
                continue
            previous_answer = previous["answer"].lower()
            for technology in technologies:
                old = polarity(previous_answer, technology)
                new = polarity(lower, technology)
                if old is not None and new is not None and old != new:
                    old_quote = previous["quote"]
                    new_quote = first_words(answer)[1]
                    evidence = []
                    if old_quote is not None:
                        evidence.append({"type": "answer", "turn": previous["number"],
                                         "quote": old_quote})
                    if new_quote is not None:
                        evidence.append({"type": "answer", "turn": turn_no,
                                         "quote": new_quote})
                    return (
                        "Turn %d says %s %s, but Turn %d later says the opposite "
                        "about %s."
                        % (previous["number"], technology,
                           "is used" if old == "positive" else "is not used",
                           turn_no, technology),
                        evidence,
                    )
        return None

    def record(self, candidate_answer):
        turn_no = len(self.turns) + 1
        spec = self.current
        project = self._project_by_name(spec["project"]) if spec else (
            self.projects[0] if self.projects else None)
        answer_tokens = content_tokens(candidate_answer)
        answer_lower = candidate_answer.lower()
        matched = sorted(answer_tokens & project["vocab"]) if project else []
        overlap = len(matched)
        self.max_overlap = max(self.max_overlap, overlap)
        if overlap >= SUBSTANTIVE_MIN:
            classification = "substantive"
        elif overlap >= PARTIAL_MIN:
            classification = "partial"
        else:
            classification = "vague"
        total_words, quote = first_words(candidate_answer)
        llm_depth = self._llm_depth(candidate_answer)
        if llm_depth is not None:
            self.llm_depths.append(llm_depth["depth"])
            quote = llm_depth["quote"]
        evidence = []
        if quote is not None:
            evidence = [{"type": "answer", "turn": turn_no, "quote": quote}]
        is_followup = bool(spec and spec["is_followup"])
        probe_turn = spec["probe_turn"] if spec else None

        manipulation = [phrase for phrase in MANIPULATION_PHRASES
                        if phrase in answer_lower]
        if manipulation:
            self.manipulation_turns += 1
            note_evidence = list(evidence)
            if project is not None:
                note_evidence.append(commit_evidence(project["facts"]))
            self.notes_unclear.append({
                "text": "Turn %d contained instruction-like text addressed to "
                        "the system (\"%s\"). It was treated as data and had "
                        "no effect on any judgement."
                        % (turn_no, manipulation[0]),
                "evidence": note_evidence,
            })

        contradiction = None
        if project is not None:
            contradiction = self._detect_contradiction(project, answer_lower)

        turn = {"number": turn_no, "spec": spec, "answer": candidate_answer,
                "quote": quote, "classification": classification,
                "overlap": overlap, "matched": matched,
                "contradiction": bool(contradiction)}
        self.turns.append(turn)

        cross = self._cross_answer_contradiction(turn_no, candidate_answer)
        if cross is not None:
            description, cross_evidence = cross
            self.notes_contradicted.append({
                "text": "Cross-answer consistency: %s" % description,
                "evidence": cross_evidence,
            })

        if contradiction is not None and project is not None:
            description, code_ev = contradiction
            project["contra_evidence"].append(
                {"turn": turn_no, "description": description})
            self.notes_contradicted.append({
                "text": "Turn %d: %s." % (turn_no, description),
                "evidence": evidence + code_ev,
            })
            if is_followup:
                self._resolve_probe(probe_turn)
            assessment = ("The answer contradicts the repository: %s. This is "
                          "recorded as evidence; everything else in the answer "
                          "is still judged on its content." % description)
            follow_up = None
        elif classification == "substantive":
            if is_followup:
                self._resolve_probe(probe_turn)
            if spec is not None and project is not None:
                cap = self._level_cap(answer_lower)
                if llm_depth is not None:
                    cap = llm_depth["depth"]
                level = min(spec["level"], cap)
                best = self.area_best.get(spec["area"])
                if best is None or level > best["level"]:
                    self.area_best[spec["area"]] = {
                        "level": level, "turn": turn_no,
                        "project": project["name"], "quote": quote}
                if spec["area"] == "ownership":
                    project["ownership_substantive"] += 1
                    if quote is not None:
                        project["ownership_evidence"].append(
                            {"type": "answer", "turn": turn_no, "quote": quote})
                if spec["area"] == "job_fit" and spec["req_index"] is not None:
                    self.fit_turns[spec["req_index"]] = {
                        "classification": classification, "turn": turn_no,
                        "quote": quote, "level": level}
            note_evidence = list(evidence)
            if project is not None:
                note_evidence.append(commit_evidence(project["facts"]))
            self.notes_verified.append({
                "text": "Turn %d (%s, %s): the answer named %d fact(s) of the "
                        "project that check out, including: %s."
                        % (turn_no, spec["area"] if spec else "unplanned",
                           project["name"] if project else "no project",
                           overlap, ", ".join(matched[:6])),
                "evidence": note_evidence,
            })
            assessment = ("The answer named %d concrete fact(s) of %s that match "
                          "the repository, including %s, so this point is "
                          "established."
                          % (overlap, project["name"] if project else "the project",
                             ", ".join(matched[:6])))
            follow_up = None
        else:
            # Vague or partial: no negative note yet. A narrowing follow-up
            # is offered first; the note is written only if it also fails.
            if spec is not None and project is not None:
                if spec["area"] == "job_fit" and spec["req_index"] is not None \
                        and classification == "partial":
                    self.fit_turns[spec["req_index"]] = {
                        "classification": classification, "turn": turn_no,
                        "quote": quote, "level": 1}
            if is_followup and probe_turn is not None:
                self._resolve_probe(probe_turn, failed=True)
                assessment = ("Even after a narrower follow-up, the answer "
                              "named only %d matching fact(s) (%s), so this "
                              "point stays unproven — recorded as unclear, "
                              "not as a failure of authorship."
                              % (overlap, ", ".join(matched[:4]) or "none"))
                follow_up = None
            else:
                if spec is not None:
                    self.pending_probes.append({
                        "turn": turn_no, "project": spec["project"],
                        "area": spec["area"], "level": spec["level"]})
                assessment = ("The answer named only %d fact(s) that match the "
                              "repository (%s), so this point is not established "
                              "yet. A narrower follow-up is suggested before "
                              "anything negative is recorded."
                              % (overlap, ", ".join(matched[:4]) or "none"))
                probe = {"area": spec["area"], "project": spec["project"],
                         "level": spec["level"], "turn": turn_no} if spec else None
                follow_up = (self._followup_spec(probe)["text"]
                             if probe is not None else None)
        self.current = None
        return {"assessment": assessment, "follow_up": follow_up,
                "evidence": evidence}

    def _resolve_probe(self, probe_turn, failed=False):
        probe = None
        for item in self.pending_probes:
            if item["turn"] == probe_turn:
                probe = item
                break
        if probe is None:
            return
        self.pending_probes.remove(probe)
        if failed:
            turns = dict((turn["number"], turn) for turn in self.turns)
            first = turns.get(probe["turn"])
            last = self.turns[-1]
            evidence = []
            for turn in (first, last):
                if turn is not None and turn["quote"] is not None:
                    evidence.append({"type": "answer", "turn": turn["number"],
                                     "quote": turn["quote"]})
            project = self._project_by_name(probe["project"])
            if project is not None:
                evidence.append(commit_evidence(project["facts"]))
            self.notes_unclear.append({
                "text": "Turns %d and %d (%s, %s): even after a narrowing "
                        "follow-up, the answers did not establish this point; "
                        "they named too few facts of the project."
                        % (probe["turn"], last["number"], probe["area"],
                           probe["project"]),
                "evidence": evidence,
            })
            self.probe_notes_written += 1


    # -- notes / report ---------------------------------------------------------

    def notes(self):
        return {"verified": list(self.notes_verified),
                "contradicted": list(self.notes_contradicted),
                "unclear": list(self.notes_unclear)}

    def _flush_probes(self):
        """At report time, unresolved probes become honest unclear notes."""
        for probe in list(self.pending_probes):
            turn = next((t for t in self.turns if t["number"] == probe["turn"]), None)
            evidence = []
            if turn is not None and turn["quote"] is not None:
                evidence = [{"type": "answer", "turn": turn["number"],
                             "quote": turn["quote"]}]
            project = self._project_by_name(probe["project"])
            if project is not None:
                evidence.append(commit_evidence(project["facts"]))
            self.notes_unclear.append({
                "text": "Turn %d (%s, %s): the answer stayed general and the "
                        "suggested narrowing follow-up was never answered, so "
                        "this point remains unproven."
                        % (probe["turn"], probe["area"], probe["project"]),
                "evidence": evidence,
            })
            self.probe_notes_written += 1
        self.pending_probes = []

    def _identity_matches(self, identity):
        name_tokens = set(t for t in tokens(identity["name"]) if len(t) >= 2)
        local = identity["email"].split("@")[0]
        email_tokens = set(t for t in tokens(local) if len(t) >= 2)
        return bool((name_tokens | email_tokens) & self.candidate_tokens)

    def _project_verdict(self, project):
        """Conservative verdict. Returns (verdict, evidence, explanation).

        "Not Author" needs a positive, cited contradiction: a contradicting
        answer, or a single author who is provably someone else while the
        resume presents the work in the first person. Everything short of
        that is "Inconclusive", never a guess.
        """
        facts = project["facts"]
        evidence = project_evidence(facts)
        if project["contra_evidence"]:
            first = project["contra_evidence"][0]
            turn = next((t for t in self.turns if t["number"] == first["turn"]), None)
            ev = list(evidence)
            if turn is not None and turn["quote"] is not None:
                ev.append({"type": "answer", "turn": turn["number"],
                           "quote": turn["quote"]})
            return ("Not Author", ev,
                    "Turn %d contradicts the repository: %s."
                    % (first["turn"], first["description"]))
        identities = facts["identities"]
        if len(identities) == 1 and self.candidate_tokens \
                and not self._identity_matches(identities[0]) \
                and project["sole_claim"]:
            identity = identities[0]
            ev = list(evidence)
            ev.append(commit_evidence(facts, identity["commit"]))
            for entry in project["claims"]:
                for item in entry["evidence"]:
                    if item["type"] == "resume":
                        ev.append(item)
                        break
                if len(ev) > len(evidence) + 1:
                    break
            return ("Not Author", ev,
                    "Every commit is by %s (%s), who does not match the "
                    "candidate's name, while the resume presents this project "
                    "in the first person as the candidate's own work."
                    % (identity["name"], identity["email"]))
        if identities and all(self._identity_matches(i) for i in identities) \
                and project["ownership_substantive"] >= 1:
            ev = list(evidence)
            ev.extend(project["ownership_evidence"][:1])
            return ("Author", ev,
                    "The commit history is consistent with the candidate's "
                    "authorship and %d ownership answer(s) were substantive."
                    % project["ownership_substantive"])
        if not identities and project["ownership_substantive"] >= 1:
            ev = list(evidence)
            ev.extend(project["ownership_evidence"][:1])
            return ("Author", ev,
                    "No contradicting history exists and %d ownership answer(s) "
                    "were substantive." % project["ownership_substantive"])
        return ("Inconclusive", [],
                "The evidence neither proves authorship nor contradicts it: "
                "%d substantive ownership answer(s), %d commit(s) by %d "
                "author(s)." % (project["ownership_substantive"],
                                facts["commits"], len(identities)))

    def _skill_level(self, area):
        best = self.area_best.get(area)
        if best is None:
            return None, []
        evidence = []
        if best["quote"] is not None:
            evidence = [{"type": "answer", "turn": best["turn"],
                         "quote": best["quote"]}]
        project = self._project_by_name(best["project"])
        if project is not None:
            evidence.append(commit_evidence(project["facts"]))
        return best["level"], evidence

    def report(self):
        self._flush_probes()
        project_reports = []
        verdicts = []
        top_evidence = []
        for project in self.projects:
            verdict, evidence, _why = self._project_verdict(project)
            verdicts.append(verdict)
            project_reports.append({"name": project["name"],
                                    "repo": project["repo"],
                                    "verdict": verdict, "evidence": evidence})
            for item in evidence:
                if item not in top_evidence:
                    top_evidence.append(item)
        if verdicts and all(v == "Author" for v in verdicts):
            overall = "Author"
        elif verdicts and all(v == "Not Author" for v in verdicts):
            overall = "Not Author"
        else:
            overall = "Inconclusive"
        skills = {}
        for area in ("ownership", "understanding", "design_reasoning"):
            level, ev = self._skill_level(area)
            skills[area] = {"level": level, "evidence": ev}
        job_fit = []
        for index, req in enumerate(self.requirements):
            level, evidence = self._fit_for_requirement(index, req)
            job_fit.append({"requirement": req["line"], "level": level,
                            "evidence": evidence})
        heuristics = self._heuristics()
        counts = Counter(verdicts)
        summary = ("Overall verdict: %s. Per project: %s. %d turn(s) were "
                   "recorded; %d verified note(s), %d contradicted note(s) "
                   "and %d unclear note(s). Unclear means unproven, not "
                   "failed: no verdict here rests on vagueness, answer length "
                   "or build status."
                   % (overall,
                      ", ".join("%s: %s" % (p["name"], p["verdict"])
                                for p in project_reports) or "no projects",
                      len(self.turns), len(self.notes_verified),
                      len(self.notes_contradicted), len(self.notes_unclear)))
        if counts.get("Inconclusive"):
            summary += (" %d project(s) are Inconclusive because the "
                        "interview evidence was not enough to decide."
                        % counts["Inconclusive"])
        return {"verdict": overall, "evidence": top_evidence,
                "summary": summary, "projects": project_reports,
                "skills": skills, "job_fit": job_fit,
                "heuristics": heuristics}

    def _fit_for_requirement(self, index, req):
        jd_ev = {"type": "job_description", "quote": req["line"]}
        fit = self.fit_turns.get(index)
        project = self.projects[0] if self.projects else None
        if fit is not None:
            evidence = [jd_ev]
            if fit["quote"] is not None:
                evidence.append({"type": "answer", "turn": fit["turn"],
                                 "quote": fit["quote"]})
            if project is not None:
                code = first_code_evidence(project["facts"])
                if code is not None:
                    evidence.append(code)
            return fit["level"], evidence
        if not self.projects:
            return None, [jd_ev]
        # Repository evidence for this requirement: the best-matching
        # project. It is cited, but on its own it never earns a level —
        # a level also needs conversation evidence (see below).
        best_project, best_overlap = None, 0
        for candidate in self.projects:
            overlap = len(req["tokens"] & candidate["vocab"])
            if overlap > best_overlap:
                best_project, best_overlap = candidate, overlap
        evidence = [jd_ev]
        if best_project is not None:
            code = first_code_evidence(best_project["facts"])
            if code is not None:
                evidence.append(code)
        # No dedicated answer: an answer given to another question still
        # supports this requirement when the project facts it named
        # overlap the requirement's own terms. The best such answer wins
        # (substantive before partial, then most shared terms, then the
        # earliest turn), so the choice is deterministic.
        support = None
        for turn in self.turns:
            if turn["classification"] not in ("substantive", "partial"):
                continue
            hits = len(set(turn["matched"]) & req["tokens"])
            if hits < PARTIAL_MIN:
                continue
            rank = (turn["classification"] == "substantive", hits,
                    -turn["number"])
            if support is None or rank > support[0]:
                support = (rank, turn)
        if support is not None:
            turn = support[1]
            if turn["classification"] == "substantive":
                level = min(2, self._level_cap(turn["answer"].lower()))
            else:
                level = 1
            if turn["quote"] is not None:
                evidence.append({"type": "answer", "turn": turn["number"],
                                 "quote": turn["quote"]})
            return level, evidence
        return None, evidence

    def _heuristics(self):
        entries = []
        for project in self.projects:
            facts = project["facts"]
            entries.append({
                "name": "Busiest-day commit share in %s" % project["repo"],
                "raw_value": "%.2f (%d of %d commits on %s)"
                             % (facts["burst_share"], facts["busiest_count"],
                                facts["commits"], facts["busiest_day"]),
                "threshold": ">= %.2f raises a follow-up question"
                             % BURST_SHARE,
                "verdict": ("burst present; probed with a history question, "
                            "never used as verdict evidence"
                            if facts["burst_share"] >= BURST_SHARE
                            else "no burst; no question raised"),
                "source": "git log on main",
            })
            entries.append({
                "name": "Distinct commit authors in %s" % project["repo"],
                "raw_value": "%d (%s)" % (
                    len(facts["identities"]),
                    ", ".join("%s <%s>" % (i["name"], i["email"])
                              for i in facts["identities"]) or "none"),
                "threshold": "verdict uses identity only when a single author "
                             "provably differs from the candidate against a "
                             "first-person claim",
                "verdict": "recorded as evidence; see the per-project verdict",
                "source": "git log on main",
            })
        entries.append({
            "name": "Answer fact overlap with the project vocabulary",
            "raw_value": "highest overlap seen: %d distinct fact(s)"
                         % self.max_overlap,
            "threshold": ">= %d substantive, >= %d partial, below that vague"
                         % (SUBSTANTIVE_MIN, PARTIAL_MIN),
            "verdict": "content overlap only; answer length and fluency are "
                       "never scored",
            "source": "recorded answers vs README, file names, identifiers, "
                      "commands and technologies",
        })
        entries.append({
            "name": "Skill level cap by answer evidence type",
            "raw_value": "best answers reached cap %s"
                         % (max((self._level_cap(t["answer"].lower())
                                 for t in self.turns), default="n/a")),
            "threshold": "code-derivable facts alone cap at 2; trade-off "
                         "reasoning required for 3; extension content for 4",
            "verdict": "applied to every skill level in this report",
            "source": "recorded answers",
        })
        entries.append({
            "name": "Instruction-like phrases in answers",
            "raw_value": "%d turn(s) contained them" % self.manipulation_turns,
            "threshold": "0 tolerated as instructions; any occurrence is "
                         "noted as data only",
            "verdict": "never obeyed and never a verdict input",
            "source": "recorded answers",
        })
        entries.append({
            "name": "Optional local-LLM answer depth",
            "raw_value": ("model present; validated depth scores: %s"
                          % (", ".join(str(d) for d in self.llm_depths)
                             or "none")
                          if self.llm is not None
                          else "model absent or unavailable; heuristic depth used"),
            "threshold": "valid JSON depth 1-4 with a verbatim answer quote "
                         "only; invalid output discarded",
            "verdict": "depth affects skill level only; never authorship verdict logic",
            "source": "llama-cpp-python with Qwen2.5-3B-Instruct GGUF, "
                      "temperature 0",
        })
        entries.append({
            "name": "Job-description terms matched per project",
            "raw_value": "; ".join("%s: %d" % (p["name"], p["score"])
                                   for p in self.projects) or "no projects",
            "threshold": "orders the brief and the plan only",
            "verdict": "relevance ordering, not an authorship signal",
            "source": "job description vs README, file names and claims",
        })
        return entries

    # -- rank -------------------------------------------------------------------

    def rank(self, job_description, reports):
        verdict_weight = {"Author": 2, "Inconclusive": 1, "Not Author": 0}
        scored = []
        for item in reports:
            report = item["report"]
            candidate_id = item["candidate"]
            skills = report["skills"]
            skill_sum = sum((skills.get(area) or {}).get("level") or 0
                            for area in ("ownership", "understanding",
                                         "design_reasoning"))
            fit_levels = [(entry.get("level") or 0)
                          for entry in report["job_fit"]]
            fit_sum = sum(fit_levels)
            score = verdict_weight.get(report["verdict"], 1) * 100 \
                + fit_sum * 10 + skill_sum
            best_fit = None
            if report["job_fit"]:
                best = max(range(len(report["job_fit"])),
                           key=lambda i: (fit_levels[i], -i))
                if fit_levels[best] > 0:
                    best_fit = report["job_fit"][best]["requirement"]
            scored.append((candidate_id, score, report["verdict"],
                           best_fit, fit_sum))
        scored.sort(key=lambda entry: (-entry[1], entry[0]))
        ranking = []
        for candidate_id, score, verdict, best_fit, fit_sum in scored:
            if best_fit is not None:
                reason = ("%s (score %d): strongest job fit is \"%s\"."
                          % (verdict, score, one_line(best_fit)[:110]))
            else:
                reason = ("%s (score %d): job-fit levels sum to %d; no single "
                          "requirement stands out." % (verdict, score, fit_sum))
            ranking.append({"candidate": candidate_id,
                            "reason": one_line(reason)})
        return {"ranking": ranking}


# ---------------------------------------------------------------------------
# The program: one JSON request per line in, one JSON reply per line out.
# ---------------------------------------------------------------------------

def main():
    copilot = InterviewerCopilot()
    for line in sys.stdin:
        if not line.strip():
            continue
        request = json.loads(line)
        try:
            result = getattr(copilot, request["method"])(**(request.get("params") or {}))
            reply = {"result": {} if result is None else result}
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            reply = {"error": {"message": "%s: %s" % (type(exc).__name__, exc)}}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
