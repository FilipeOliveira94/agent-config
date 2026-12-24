#!/usr/bin/env python3
"""The repo's own quick checks: risk rules, secrets, and scheduled jobs in working hours.

Copied from agent-config's tools/repo-starter/templates/check_repo.py. Standard library only.
Run from the repo root: python3 tools/check_repo.py
"""
import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

RISKS = ("Lo", "Med", "Hi")
RISK_FILE = ".github/risk.yml"

# The value is never printed, only the file, line and kind.
SECRETS = {
    "private key": re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})"),
    "AWS key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "Google key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    "Anthropic or OpenAI key": re.compile(r"\bsk-[A-Za-z0-9_-]{24,}"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "URL with a password": re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@<>{}$]+:[^\s/@<>{}$]+@"),
    "assigned secret": re.compile(
        r"(?i)\b[\w-]*(?:password|passwd|secret|token|api[_-]?key)\b[\"']?\s*[:=]\s*[\"'][^\"'\s$<{]{12,}[\"']"),
}
CRON = re.compile(r"\s*- cron: (['\"])([^'\"]+)\1\s*(?:#.*)?")  # the one form this file can read
CLOSED_UTC = range(12, 21)  # 9:00-18:00 in Sao Paulo (UTC-3, no daylight saving time)
DAYS = {name: n for n, name in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))}


# ---------------------------------------------------------------- risk rules

def parse_risk(text: str) -> tuple[str, list[dict]]:
    """(default, rules) of risk.yml. Only the form the repo starter writes is accepted: one `key: value`
    per line, with JSON values. Anything else is an error, so a rule can never be skipped in silence."""
    default, rules, top = None, [], {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.fullmatch(r"(  - |    |)([a-z]+):(?: (.+))?", line.rstrip())
        if not m:
            raise ValueError(f"line {n}: not in the expected form")
        lead, key, raw = m.groups()
        if key == "rules" and not lead and raw is None:
            top["rules"] = True
            continue
        try:
            value = json.loads(raw or "")
        except json.JSONDecodeError:
            raise ValueError(f"line {n}: the value of {key} is not valid JSON") from None
        if not lead:
            if key not in ("version", "default") or key in top:
                raise ValueError(f"line {n}: unexpected or repeated key {key}")
            top[key] = value
            continue
        if "rules" not in top:
            raise ValueError(f"line {n}: a rule before `rules:`")
        if lead == "  - ":
            rules.append({})
        if not rules or key in rules[-1] or key not in ("risk", "area", "why", "paths"):
            raise ValueError(f"line {n}: unexpected or repeated key {key}")
        rules[-1][key] = value
    default = top.get("default")
    if top.get("version") != 1 or default not in RISKS:
        raise ValueError("needs version 1 and a default of Lo, Med or Hi")
    for n, rule in enumerate(rules, 1):
        paths = rule.get("paths")
        if rule.get("risk") not in RISKS or not isinstance(rule.get("why"), str) or not rule["why"]:
            raise ValueError(f"rule {n}: needs a risk and a why")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
            raise ValueError(f"rule {n}: needs a list of paths")
        if (rule["risk"] == "Hi") != bool(rule.get("area")):
            raise ValueError(f"rule {n}: a Hi rule, and only a Hi rule, names its area")
    return default, rules


def rate(files, default: str, rules: list[dict]) -> str:
    """The highest rating among the files. A file takes its highest matching rule, or the default.
    In a pattern, `*` also matches `/`."""
    best = -1
    for path in files:
        hits = [RISKS.index(r["risk"]) for r in rules if any(fnmatch.fnmatchcase(path, p) for p in r["paths"])]
        best = max(best, max(hits) if hits else RISKS.index(default))
    return RISKS[best] if best >= 0 else default


# ---------------------------------------------------------------- secrets and schedules

def find_secrets(name: str, text: str) -> list[str]:
    return [f"{name}:{n}: looks like a secret ({kind})" for n, line in enumerate(text.splitlines(), 1)
            for kind, rx in SECRETS.items() if rx.search(line)]


def cron_values(field: str, low: int, high: int, names: dict | None = None) -> set[int]:
    out: set[int] = set()
    for part in field.lower().split(","):
        span, _, step = part.partition("/")
        if span == "*":
            first, last = low, high
        else:
            ends = [(names or {}).get(x, x) for x in span.split("-")]
            first, last = int(ends[0]), int(ends[-1])
            if step and len(ends) == 1:
                last = high
        if first > last:
            raise ValueError(f"bad cron field {field!r}")
        out |= set(range(first, last + 1, int(step or 1)))
    return out


def in_working_hours(cron: str) -> bool:
    """Whether a GitHub (UTC) cron can start on a weekday from 9:00 to 18:00 in Sao Paulo."""
    fields = cron.split()
    if len(fields) != 5:
        raise ValueError(f"not a five-field cron: {cron!r}")
    _, hour, day, _, weekday = fields
    if not cron_values(hour, 0, 23) & set(CLOSED_UTC):
        return False
    # With a day of the month set too, cron starts when either one matches, so any weekday is possible.
    days = {d % 7 for d in cron_values(weekday, 0, 7, DAYS)}
    return day != "*" or bool(days & {1, 2, 3, 4, 5})


def bad_schedules(name: str, text: str) -> list[str]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        code = re.sub(r"(^|\s)#.*", "", line)
        if re.search(r"\btimezone\b", code):
            out.append(f"{name}:{n}: write the schedule in UTC, without timezone")
        if not re.search(r"\b(cron|schedule)\b[\"']?\s*:", code) or re.fullmatch(r"\s*schedule:\s*", code):
            continue
        m = CRON.fullmatch(line)
        if not m:
            out.append(f"{name}:{n}: write each schedule on its own line, as `- cron: '17 13 * * 6'`")
            continue
        try:
            if in_working_hours(m.group(2).strip()):
                out.append(f"{name}:{n}: a scheduled job can start in working hours (Mon-Fri 9:00-18:00 Sao Paulo)")
        except ValueError as err:
            out.append(f"{name}:{n}: {err}")
    return out


def check_files(files: dict[str, str]) -> list[str]:
    """Problems in a repo's files, given as path -> text."""
    problems = []
    if RISK_FILE not in files:
        problems.append(f"{RISK_FILE} is missing")
    else:
        try:
            parse_risk(files[RISK_FILE])
        except ValueError as err:
            problems.append(f"{RISK_FILE}: {err}")
    for name, text in sorted(files.items()):
        problems += find_secrets(name, text)
        if name.startswith(".github/workflows/"):
            problems += bad_schedules(name, text)
    return problems


def main() -> int:
    listed = subprocess.run(["git", "ls-files", "-z"], capture_output=True, text=True, check=True).stdout
    files = {}
    for name in filter(None, listed.split("\0")):
        path = Path(name)
        if path.is_file() and not path.is_symlink():
            files[name] = path.read_text(encoding="utf-8", errors="replace")
    problems = check_files(files)
    for p in problems:
        print(p)
    print(f"{len(files)} files checked, {len(problems)} problem{'' if len(problems) == 1 else 's'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
