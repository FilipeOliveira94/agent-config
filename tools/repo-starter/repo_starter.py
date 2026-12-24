#!/usr/bin/env python3
"""repo-starter: create a new project repo that follows Filipe's agent workflow and the epics framework.

  repo_starter.py risk <answers.toml>                    the Hi list to agree with Filipe, and its approval code
  repo_starter.py new <answers.toml> --dir <folder>      write the files into an empty local folder
  repo_starter.py publish <answers.toml> --dir <folder>  list what would be created on GitHub; --yes creates it

The answers file never belongs in agent-config, which is public. README.md, next to this file, describes it.
Standard library only (Python 3.11 or newer).
"""
import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import string
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CLAUDE = ROOT / "claude" / "templates"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load("check_repo", HERE / "templates" / "check_repo.py")
ledger = load("change_ledger", ROOT / "tools" / "change-ledger" / "change_ledger.py")

GITHUB_DEFAULT_LABELS = ("bug", "documentation", "duplicate", "enhancement", "good first issue", "help wanted",
                         "invalid", "question", "wontfix")
REQUIRED_CHECKS = ("ci", "pr-text")
ALWAYS_HI = ("AGENTS.md", "CLAUDE.md", ".claude/settings.json", ".github/risk.yml", ".github/workflows/ci.yml",
             ".github/workflows/pr-text.yml", ".claude/hooks/x.py", ".claude/agents/x.md",
             "docs/batch-mode.md", "tools/check_repo.py")
KEYS = {"name", "owner", "prefix", "title", "about", "private", "language", "license", "principles", "decisions",
        "risk", "batch", "epics", "milestones", "issues"}
HI_EVIDENCE = """## Hi evidence

<!-- Hi risk only; delete the section otherwise ("Level 3" in workflow.md). -->

- Effect:
- Rules at stake:
- Verdicts:
- Not verified:
- Undo:

"""
FIRST_COMMIT = "chore: start {name} with repo-starter"
ID_TITLE = re.compile(r"^[A-Z]{2,4}-\d+:\s*")


class Stop(Exception):
    """A refusal, with the reason to print."""


# ---------------------------------------------------------------- answers

def read_answers(path: Path) -> dict:
    try:
        answers = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise Stop(f"{path}: {err}") from None
    problems = validate(answers)
    if problems:
        raise Stop(f"{path}:\n" + "\n".join(f"  - {p}" for p in problems))
    return answers


def risk_code(answers: dict) -> str:
    """Changes with the Hi list and with level 3, so an approval never covers an edit made after it."""
    risk = answers["risk"]
    agreed = [risk["areas"], risk.get("rules", []), answers.get("batch")]
    return hashlib.sha256(json.dumps(agreed, sort_keys=True).encode()).hexdigest()[:8]


def texts(value) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(x, str) and x.strip() for x in value)


def shape_problems(a: dict) -> list[str]:
    """Wrong types, so that the checks after this one can rely on them."""
    out = []
    for name, entries, strings, lists in (
            ("risk.areas", (a["risk"].get("areas")), ("slug", "covers"), ("paths",)),
            ("risk.rules", (a["risk"].get("rules", [])), ("risk", "why"), ("paths",)),
            ("epics", a["epics"], ("slug", "title", "definition"), ()),
            ("milestones", a["milestones"], ("title", "value"), ()),
            ("decisions", a.get("decisions", []), ("date", "text"), ()),
            ("issues", a.get("issues", []), ("key", "epic", "milestone", "type", "risk", "size", "title", "scope"),
             ("acceptance",))):
        if not isinstance(entries, list) or not all(isinstance(x, dict) for x in entries):
            out.append(f"{name} is a list of tables")
            continue
        for n, x in enumerate(entries, 1):
            out += [f"{name} {n} needs {k}, as quoted text" for k in strings if not texts([x.get(k)])]
            out += [f"{name} {n} needs {k}, as a list of texts" for k in lists if not texts(x.get(k))]
            out += [f"{name} {n}: {k} is a list of texts" for k in ("hi", "after") if x.get(k) and not texts(x[k])]
            if isinstance(x.get("title"), str) and (x["title"] != x["title"].strip() or "\n" in x["title"]
                                                    or ID_TITLE.match(x["title"])):
                out.append(f"{name} {n}: a title is one line, with no ID and no spaces around it")
    if a.get("principles") and not texts(a["principles"]):
        out.append("principles is a list of texts")
    batch = a.get("batch")
    if batch is not None and not (isinstance(batch, dict) and texts([batch.get("safe"), batch.get("date")])):
        out.append("batch needs a date, and `safe`: why a merge reaches nothing live")
    return out


def validate(a: dict) -> list[str]:
    out = [f"unknown key {k}" for k in sorted(set(a) - KEYS)]
    for key in ("name", "owner", "prefix", "title", "about"):
        if not isinstance(a.get(key), str) or not a[key].strip() or "\n" in a[key]:
            out.append(f"{key} is a required line of text")
    if not isinstance(a.get("private"), bool):
        out.append("private is true or false")
    if not isinstance(a.get("risk"), dict) or not a["risk"].get("areas"):
        out.append("risk.areas is required")
    for key in ("epics", "milestones"):
        if not a.get(key):
            out.append(f"{key} is required")
    out = out or shape_problems(a)
    if out:
        return out
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,60}", a["name"]):
        out.append("name is lowercase letters, digits and hyphens")
    if not re.fullmatch(r"[A-Za-z0-9-]+", a["owner"]):
        out.append("owner is a GitHub login")
    if not re.fullmatch(r"[A-Z]{2,4}", a["prefix"]) or a["prefix"] in ledger.NOT_ISSUES:
        out.append("prefix is 2 to 4 capital letters that change-ledger does not ignore")
    if a.get("license") not in (None, "MIT"):
        out.append("license can only be MIT")
    if not a["private"] and not a.get("license"):
        out.append("a public repo needs a license")

    areas = {x.get("slug") for x in a["risk"]["areas"]}
    for x in a["risk"]["areas"]:
        slug = x.get("slug", "")
        if not ledger.SLUG.match(slug) or slug in ledger.HI_AREA_ALIASES:
            out.append(f"Hi area {slug!r}: use a kebab-case slug, and the shared name where one exists")
    out += [f"Hi area {x} is required" for x in ("agent-ci", "secrets") if x not in areas]
    if not out:
        try:
            default, rules = check.parse_risk(risk_yml(a))
            out += [f"{p} must be Hi: agent rules always are" for p in ALWAYS_HI if check.rate([p], default, rules) != "Hi"]
        except ValueError as err:
            out.append(f"risk rules: {err}")

    epics = [e.get("slug") for e in a["epics"]]
    for e in a["epics"]:
        if not ledger.SLUG.match(e["slug"]):
            out.append(f"epic {e['slug']!r} needs a kebab-case slug")
    milestones = [m.get("title", "") for m in a["milestones"]]
    if len(milestones) > 3:
        out.append("at most 3 milestones are open")
    for m in a["milestones"]:
        if not ledger.MILESTONE_NAME.match(m.get("title", "")) or not m.get("value"):
            out.append(f"milestone {m.get('title')!r} needs a title like 'v0.1.0 Offline study' and a value")
    issues = a.get("issues", [])
    keys, titles = [i["key"] for i in issues], [x["title"] for x in a["epics"] + issues]
    for label, items in (("epic", epics), ("milestone", milestones), ("issue key", keys), ("title (epics and issues together)", titles)):
        if len(items) != len(set(items)):
            out.append(f"two entries share one {label}")
    for i in issues:
        who = f"issue {i.get('key') or i.get('title')!r}"
        if i.get("epic") not in epics or i.get("milestone") not in milestones:
            out.append(f"{who} names an epic or milestone that is not listed")
        if i.get("type") not in ledger.TYPES or i.get("risk") not in ledger.RISKS or i.get("size") not in ledger.SIZES:
            out.append(f"{who} needs a type, risk and size from the scheme")
        if (i.get("risk") == "Hi") != bool(i.get("hi")) or set(i.get("hi", [])) - areas:
            out.append(f"{who} names its Hi areas exactly when its risk is Hi")
        if set(i.get("after", [])) - set(keys) or i.get("key") in i.get("after", []):
            out.append(f"{who} comes after an issue that is not listed")
    return out


def require_approval(a: dict) -> None:
    risk = a["risk"]
    if not risk.get("approved"):
        raise Stop("Filipe has not approved the Hi list: run `risk`, agree it with him, then set risk.approved "
                   "(the date) and risk.code")
    if risk.get("code") != risk_code(a):
        raise Stop("the Hi list or level 3 changed after Filipe approved it: run `risk` and agree it with him again")


# ---------------------------------------------------------------- files

def risk_yml(a: dict) -> str:
    rules = [("Hi", x["slug"], x["covers"], x["paths"]) for x in a["risk"]["areas"]]
    rules += [(x.get("risk"), None, x.get("why"), x.get("paths")) for x in a["risk"].get("rules", [])]
    lines = ["# What a changed file is rated. A pull request takes the rating of its riskiest file.",
             "# A file no rule covers takes the default. In a path, * also matches /.",
             "# tools/check_repo.py reads this file: keep one key per line and JSON values.",
             "version: 1", 'default: "Med"', "rules:"]
    for risk, area, why, paths in rules:
        lines.append(f"  - risk: {json.dumps(risk)}")
        if area:
            lines.append(f"    area: {json.dumps(area)}")
        lines += [f"    why: {json.dumps(why, ensure_ascii=False)}", f"    paths: {json.dumps(paths)}"]
    return "\n".join(lines) + "\n"


def agents_md(a: dict) -> str:
    areas = a["risk"]["areas"]
    level3 = a.get("batch")
    block = [
        ("Profile", "reviewed"),
        ("Framework", "epics"),
        ("ID prefix", a["prefix"]),
        ("Language", a.get("language", "English for everything")),
        ("Hi risk here", "; ".join(f"{x['covers']} (`{x['slug']}`)" for x in areas)
         + ". The files are in `.github/risk.yml`; a file no rule covers is Med"),
        ("Hi areas", ", ".join(x["slug"] for x in areas)),
        ("Extra reviewers", "none"),
        ("Skip review", "none"),
    ]
    if level3:
        block.append(("Plan stops", "none; agents review the plans (\"Level 3\" in `workflow.md`)"))
    block += [
        ("Model exceptions", "none"),
        ("Actions minutes", "private (quota), up to date required" if a["private"] else "public (free)"),
        ("CI docs list", "none (one short job runs on every PR)"),
        ("Shared resources", "none"),
    ]
    if level3:
        block.append((f"Batch mode, level 3 (Filipe, {level3['date']})", "on. Rules in "
                      "[`docs/batch-mode.md`](docs/batch-mode.md) (\"Batch mode\" and \"Level 3\" in `workflow.md`)."))
    lines = [f"# {a['title']}", "", a["about"], "",
             "Start with `README.md`, `PROJECT_STATUS.md` and `DECISIONS.md`.", ""]
    if a.get("principles"):
        lines += ["## Principles", "", *(f"- {p}" for p in a["principles"]), ""]
    lines += [
        "## Commands", "",
        "- `python3 tools/check_repo.py`: risk rules, secrets, and scheduled jobs in working hours. CI runs it too.", "",
        "## Pull requests", "",
        "- One issue per pull request, on a branch `<type>/<ID>-<slug>` from `main`. Nobody pushes to `main`.",
        "- Conventional commits. The PR text has `Closes #N` and `Part of #<epic>`; `pr-text` checks it.",
        "- Scheduled jobs never run Monday to Friday, 9:00 to 18:00, São Paulo time.", "",
        "## Agent workflow", "",
        "Language, size and risk, review gates and model policy: `~/.agents/claude/workflow.md` "
        "(repo `FilipeOliveira94/agent-config`).", "",
        *(f"- **{name}:** {value}" for name, value in block),
    ]
    return "\n".join(lines) + "\n"


def issue_id(a: dict, n: int | None) -> str:
    return f"{a['prefix']}-{n or '?'}"


def issue_link(a: dict, n: int | None) -> str:
    iid = issue_id(a, n)
    return f"[{iid}](https://github.com/{a['owner']}/{a['name']}/issues/{n})" if n else iid


def doc_path(slug: str) -> str:
    return ledger.EPIC_DOC.format(slug=slug)


def roadmap_md(a: dict, numbers: dict) -> str:
    intro = (CLAUDE / "epics" / "ROADMAP.md").read_text(encoding="utf-8").split("\n## ", 1)[0].rstrip()
    lines = [intro, "", "## Epics", "", "| Epic | Issue | Doc |", "| --- | --- | --- |"]
    for e in a["epics"]:
        doc = doc_path(e["slug"])
        lines.append(f"| {e['slug']} | {issue_link(a, numbers.get('epic:' + e['slug']))} | [{doc}]({doc}) |")
    for m in a["milestones"]:
        lines += ["", f"## {m['title']}", "", f"Value: {m['value']}"]
        rows = [i for i in a.get("issues", []) if i["milestone"] == m["title"]]
        if rows:
            lines += ["", "| ID | Title | Epic | Type | Milestone | Expected/Seen Risk | Expected/Seen Size | Status |",
                      "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for i in rows:
            title = i["title"].replace("|", "\\|")
            lines.append(f"| {issue_link(a, numbers.get('issue:' + i['key']))} | {title} | {i['epic']} | {i['type']} | "
                         f"{m['title']} | {i['risk']}/- | {i['size']}/- | Planned |")
    lines += ["", "## Later", "", "Nothing yet.", "", "## Delivered", "", "Nothing yet."]
    return "\n".join(lines) + "\n"


def status_md(a: dict, numbers: dict) -> str:
    def link(m):
        n = numbers.get("milestone:" + m["title"])
        return f"[{m['title']}](https://github.com/{a['owner']}/{a['name']}/milestone/{n})" if n else m["title"]
    return "\n".join([
        "# Project status", "",
        "Current state only; no history (that is in PRs, release notes and `docs/history/`). Updated by the PR that "
        "changes the state.", "", "## Now", "",
        "- **Open milestones:** " + ", ".join(link(m) for m in a["milestones"]) + ".",
        "- **Live:** nothing yet.", "- **In progress:** nothing yet.", "", "## Health", "",
        "| Area | State | Note |", "| --- | --- | --- |", "| CI | new | one short job, and the PR-text check |", "",
        "## Waiting on Filipe", "", "Nothing.", "", "## Known limits", "", "None recorded.", ""])


def epic_md(a: dict, e: dict, numbers: dict) -> str:
    text = (CLAUDE / "epics" / "epic-doc.md").read_text(encoding="utf-8")
    n = numbers.get("epic:" + e["slug"])
    for old, new in (("<Epic title>", e["title"]), ("[<ID>](https://github.com/OWNER/REPO/issues/N)", issue_link(a, n)),
                     ("<slug>", e["slug"]),
                     ('One sentence: the area of the problem this epic covers, without "and" joining two outcomes.',
                      e["definition"]),
                     ("- 2026-12-01: <decision> (#PR or `docs/decisions/NNN-….md`)", "None yet.")):
        if old not in text:
            raise Stop(f"claude/templates/epics/epic-doc.md changed: no {old!r}")
        text = text.replace(old, new)
    return text


def render(a: dict, numbers: dict | None = None) -> dict[str, str]:
    """Every file of the new repo: path -> text. `numbers` holds the GitHub numbers once they exist."""
    numbers = numbers or {}
    today = a["risk"].get("approved", "")
    decisions = [(today, "Which changes are Hi risk: `.github/risk.yml`")] + [
        (d["date"], d["text"]) for d in a.get("decisions", [])]
    files = {
        "AGENTS.md": agents_md(a),
        "CLAUDE.md": "@AGENTS.md\n",
        "README.md": f"# {a['title']}\n\n{a['about']}\n\n- Work and its order: [ROADMAP.md](ROADMAP.md)\n"
                     "- State today: [PROJECT_STATUS.md](PROJECT_STATUS.md)\n- Decisions: [DECISIONS.md](DECISIONS.md)\n"
                     "- Rules for agents and contributors: [AGENTS.md](AGENTS.md)\n",
        "DECISIONS.md": "# Decisions\n\nFilipe's decisions, newest last. Longer ones get a file in `docs/decisions/`.\n\n"
                        "| Date | Decision |\n| --- | --- |\n"
                        + "".join(f"| {d} | {t.replace('|', chr(92) + '|')} |\n" for d, t in decisions),
        "ROADMAP.md": roadmap_md(a, numbers),
        "PROJECT_STATUS.md": status_md(a, numbers),
        ".gitignore": "__pycache__/\n*.pyc\n.venv/\nnode_modules/\n.env\n.env.*\n!.env.example\n*.db\n*.db-*\n*.sqlite*\n"
                      "change-ledger-*.md\n",
        ".github/risk.yml": risk_yml(a),
        ".github/workflows/ci.yml": (HERE / "templates" / "ci.yml").read_text(encoding="utf-8"),
        ".github/workflows/pr-text.yml": (CLAUDE / "pr-text.yml").read_text(encoding="utf-8"),
        ".github/pull_request_template.md": (CLAUDE / "epics" / "pr-body.md").read_text(encoding="utf-8")
                                            + "\n## What changed\n\n" + (HI_EVIDENCE if a.get("batch") else "")
                                            + "## Tests\n\n## Questions and decisions\n",
        ".github/ISSUE_TEMPLATE/issue.md": "---\nname: Issue\nabout: One piece of work, with its scope and acceptance\n---\n\n"
                                           + (CLAUDE / "epics" / "issue.md").read_text(encoding="utf-8"),
        "tools/check_repo.py": (HERE / "templates" / "check_repo.py").read_text(encoding="utf-8"),
    }
    for e in a["epics"]:
        files[doc_path(e["slug"])] = epic_md(a, e, numbers)
    if a.get("batch"):
        files["docs/batch-mode.md"] = string.Template(
            (HERE / "templates" / "batch-mode.md").read_text(encoding="utf-8")).substitute(a["batch"])
    if a.get("license"):
        files["LICENSE"] = (ROOT / "LICENSE").read_text(encoding="utf-8")
    return files


def folder_files(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in folder.rglob("*") if p.is_file() and ".git" not in p.relative_to(folder).parts}


def write_files(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def scan(a: dict, files: dict[str, str]) -> None:
    """Refuse on a secret, a bad risk file or a job in working hours, in the files or the issue text."""
    texts = dict(files)
    for i in a.get("issues", []):
        texts[f"issue {i['key']}"] = f"{i['title']}\n{issue_body(i)}"
    problems = check.check_files(texts)
    if problems:
        raise Stop("nothing was written:\n" + "\n".join(f"  - {p}" for p in problems))
    if shutil.which("gitleaks"):
        with tempfile.TemporaryDirectory() as tmp:
            write_files(Path(tmp), {k.replace(" ", "-"): v for k, v in texts.items()})
            done = subprocess.run(["gitleaks", "dir", tmp, "--no-banner", "--redact"], capture_output=True, text=True)
        if done.returncode:
            raise Stop("gitleaks failed or found a secret; nothing was written:\n" + (done.stdout + done.stderr)[-2000:])


def cmd_new(a: dict, folder: Path) -> None:
    require_approval(a)
    files = render(a)
    scan(a, files)
    if folder.exists() and not folder.is_dir():
        raise Stop(f"{folder} is a file")
    if folder.is_dir() and any(folder.iterdir()):
        have = folder_files(folder)
        if have == files:
            print(f"{folder} already has these {len(files)} files: nothing to do")
            return
        differ = sorted(k for k in have.keys() | files.keys() if have.get(k) != files.get(k))
        raise Stop(f"{folder} is not empty and differs in {len(differ)} files; nothing was written:\n"
                   + "\n".join(f"  - {x}" for x in differ[:20]))
    write_files(folder, files)
    print(f"wrote {len(files)} files to {folder}:\n" + "\n".join(f"  {x}" for x in sorted(files)))


# ---------------------------------------------------------------- GitHub (REST only)

class GitHub:
    """The calls publish makes. Reads go through; every write needs `yes`."""

    def __init__(self, repo: str, yes: bool = False):
        self.repo, self.yes = repo, yes

    def call(self, method: str, path: str, body: dict | None = None):
        args = ["gh", "api", "-X", method, path]
        if body is not None:
            args += ["--input", "-"]
        done = subprocess.run(args, input=json.dumps(body) if body is not None else None, capture_output=True,
                              text=True, timeout=120)
        if done.returncode:
            raise ledger.GhError((done.stderr or done.stdout).strip().splitlines()[-1] if done.stderr or done.stdout
                                 else f"gh exited with {done.returncode}")
        return json.loads(done.stdout) if done.stdout.strip() else None

    def get(self, path: str, missing=None):
        """The answer, or `missing` on a 404. Any other error stops the run."""
        try:
            return self.call("GET", path)
        except ledger.GhError as err:
            if "HTTP 404" in str(err):
                return missing
            raise

    def pages(self, path: str) -> list:
        out, page = [], 1
        while True:
            got = self.get(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}", []) or []
            out += got
            if len(got) < 100:
                return out
            page += 1

    def write(self, method: str, path: str, body: dict | None = None):
        if not self.yes:
            raise RuntimeError(f"write without --yes: {method} {path}")
        return self.call(method, path, body)


def issue_body(i: dict) -> str:
    lines = ["## Scope", "", i["scope"].strip(), "", "## Acceptance", "", *(f"- [ ] {x}" for x in i["acceptance"])]
    if i.get("notes"):
        lines += ["", "## Notes", "", i["notes"].strip()]
    return "\n".join(lines) + "\n"


def read_state(gh: GitHub, slugs: list[str]) -> dict:
    """The repo's issues, milestones and labels, in the shape change-ledger's drift check reads."""
    base = f"repos/{gh.repo}"
    issues = []
    for x in gh.pages(f"{base}/issues?state=all"):
        if x.get("pull_request"):
            continue
        m = x.get("milestone") or {}
        issues.append({
            "db": x["id"], "number": x["number"], "title": x["title"], "body": x.get("body") or "",
            "state": x["state"].upper(), "reason": (x.get("state_reason") or "").upper() or None,
            "labels": [y["name"] for y in x["labels"]], "milestone": m.get("title"),
            "milestone_state": (m.get("state") or "").upper() or None, "parent": None, "blocked_by": [],
            "linked_pr": False, "closer": None, "comments": []})
    by_number = {i["number"]: i for i in issues}
    for i in issues:
        if "epic" in i["labels"]:
            for sub in gh.pages(f"{base}/issues/{i['number']}/sub_issues"):
                if sub["number"] in by_number:
                    by_number[sub["number"]]["parent"] = i["number"]
        else:
            i["blocked_by"] = [b["number"] for b in gh.pages(f"{base}/issues/{i['number']}/dependencies/blocked_by")]
    return {"issues": issues,
            "milestones": [{"number": m["number"], "title": m["title"], "state": m["state"].upper()}
                           for m in gh.pages(f"{base}/milestones?state=all")],
            "labels": [{"name": x["name"]} for x in gh.pages(f"{base}/labels")]}


def same_title(issue: dict, title: str) -> bool:
    return ID_TITLE.sub("", issue["title"]) == title


class Publisher:
    """Each step looks first and adds only what is missing, so a run that stopped halfway can be repeated.
    With yes=False it prints the same lines and writes nothing."""

    def __init__(self, a: dict, folder: Path, gh, yes: bool):
        self.a, self.folder, self.gh, self.yes = a, folder, gh, yes
        self.base, self.count, self.numbers = f"repos/{a['owner']}/{a['name']}", 0, {}
        self.url = f"https://github.com/{a['owner']}/{a['name']}"
        self.state = {"issues": [], "milestones": [], "labels": []}

    def do(self, text: str, method: str, path: str, body: dict | None = None):
        self.count += 1
        print(("  " if self.yes else "  would ") + text)
        return self.gh.write(method, path, body) if self.yes else None

    def git(self, *args: str, ok: bool = False) -> str | None:
        done = subprocess.run(["git", "-C", str(self.folder), *args], capture_output=True, text=True)
        if done.returncode and not ok:
            raise Stop(f"git {args[0]} failed: {done.stderr.strip()[-500:]}")
        return done.stdout.strip() if not done.returncode else None

    def run(self) -> None:
        a = self.a
        require_approval(a)
        scan(a, render(a))
        login = self.gh.get("user")["login"]
        if login.lower() != a["owner"].lower():
            raise Stop(f"gh is signed in as {login}, not {a['owner']}")
        info = self.gh.get(self.base)
        self.exists, main = bool(info), None
        if info:
            if info["private"] != a["private"]:
                raise Stop(f"{self.url} exists with the other visibility; nothing was changed")
            main = self.remote_main()
        if main is None:
            self.check_folder()
        print(f"{self.url} ({'private' if a['private'] else 'PUBLIC'})\n  level 3 (agents merge at every risk): "
              + ("ON" if a.get("batch") else "off"))
        if not info:
            self.do("create the repo", "POST", "user/repos", {
                "name": a["name"], "description": a["about"][:350], "private": a["private"], "has_wiki": False,
                "delete_branch_on_merge": True})
        elif main is None and not info.get("delete_branch_on_merge"):
            self.do("delete branches after a merge", "PATCH", self.base, {"delete_branch_on_merge": True})
        if main is None:
            # Issues come before the first commit, so the only push to main already holds their numbers.
            if info or self.yes:
                self.state = read_state(self.gh, [e["slug"] for e in a["epics"]])
            self.labels()
            self.milestones()
            self.issues()
            self.first_push()
            self.protect()
            if self.yes:
                self.report_drift()
        elif self.gh.get(f"{self.base}/branches/main/protection") is None:
            self.protect()  # the run that made the first commit stopped before this
            if self.yes:
                self.report_drift()
        else:
            print("  the repo is already set up; `change-ledger issues` reports its drift")
        print(f"{self.count} change{'' if self.count == 1 else 's'}" + ("" if self.yes else
              ". Nothing was written: run again with --yes to do it") if self.count else "nothing to do")

    def remote_main(self) -> str | None:
        """The first commit of the remote's main, None while the repo is empty. Another history is refused."""
        try:
            commits = self.gh.pages(f"{self.base}/commits?sha=main")
        except ledger.GhError as err:
            if "HTTP 409" in str(err):  # GitHub's answer for a repo with no commit
                return None
            raise
        if not commits:
            if self.gh.pages(f"{self.base}/branches"):
                raise Stop(f"{self.url} has branches but no main: it was not made by repo-starter; nothing was changed")
            return None
        first = commits[-1]
        if first["commit"]["message"].splitlines()[0] != FIRST_COMMIT.format(name=self.a["name"]):
            raise Stop(f"{self.url} already has a history that repo-starter did not start; nothing was changed")
        return first["sha"]

    def check_folder(self) -> None:
        """The folder holds the files `new` wrote, or those plus the numbers of a run that stopped halfway."""
        if not self.folder.is_dir():
            raise Stop(f"{self.folder} does not exist: run `new` first")
        have, want = folder_files(self.folder), render(self.a)
        numbered = {"ROADMAP.md", "PROJECT_STATUS.md"} | {doc_path(e["slug"]) for e in self.a["epics"]}
        wrong = sorted(k for k in have.keys() | want.keys() if have.get(k) != want.get(k)
                       and not (k in numbered and k in have and self.unnumbered(have[k]) == self.unnumbered(want[k])))
        if wrong:
            raise Stop("the folder is not what `new` writes for these answers; nothing was changed:\n"
                       + "\n".join(f"  - {x}" for x in wrong[:20]))

    def unnumbered(self, text: str) -> str:
        text = re.sub(rf"\[({self.a['prefix']})-\d+\]\({re.escape(self.url)}/issues/\d+\)", r"\1-?", text)
        return re.sub(rf"\[([^\]]+)\]\({re.escape(self.url)}/milestone/\d+\)", r"\1", text)

    def labels(self) -> None:
        a, have = self.a, {x["name"].lower() for x in self.state["labels"]}
        if not self.yes and not self.exists:
            have = set(GITHUB_DEFAULT_LABELS)  # what GitHub gives a new repo
        scheme = ledger.scheme_labels([e["slug"] for e in a["epics"]], [x["slug"] for x in a["risk"]["areas"]])
        for name in GITHUB_DEFAULT_LABELS:
            if name in have:
                self.do(f"delete GitHub's label {name}", "DELETE", f"{self.base}/labels/{ledger.qlabel(name)}")
        for name, (color, description) in scheme.items():
            if name.lower() not in have:
                self.do(f"create label {name}", "POST", f"{self.base}/labels",
                        {"name": name, "color": color, "description": description})

    def milestones(self) -> None:
        have = {m["title"]: m["number"] for m in self.state["milestones"]}
        for m in self.a["milestones"]:
            n = have.get(m["title"])
            if n is None:
                made = self.do(f"open milestone {m['title']}", "POST", f"{self.base}/milestones",
                               {"title": m["title"], "description": m["value"]})
                n = made["number"] if made else None
            self.numbers["milestone:" + m["title"]] = n

    def one_issue(self, title: str, body: str, labels: list[str], milestone: int | None = None) -> dict | None:
        """The issue with this title, created and given its ID when needed. A run that stopped between the two
        finds it by its bare title, so it never makes a second one."""
        found = [i for i in self.state["issues"] if same_title(i, title)]
        if len(found) > 1:
            raise Stop(f"two issues are titled {title!r}: #{found[0]['number']} and #{found[1]['number']}")
        issue = found[0] if found else None
        if not issue:
            fields = {"title": title, "body": body, "labels": labels}
            if milestone:
                fields["milestone"] = milestone
            made = self.do(f"create issue: {title} ({', '.join(labels)})", "POST", f"{self.base}/issues", fields)
            if not made:
                self.do(f"title it {self.a['prefix']}-<its number>: {title}", "PATCH", "")
                return None
            issue = {"db": made["id"], "number": made["number"], "title": title, "parent": None, "blocked_by": []}
            self.state["issues"].append(issue)
        want = f"{issue_id(self.a, issue['number'])}: {title}"
        if issue["title"] != want:
            self.do(f"title it {want}", "PATCH", f"{self.base}/issues/{issue['number']}", {"title": want})
            issue["title"] = want
        return issue

    def issues(self) -> None:
        a, made = self.a, {}
        for e in a["epics"]:
            made["epic:" + e["slug"]] = self.one_issue(
                e["title"], ledger.epic_body(f"{a['owner']}/{a['name']}", e["slug"], e["definition"]),
                ["epic", f"epic:{e['slug']}"])
        for i in a.get("issues", []):
            labels = [f"epic:{i['epic']}", f"type:{i['type']}", f"risk:{i['risk']}", f"size:{i['size']}",
                      *(f"hi:{x}" for x in i.get("hi", []))]
            made["issue:" + i["key"]] = self.one_issue(i["title"], issue_body(i), labels,
                                                       self.numbers.get("milestone:" + i["milestone"]))
        for i in a.get("issues", []):
            issue, epic = made["issue:" + i["key"]], made["epic:" + i["epic"]]
            if not issue or not epic or issue["parent"] != epic["number"]:
                self.do(f"put \"{i['title']}\" under the epic {i['epic']}", "POST",
                        f"{self.base}/issues/{epic['number'] if epic else '?'}/sub_issues",
                        {"sub_issue_id": issue["db"] if issue else 0})
            for key in i.get("after", []):
                first = made["issue:" + key]
                if not issue or not first or first["number"] not in issue["blocked_by"]:
                    self.do(f"make \"{i['title']}\" wait for {key}", "POST",
                            f"{self.base}/issues/{issue['number'] if issue else '?'}/dependencies/blocked_by",
                            {"issue_id": first["db"] if first else 0})
        self.numbers.update({k: v["number"] for k, v in made.items() if v})

    def first_push(self) -> None:
        """The one push to main any agent tool makes: the first commit of a repo that has none."""
        self.count += 1
        print(("  " if self.yes else "  would ") + "make the first commit and push it to main")
        if not self.yes:
            return
        files = render(self.a, self.numbers)
        scan(self.a, files)
        write_files(self.folder, files)
        if not (self.folder / ".git").exists():
            self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        if self.git("status", "--porcelain") or self.git("rev-parse", "-q", "--verify", "HEAD", ok=True) is None:
            if self.git("rev-parse", "-q", "--verify", "HEAD", ok=True) is not None:
                raise Stop("the folder has a commit and other changes; nothing was pushed")
            self.git("commit", "-q", "-m", FIRST_COMMIT.format(name=self.a["name"]))
        if self.git("log", "--format=%s").splitlines() != [FIRST_COMMIT.format(name=self.a["name"])]:
            raise Stop("the folder has more than the first commit; nothing was pushed")
        if self.git("remote", "get-url", "origin", ok=True) is None:
            self.git("remote", "add", "origin", f"{self.url}.git")
        elif self.git("remote", "get-url", "origin") != f"{self.url}.git":
            raise Stop("the folder's origin is another repo; nothing was pushed")
        self.git("push", "-q", "-u", "origin", "main")

    def protect(self) -> None:
        """Only when main has no protection: a rule changed later is never overwritten."""
        self.do("protect main: up-to-date branches, the checks ci and pr-text, admins included", "PUT",
                f"{self.base}/branches/main/protection", {
                    "required_status_checks": {"strict": True, "contexts": list(REQUIRED_CHECKS)},
                    "enforce_admins": True, "required_pull_request_reviews": None, "restrictions": None})

    def report_drift(self) -> None:
        state = read_state(self.gh, [e["slug"] for e in self.a["epics"]])
        if not (self.folder / "ROADMAP.md").is_file():
            print("  drift not checked: the folder has no ROADMAP.md")
            return
        roadmap = (self.folder / "ROADMAP.md").read_text(encoding="utf-8")
        drift = ledger.epics_drift(ledger.read_block(self.folder), state, roadmap, self.folder)
        ledger.print_drift(drift, "ROADMAP.md", f"{self.a['owner']}/{self.a['name']}", len(state["issues"]))


# ---------------------------------------------------------------- command line

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="repo_starter.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("risk", "new", "publish"):
        p = sub.add_parser(name)
        p.add_argument("answers", type=Path)
        if name != "risk":
            p.add_argument("--dir", type=Path, required=True)
        if name == "publish":
            p.add_argument("--yes", action="store_true")
    args = parser.parse_args(argv)
    try:
        answers = read_answers(args.answers)
        if args.cmd == "risk":
            for x in answers["risk"]["areas"]:
                print(f"Hi   {x['slug']}: {x['covers']}\n     {', '.join(x['paths'])}")
            for x in answers["risk"].get("rules", []):
                print(f"{x['risk']:4} {x['why']}\n     {', '.join(x['paths'])}")
            batch = answers.get("batch")
            print("Med  everything else\n\nLevel 3 (agents merge at every risk): " + (f"ON. {batch['safe']}" if batch else "off"))
            print(f"\nOnce Filipe agrees: risk.approved = \"<date>\", risk.code = \"{risk_code(answers)}\"")
        elif args.cmd == "new":
            cmd_new(answers, args.dir)
        else:
            gh = GitHub(f"{answers['owner']}/{answers['name']}", args.yes)
            Publisher(answers, args.dir, gh, args.yes).run()
    except (Stop, ledger.GhError) as err:
        print(f"repo-starter: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
