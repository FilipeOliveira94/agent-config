#!/usr/bin/env python3
"""change-ledger: a local database of changes per project, for Filipe's agent workflow.

One row per change (a PR, or work meant to become one): what it is, a short
summary, its Expected/Seen Risk and Size, and what it cost on the way to the
merge: questions to Filipe, plan and review rounds, rework after the PR opened,
CI failures and conflicts. Agents write twice per issue: `start` when the work
begins, and `finish` when the PR opens. `finish` reads the questions, plan
answers, review verdicts and feedback that the agent listed under "Questions and
decisions" in the PR text as they happened. `sync` reads what GitHub and each
roadmap already know, so nobody types PR numbers, line counts, CI states or
merge times. `sync` also adds up each change's token usage from Claude Code's local
transcripts (~/.claude/projects): counts only, never message text.

The data is one SQLite file outside every repository:
~/.local/share/change-ledger/ledger.db, or $CHANGE_LEDGER_DB. Towards GitHub the
tool only reads (`gh pr list`, `gh api` GET); it never posts, comments or
uploads, except where a command says it writes to the checkout's own repo behind a dry run (`issues --create`,
`issues --new/--new-epic/--move`, `migrate`). `export --format db` and `import` use a local path only.
Python 3.10+, standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import json
import os
import re
import sqlite3
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# CREATE ... IF NOT EXISTS never changes a table that already exists: bumping SCHEMA_VERSION needs an
# entry in MIGRATIONS with the statements that take version N-1 to N.
SCHEMA_VERSION = 4
TOKEN_TABLES = """CREATE TABLE IF NOT EXISTS token_sessions (  -- Claude Code transcripts already read
  session_id TEXT PRIMARY KEY,  -- the transcript's file name
  file_size  INTEGER,           -- bytes of the session's transcripts at the last read
  file_mtime REAL,              -- newest modification time among them; unchanged files are not read again
  synced_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS token_usage (  -- a session's calls in one project, on one branch: counts only
  id              INTEGER PRIMARY KEY,
  session_id      TEXT NOT NULL,
  project         TEXT,              -- from the calls' working directory; NULL outside every known project
  branch          TEXT,              -- the git branch the calls ran on
  change_id       INTEGER REFERENCES changes(id) ON DELETE SET NULL,  -- NULL: unattributed
  fresh_input     INTEGER NOT NULL DEFAULT 0,
  output          INTEGER NOT NULL DEFAULT 0,
  cache_read      INTEGER NOT NULL DEFAULT 0,
  cache_write     INTEGER NOT NULL DEFAULT 0,
  calls           INTEGER NOT NULL DEFAULT 0,  -- model calls, one per message id
  max_context     INTEGER NOT NULL DEFAULT 0,  -- largest input (fresh + cache read + cache write) of one call
  subagent_tokens INTEGER NOT NULL DEFAULT 0,  -- the part of the four counts spent in subagent transcripts
  models          TEXT,              -- JSON list of model ids
  first_ts        TEXT,
  last_ts         TEXT
);
CREATE INDEX IF NOT EXISTS token_usage_change ON token_usage(change_id);
CREATE INDEX IF NOT EXISTS token_usage_session ON token_usage(session_id);"""
MODEL_TABLE = """CREATE TABLE IF NOT EXISTS thread_models (
  source TEXT NOT NULL,
  record_id TEXT NOT NULL,
  thread_id TEXT NOT NULL,
  session_id TEXT,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  requested_effort TEXT,
  observed_at TEXT,
  PRIMARY KEY (source, record_id, provider, model)
);"""
MODEL_SESSION_INDEX = """CREATE INDEX IF NOT EXISTS thread_models_session
  ON thread_models(source, session_id, provider, model);"""
MIGRATIONS: dict[int, tuple[str, ...]] = {
    2: ("ALTER TABLE events ADD COLUMN source TEXT", "ALTER TABLE lessons ADD COLUMN source TEXT"),
    3: ("ALTER TABLE changes ADD COLUMN sessions TEXT", *TOKEN_TABLES.split(";\n")),
    4: (MODEL_TABLE, MODEL_SESSION_INDEX),
}
VIEWS_VERSION = "2"

RISKS = ("Lo", "Med", "Hi")
SIZES = ("Sm", "Md", "Lg")
STATUSES = ("planning", "awaiting_approval", "in_progress", "pr_open", "merged", "closed", "abandoned")
FINISHED = ("merged", "closed", "abandoned")
DEFAULT_BRANCHES = {"main", "master", "HEAD"}
STALE_HOURS = 48
SM_MAX, MD_MAX = 400, 1000  # hand-written lines, from the size scale in workflow.md
HOTSPOT_FILES = {"roadmap.md", "project_status.md", "changelog.md", "decisions.md", "status-log.md"}

ASK_REASONS = {
    "decision": "a choice that is Filipe's (scope, product, trade-off) and the issue did not settle",
    "context": "information that should have been in the repo; the answer names the file that should hold it",
    "access": "a permission, credential, setting or tool the agent could not use",
    "correction": "Filipe corrected a result or a misunderstanding",
    "blocked": "an environment failure: usage limit, broken tool, CI infrastructure",
}
LOG_KINDS = {
    "plan": "the plan is presented and waits for Filipe's approval",
    "approved": "Filipe approved the plan; the note lists his adjustments, if any",
    "rejected": "Filipe rejected the plan on substance",
    "ask": "stopped for Filipe outside a planned gate (needs --reason)",
    "answer": "Filipe answered the open question; the note says where the answer belongs",
    "checks": "local checks or tests ran (needs --verdict pass or fail)",
    "review": "one reviewer round (needs --actor and --verdict)",
    "feedback": "Filipe asked for changes after the PR opened",
    "note": "anything else worth keeping",
}
STATUS_AFTER = {"plan": "awaiting_approval", "approved": "in_progress", "rejected": "planning"}
IDLE_HOURS = 72  # a change in progress with no PR and no update for this long is flagged in `brief`

# The PR text's "Questions and decisions" section: one bullet per event, written when it happens.
NOTES_HEADING = "Questions and decisions"
NOTE_ASK = re.compile(r"^(decision|context|access|correction|blocked)\s*:\s*(.+)$", re.I)
NOTE_PLAN = re.compile(r"^plan\s*:?\s*(approved|rejected)\b[\s:,.-]*(.*)$", re.I)
NOTE_FEEDBACK = re.compile(r"^feedback\s*:\s*(.+)$", re.I)
NOTE_LESSON = re.compile(r"^lesson(?:\s+for\s+([^:]+?))?\s*:\s*(.+)$", re.I)
NOTE_NEW_ISSUE = re.compile(r"^new\s+issue\s*:\s*(.+)$", re.I)  # a row and GitHub issue added mid-work
# reviewers are subagents with hyphenated names (code-reviewer, privacy-auditor), so "checks: PASS" is not one
# The verdict words the reviewer agent files define. BLOCK and CHANGES NEEDED count as blocking (v_changes).
REVIEW_VERDICTS = ("PASS", "BLOCK", "APPROVED", "CHANGES NEEDED", "NEEDS FILIPE", "NEEDS INPUT")
BLOCKING_VERDICTS = ("BLOCK", "CHANGES NEEDED")  # the rounds v_changes counts as review_blocks
# Words a reviewer has used instead (aconta #15: "ACCEPT WITH NOTES"), recorded as the defined word they mean.
REVIEW_DRIFT = {"APPROVED WITH NOTES": "APPROVED", "ACCEPT WITH NOTES": "APPROVED", "ACCEPT": "APPROVED",
                "REJECTED": "CHANGES NEEDED", "REJECT": "CHANGES NEEDED", "FAIL": "BLOCK"}
_VERDICT_WORDS = sorted((*REVIEW_VERDICTS, *REVIEW_DRIFT), key=len, reverse=True)  # longest first
NOTE_REVIEW = re.compile(r"^([a-z][a-z0-9]*(?:[-_.][a-z0-9]+)+)\s*:\s*"
                         r"(" + "|".join(w.replace(" ", r"\s+") for w in _VERDICT_WORDS) + r")\b"
                         r"(?:(?<!ACCEPT)|(?!\s+with\b))"  # "ACCEPT with changes ..." is conditional, not a verdict: warn
                         r"[\s,.:;-]*(.*)$", re.I)
NOTE_REVIEWER = re.compile(r"^[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)+\s*:", re.I)  # a reviewer line, any word
NOTE_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")  # a bullet or a numbered item


# ---------------------------------------------------------------- basics

def die(msg: str, code: int = 1):
    print(f"change-ledger: {msg}", file=sys.stderr)
    raise SystemExit(code)


def warn(msg: str) -> None:
    print(f"change-ledger: warning: {msg}", file=sys.stderr)


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_ts(value: str | None) -> datetime | None:
    if not value or value.startswith("0001-"):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def hours_since(value: str | None) -> float:
    dt = parse_ts(value)
    return (now_utc() - dt).total_seconds() / 3600 if dt else 0.0


def fmt_age(value: str | None) -> str:
    dt = parse_ts(value)
    if not dt:
        return "?"
    secs = max((now_utc() - dt).total_seconds(), 0)
    if secs < 3600:
        return f"{secs // 60:.0f}m"
    if secs < 48 * 3600:
        return f"{secs / 3600:.0f}h"
    return f"{secs / 86400:.0f}d"


def fmt_hours(hours: float | None) -> str:
    if hours is None:
        return "-"
    if hours < 1:
        return f"{hours * 60:.0f}m"
    if hours < 48:
        return f"{hours:.1f}h"
    return f"{hours / 24:.1f}d"


def fmt_local(value: str | None) -> str:
    dt = parse_ts(value)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M") if dt else "-"


def pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def ratio(part: float, whole: float) -> float | None:
    return part / whole if whole else None


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def short(text: str | None, width: int = 70) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def parse_since(value: str | None) -> str | None:
    if not value:
        return None
    m = re.fullmatch(r"\s*(\d+)\s*([dh])\s*", value)
    if m:
        n = int(m.group(1))
        return iso(now_utc() - (timedelta(days=n) if m.group(2) == "d" else timedelta(hours=n)))
    dt = parse_ts(value if "T" in value else value + "T00:00:00")
    if not dt:
        die(f"--since takes 30d, 12h or a date like 2026-11-01, not {value!r}", 2)
    return iso(dt)


def md_table(headers: list[str], rows: list[list]) -> str:
    def cell(value) -> str:
        return "" if value is None else str(value).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


# ---------------------------------------------------------------- database

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS projects (
  name      TEXT PRIMARY KEY,   -- repository name, e.g. aconta
  repo      TEXT NOT NULL,      -- owner/name on GitHub
  path      TEXT,               -- main local clone
  profile   TEXT,               -- reviewed | solo, from the AGENTS.md "Agent workflow" block
  roadmap   TEXT,               -- roadmap path in the repo, when it has one
  synced_at TEXT
);

CREATE TABLE IF NOT EXISTS changes (
  id                 INTEGER PRIMARY KEY,
  project            TEXT NOT NULL REFERENCES projects(name),
  issue              TEXT,      -- roadmap issue ID (P1-03, I-01, 7.2); NULL for work outside the roadmap
  title              TEXT NOT NULL,
  kind               TEXT,      -- feat, fix, docs, chore, refactor, test, ci, build, perf, content, deps...
  summary            TEXT,      -- one or two sentences: what changed and why
  status             TEXT NOT NULL DEFAULT 'planning' CHECK (status IN
                       ('planning','awaiting_approval','in_progress','pr_open','merged','closed','abandoned')),
  exp_risk           TEXT CHECK (exp_risk IN ('Lo','Med','Hi')),
  seen_risk          TEXT CHECK (seen_risk IN ('Lo','Med','Hi')),
  exp_size           TEXT CHECK (exp_size IN ('Sm','Md','Lg')),
  seen_size          TEXT CHECK (seen_size IN ('Sm','Md','Lg')),
  rating_note        TEXT,      -- why a rating was set or changed
  profile            TEXT,      -- project profile when the change started
  model              TEXT,      -- dev model, e.g. claude-opus-5-6
  effort             TEXT,      -- dev effort, from CLAUDE_EFFORT when T3 sets it
  thread             TEXT,      -- T3 thread id, from T3CODE_THREAD_ID
  sessions           TEXT,      -- JSON list of Claude Code session ids, from CLAUDE_CODE_SESSION_ID
  branch             TEXT,
  pr                 INTEGER,
  pr_url             TEXT,
  author             TEXT,
  additions          INTEGER,
  deletions          INTEGER,
  files              INTEGER,
  code_lines         INTEGER,   -- lines added outside docs, lockfiles, generated files and binaries
  doc_lines          INTEGER,   -- lines added in docs (.md, .rst, .txt, docs/)
  paths              TEXT,      -- JSON list of changed paths, most-changed first
  commits            INTEGER,
  commits_after_open INTEGER,   -- commits pushed after the PR opened: rework
  ci                 TEXT CHECK (ci IN ('pass','fail','pending','none')),
  mergeable          TEXT,      -- MERGEABLE | CONFLICTING | UNKNOWN at the last sync
  conflicted         INTEGER NOT NULL DEFAULT 0,  -- 1 once a sync saw a conflict
  gh_comments        INTEGER,   -- comments and reviews on the PR page
  merge_after        TEXT,      -- PRs that must merge first, e.g. agent-config#7
  owner_actions      TEXT,      -- what Filipe does before or after the merge
  source             TEXT NOT NULL DEFAULT 'agent' CHECK (source IN ('agent','github')),
  created_at         TEXT NOT NULL,
  opened_at          TEXT,
  merged_at          TEXT,
  closed_at          TEXT,
  updated_at         TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS changes_pr ON changes(project, pr) WHERE pr IS NOT NULL;
CREATE INDEX IF NOT EXISTS changes_status ON changes(project, status);

CREATE TABLE IF NOT EXISTS events (
  id        INTEGER PRIMARY KEY,
  change_id INTEGER NOT NULL REFERENCES changes(id) ON DELETE CASCADE,
  ts        TEXT NOT NULL,
  kind      TEXT NOT NULL,   -- start, rated, plan, approved, rejected, ask, answer, checks, review,
                             -- feedback, new_issue, note; from sync: pr_opened, ready, ci, conflict, merged, closed
  reason    TEXT,            -- ask: decision | context | access | correction | blocked
  actor     TEXT,            -- dev, filipe, a reviewer's name, github
  verdict   TEXT,            -- review or checks verdict, CI state
  round     INTEGER,         -- plan round, or round per reviewer
  note      TEXT,
  source    TEXT             -- 'pr_text' when finish read it from the PR text; finish rewrites only those
);
CREATE INDEX IF NOT EXISTS events_change ON events(change_id, id);

CREATE TABLE IF NOT EXISTS lessons (
  id         INTEGER PRIMARY KEY,
  project    TEXT NOT NULL REFERENCES projects(name),
  change_id  INTEGER REFERENCES changes(id) ON DELETE SET NULL,
  ts         TEXT NOT NULL,
  text       TEXT NOT NULL,   -- what would have prevented the question, the rework or the failure
  target     TEXT,            -- where the fix belongs: AGENTS.md, workflow.md, the issue text, a test, CI...
  state      TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open','applied','dropped')),
  applied_in TEXT,            -- the PR or commit that applied it
  updated_at TEXT,
  source     TEXT             -- 'pr_text' when finish read it from the PR text
);

CREATE TABLE IF NOT EXISTS issues (   -- mirror of the roadmap on the default branch, refreshed by sync
  project   TEXT NOT NULL,
  issue     TEXT NOT NULL,
  title     TEXT,
  exp_risk  TEXT,
  seen_risk TEXT,
  exp_size  TEXT,
  seen_size TEXT,
  status    TEXT,
  synced_at TEXT NOT NULL,
  PRIMARY KEY (project, issue)
);

""" + TOKEN_TABLES + "\n" + MODEL_TABLE + "\n" + MODEL_SESSION_INDEX + "\n"

VIEWS = f"""
CREATE VIEW v_changes AS
WITH ev AS (
  SELECT change_id,
         SUM(kind = 'ask') AS asks,
         SUM(kind = 'ask' AND reason = 'decision') AS asks_decision,
         SUM(kind = 'ask' AND reason = 'context') AS asks_context,
         SUM(kind = 'ask' AND reason = 'access') AS asks_access,
         SUM(kind = 'ask' AND reason = 'correction') AS asks_correction,
         SUM(kind = 'ask' AND reason = 'blocked') AS asks_blocked,
         SUM(kind = 'plan') AS plan_rounds,
         SUM(kind = 'rejected') AS plan_rejections,
         SUM(kind = 'review') AS review_rounds,
         SUM(kind = 'review' AND verdict IN ('BLOCK', 'CHANGES NEEDED')) AS review_blocks,
         SUM(kind = 'feedback') AS feedback_rounds,
         SUM(kind = 'ci' AND verdict = 'fail') AS ci_failures
  FROM events GROUP BY change_id
),
tks AS (  -- per change and session
  SELECT change_id, session_id,
         SUM(fresh_input + output + cache_read + cache_write) AS tokens,
         SUM(output) AS output, SUM(cache_read) AS cache_read, SUM(cache_write) AS cache_write,
         SUM(fresh_input) AS fresh_input, SUM(calls) AS calls, MAX(max_context) AS max_context,
         SUM(subagent_tokens) AS subagent
  FROM token_usage WHERE change_id IS NOT NULL AND calls > 0 GROUP BY change_id, session_id
),
tk AS (
  SELECT change_id, SUM(tokens) AS tokens, SUM(output) AS tokens_output, SUM(cache_read) AS tokens_cache_read,
         SUM(cache_write) AS tokens_cache_write, SUM(fresh_input) AS tokens_input, SUM(calls) AS token_calls,
         MAX(max_context) AS token_max_context, SUM(subagent) AS token_subagent,
         COUNT(*) AS token_session_count, MAX(tokens) AS token_max_session
  FROM tks GROUP BY change_id
)
SELECT c.*,
       i.title AS issue_title,
       i.status AS issue_status,
       COALESCE(c.exp_risk, i.exp_risk) AS risk_expected,
       COALESCE(c.seen_risk, i.seen_risk) AS risk_seen,
       COALESCE(c.exp_size, i.exp_size) AS size_expected,
       COALESCE(c.seen_size, i.seen_size) AS size_seen,
       COALESCE(c.exp_risk, i.exp_risk, '-') || '/' || COALESCE(c.seen_risk, i.seen_risk, '-') AS risk,
       COALESCE(c.exp_size, i.exp_size, '-') || '/' || COALESCE(c.seen_size, i.seen_size, '-') AS size,
       CASE WHEN COALESCE(c.exp_risk, c.seen_risk, c.exp_size, c.seen_size) IS NOT NULL THEN 'ledger'
            WHEN COALESCE(i.exp_risk, i.seen_risk, i.exp_size, i.seen_size) IS NOT NULL THEN 'roadmap'
       END AS rating_from,
       CASE WHEN COALESCE(c.code_lines, 0) = 0 THEN NULL
            WHEN c.code_lines <= {SM_MAX} THEN 'Sm'
            WHEN c.code_lines <= {MD_MAX} THEN 'Md'
            ELSE 'Lg' END AS measured_size,
       COALESCE(ev.asks, 0) AS asks,
       COALESCE(ev.asks_decision, 0) AS asks_decision,
       COALESCE(ev.asks_context, 0) AS asks_context,
       COALESCE(ev.asks_access, 0) AS asks_access,
       COALESCE(ev.asks_correction, 0) AS asks_correction,
       COALESCE(ev.asks_blocked, 0) AS asks_blocked,
       COALESCE(ev.plan_rounds, 0) AS plan_rounds,
       COALESCE(ev.plan_rejections, 0) AS plan_rejections,
       COALESCE(ev.review_rounds, 0) AS review_rounds,
       COALESCE(ev.review_blocks, 0) AS review_blocks,
       COALESCE(ev.feedback_rounds, 0) AS feedback_rounds,
       COALESCE(ev.ci_failures, 0) AS ci_failures,
       CASE WHEN c.status = 'merged' AND COALESCE(c.commits_after_open, 0) = 0
                 AND COALESCE(ev.feedback_rounds, 0) = 0 THEN 'clean'
            WHEN c.status = 'merged' THEN 'rework'
            WHEN c.status IN ('closed', 'abandoned') THEN 'dropped'
            WHEN c.status = 'pr_open' THEN 'open'
            ELSE 'in_progress' END AS outcome,
       ROUND((julianday(c.merged_at) - julianday(c.opened_at)) * 24, 2) AS hours_to_merge,
       (COALESCE(c.author, '') LIKE 'app/%' OR COALESCE(c.author, '') LIKE '%[bot]') AS bot,
       tk.tokens, tk.tokens_output, tk.tokens_cache_read, tk.tokens_cache_write, tk.tokens_input,
       tk.token_calls, tk.token_max_context, tk.token_session_count, tk.token_max_session,
       ROUND(1.0 * tk.token_subagent / NULLIF(tk.tokens, 0), 3) AS token_subagent_share
FROM changes c
LEFT JOIN ev ON ev.change_id = c.id
LEFT JOIN tk ON tk.change_id = c.id
LEFT JOIN issues i ON i.project = c.project AND i.issue = c.issue;
"""

CHANGE_COLUMNS = {
    "issue", "title", "kind", "summary", "status", "exp_risk", "seen_risk", "exp_size", "seen_size",
    "rating_note", "profile", "model", "effort", "thread", "sessions", "branch", "pr", "pr_url", "author", "additions",
    "deletions", "files", "code_lines", "doc_lines", "paths", "commits", "commits_after_open", "ci",
    "mergeable", "conflicted", "gh_comments", "merge_after", "owner_actions", "source", "opened_at",
    "merged_at", "closed_at",
}


def db_path() -> Path:
    env = os.environ.get("CHANGE_LEDGER_DB")
    if env:
        return Path(env).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "change-ledger" / "ledger.db"


_CONNECTIONS: list[sqlite3.Connection] = []  # closed by main() when the command ends


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=15)
    _CONNECTIONS.append(con)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 15000")
    con.execute("PRAGMA foreign_keys = ON")
    if con.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
        with contextlib.suppress(sqlite3.OperationalError):  # another process may hold the lock
            con.execute("PRAGMA journal_mode = WAL")
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        die(f"{path} uses schema {version}; this change-ledger knows {SCHEMA_VERSION}. Pull agent-config.")
    # Each upgrade runs under BEGIN IMMEDIATE: a second process starting at the same moment waits for
    # the first one instead of colliding with it.
    if version == 0:  # a new database; IF NOT EXISTS makes a second run harmless
        con.executescript(f"BEGIN IMMEDIATE;\n{SCHEMA}\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;")
    elif version < SCHEMA_VERSION:
        con.execute("BEGIN IMMEDIATE")
        version = con.execute("PRAGMA user_version").fetchone()[0]  # another process may have upgraded it
        for step in range(version + 1, SCHEMA_VERSION + 1):
            if step not in MIGRATIONS:
                con.rollback()
                die(f"{path}: no migration to schema {step}")
            for statement in MIGRATIONS[step]:
                try:
                    con.execute(statement)
                except sqlite3.OperationalError as err:  # a column the current SCHEMA already created
                    if "duplicate column" not in str(err):
                        raise
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        con.commit()
    views = con.execute("SELECT value FROM meta WHERE key = 'views'").fetchone()
    if not views or views[0] != VIEWS_VERSION:
        con.executescript(f"BEGIN IMMEDIATE;\nDROP VIEW IF EXISTS v_changes;\n{VIEWS}\n"
                          f"INSERT INTO meta(key, value) VALUES ('views', '{VIEWS_VERSION}') "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value;\nCOMMIT;")
    return con


def meta_get(con, key: str) -> str | None:
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def meta_set(con, key: str, value: str) -> None:
    con.execute("INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def get_change(con, cid: int):
    return con.execute("SELECT * FROM changes WHERE id = ?", (cid,)).fetchone()


def update_change(con, cid: int, **fields) -> None:
    fields = {k: v for k, v in fields.items() if k in CHANGE_COLUMNS}
    if not fields:
        return
    fields["updated_at"] = iso(now_utc())
    assignments = ", ".join(f"{k} = ?" for k in fields)
    con.execute(f"UPDATE changes SET {assignments} WHERE id = ?", (*fields.values(), cid))


def add_event(con, cid: int, kind: str, ts: str | None = None, reason: str | None = None,
              actor: str | None = None, verdict: str | None = None, round: int | None = None,
              note: str | None = None, source: str | None = None) -> None:
    con.execute("INSERT INTO events(change_id, ts, kind, reason, actor, verdict, round, note, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, ts or iso(now_utc()), kind, reason, actor, verdict, round, note, source))


# ---------------------------------------------------------------- git and projects

GITHUB_REMOTE = re.compile(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/*$", re.I)
PROFILE_RE = re.compile(r"\*\*Profile:\*\*\s*`?(reviewed|solo)\b", re.I)
# "- **Plan stops:** Hi risk or Lg size" (a note may follow the name: "**Plan stops (exception, 2026-11-26):**").
# Only the text before the first ";" and before a negation ("Hi risk, not Med risk") counts, and only
# ratings named with their axis: "Med risk", "Lg size".
PLAN_STOPS_RE = re.compile(r"^\s*[-*]\s*\*\*Plan stops\b[^*\n]*\*\*:?[ \t]*([^;\n]*)", re.I | re.M)
LEVEL_3_RE = re.compile(r"^- \*\*Batch mode, level 3 \(", re.M)  # workflow.md, "Level 3": the exact form
PLAN_STOP_NEGATION = re.compile(r"\b(?:not|except|unless)\b", re.I)
PLAN_STOP_RATING = re.compile(r"`?\b(Lo|Med|Hi|Sm|Md|Lg)`?\s+(risk|size)\b", re.I)


def git(cwd, *args) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def checkout_info(cwd) -> tuple[str, str, str, str] | None:
    """(name, owner/name, checkout top, main clone) for a GitHub checkout, or None."""
    top = git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return None
    m = GITHUB_REMOTE.search(git(top, "remote", "get-url", "origin") or "")
    if not m:
        return None
    common = git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    main = str(Path(common).parent) if common else top
    return m.group(2), f"{m.group(1)}/{m.group(2)}", top, main


def current_branch(cwd) -> str | None:
    branch = git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    return None if not branch or branch in DEFAULT_BRANCHES else branch


def read_profile(top) -> str | None:
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = Path(top) / name
        if path.is_file():
            m = PROFILE_RE.search(path.read_text(encoding="utf-8", errors="replace"))
            if m:
                return m.group(1).lower()
    return None


def read_plan_stops(top) -> tuple[set[str], set[str]] | None:
    """The risks and sizes whose plan stops for Filipe, from the "Plan stops" line of the project's
    Agent workflow block; both empty for "none" in a level 3 project; None when there is no such line
    or it names no rating (workflow.md's default)."""
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = Path(top) / name
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            m = PLAN_STOPS_RE.search(text)
            if m:
                risks, sizes = set(), set()
                if re.fullmatch(r"\W*none\W*", m.group(1), re.I):
                    return (risks, sizes) if LEVEL_3_RE.search(text) else None
                for word, axis in PLAN_STOP_RATING.findall(PLAN_STOP_NEGATION.split(m.group(1), 1)[0]):
                    word = word.capitalize()
                    if axis.lower() == "risk" and word in RISKS:
                        risks.add(word)
                    elif axis.lower() == "size" and word in SIZES:
                        sizes.add(word)
                return (risks, sizes) if risks or sizes else None
    return None


def plan_stops(risk: str, size: str, rule: tuple[set[str], set[str]] | None) -> bool:
    """Whether a change with this expected rating stopped for Filipe's plan approval."""
    if rule is None:  # workflow.md: everything above Sm + Lo
        return (risk, size) != ("Lo", "Sm")
    return risk in rule[0] or size in rule[1]


def ensure_project(con, name: str, repo: str, path: str | None = None, profile: str | None = None) -> None:
    con.execute("INSERT INTO projects(name, repo, path, profile) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET repo = excluded.repo, "
                "path = COALESCE(excluded.path, projects.path), "
                "profile = COALESCE(projects.profile, excluded.profile)",  # sync sets it from the default branch
                (name, repo, path, profile))


def here(con, project: str | None = None):
    """The project row for --project or for the checkout in the working directory."""
    info = checkout_info(Path.cwd())
    if project:
        row = con.execute("SELECT * FROM projects WHERE name = ?", (project,)).fetchone()
        if row:
            return row, (info if info and info[0] == project else None)
        if not (info and info[0] == project):
            die(f"unknown project {project!r}: run inside its checkout once, or run `change-ledger sync`", 2)
    if not info:
        die("not inside a GitHub checkout: cd into the repo or pass --project (or --id for a known change)", 2)
    name, repo, top, main = info
    ensure_project(con, name, repo, main, read_profile(top))
    con.commit()
    return con.execute("SELECT * FROM projects WHERE name = ?", (name,)).fetchone(), info


def scan_roots() -> list[Path]:
    env = os.environ.get("CHANGE_LEDGER_ROOTS")
    if env:
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p]
    return [Path.home()]


def allowed_owners(con) -> set[str]:
    env = os.environ.get("CHANGE_LEDGER_OWNERS")
    if env:
        return {o.strip().lower() for o in env.split(",") if o.strip()}
    user = meta_get(con, "gh_user")
    if not user:
        try:
            user = gh(["api", "user", "--jq", ".login"]).strip()
        except GhError:
            user = ""
        if user:
            meta_set(con, "gh_user", user)
    return {user.lower()} if user else set()


def discover(con) -> list[sqlite3.Row]:
    """Register every clone owned by the allowed owners under the scan roots (one level deep)."""
    owners = allowed_owners(con)
    if not owners:
        warn("cannot tell whose repos to scan (gh not logged in?); set CHANGE_LEDGER_OWNERS")
    else:
        for root in scan_roots():
            try:
                dirs = sorted(d for d in root.iterdir() if d.is_dir())
            except OSError:
                continue
            for d in dirs:
                if not (d / ".git").exists():
                    continue
                info = checkout_info(d)
                if not info or info[1].split("/")[0].lower() not in owners:
                    continue
                name, repo, top, main = info
                if Path(main).resolve() != d.resolve():
                    continue  # a worktree: its main clone stands for the project
                ensure_project(con, name, repo, main, read_profile(d))
        con.commit()
    return con.execute("SELECT * FROM projects ORDER BY name").fetchall()


# ---------------------------------------------------------------- titles, issues, paths, CI

CONVENTIONAL = re.compile(r"^\s*(?P<type>[A-Za-z]+)(?:\((?P<scope>[^)]*)\))?!?:\s*\S")
KINDS = {"feat", "fix", "docs", "chore", "refactor", "test", "ci", "build", "perf", "style", "revert",
         "content", "deps"}
BRANCH_KINDS = {"brand": "content", "dependabot": "deps"}
ISSUE_RE = r"(?:[A-Za-z]{1,4}\d{0,2}-\d{1,5}|\d{1,2}\.\d{1,2})"  # PLT-57 (epics) or legacy P1-03, 7.2
NOT_ISSUES = {"ADR", "DP", "D", "RFC", "CVE", "GH", "PR", "UTF", "SHA", "HTTP", "ISO", "NODE", "GPT", "WEB", "TLS",
              "SSL", "IPV", "CSS", "HTML", "ES", "PY", "PG", "WIP"}


def norm_issue(token: str | None) -> str | None:
    token = (token or "").strip().strip("()[]`*").upper()
    if not re.fullmatch(ISSUE_RE, token):
        return None
    if "-" in token and token.split("-")[0].rstrip("0123456789") in NOT_ISSUES:
        return None
    return token


def kind_of(title: str | None, branch: str | None) -> str | None:
    m = CONVENTIONAL.match(title or "")
    if m:
        kind, scope = m.group("type").lower(), (m.group("scope") or "").lower()
        if scope.startswith("deps"):
            return "deps"
        if kind in KINDS:
            return kind
    prefix = (branch or "").split("/", 1)[0].lower()
    return BRANCH_KINDS.get(prefix) or (prefix if prefix in KINDS else None)


def issue_of(title: str | None, branch: str | None) -> str | None:
    m = CONVENTIONAL.match(title or "")
    if m and m.group("scope"):
        for token in re.split(r"[,\s/]+", m.group("scope")):
            found = norm_issue(token)
            if found:
                return found
    for token in re.findall(r"\(([^()]{1,12})\)", title or ""):
        found = norm_issue(token)
        if found and "-" in found:
            return found
    if branch and "/" in branch:
        m = re.match(rf"({ISSUE_RE})(?=-|$)", branch.split("/", 1)[1], re.I)
        if m:
            return norm_issue(m.group(1))
    return None


LOCKFILES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "uv.lock",
             "poetry.lock", "pipfile.lock", "cargo.lock", "composer.lock", "gemfile.lock", "go.sum"}
SKIP_SUFFIXES = (".min.js", ".min.css", ".map", ".snap", ".lock", ".png", ".jpg", ".jpeg", ".gif", ".webp",
                 ".avif", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".pdf", ".zip", ".gz",
                 ".mp4", ".webm", ".mp3", ".wav")
SKIP_DIRS = ("dist/", "build/", "node_modules/", "vendor/", ".astro/", "coverage/", "__snapshots__/")
DOC_SUFFIXES = (".md", ".markdown", ".rst", ".txt", ".adoc")


def classify_path(path: str) -> str:
    """'code', 'doc' or 'skip' (lockfiles, generated files, binaries), for the measured size."""
    p = path.lower()
    name = p.rsplit("/", 1)[-1]
    if name in LOCKFILES or p.endswith(SKIP_SUFFIXES) or any(p.startswith(d) or f"/{d}" in p for d in SKIP_DIRS):
        return "skip"
    if name.startswith("requirements") and name.endswith(".txt"):
        return "code"
    if p.endswith(DOC_SUFFIXES) or p.startswith("docs/") or name.startswith(("license", "copying", "notice")):
        return "doc"
    return "code"


CI_FAIL = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}
CI_PENDING = {"PENDING", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "EXPECTED"}


def ci_state(rollup) -> tuple[str, str | None]:
    """('pass' | 'fail' | 'pending' | 'none', names of failing checks)."""
    if not rollup:
        return "none", None
    failing, pending = [], False
    for check in rollup:
        name = check.get("name") or check.get("context") or "check"
        state = (check.get("conclusion") or check.get("state") or check.get("status") or "").upper()
        if state in CI_FAIL:
            failing.append(name)
        elif state in CI_PENDING or not state:
            pending = True
    if failing:
        return "fail", ", ".join(failing[:5])
    return ("pending", None) if pending else ("pass", None)


def hot_paths(paths_json: str | None, limit: int = 3) -> list[str]:
    try:
        paths = json.loads(paths_json or "[]")
    except ValueError:
        return []
    if not isinstance(paths, list):
        return []
    hot = [p for p in paths if p.rsplit("/", 1)[-1].lower() in HOTSPOT_FILES]
    rest = [p for p in paths if p not in hot]
    picked = (hot + rest)[:limit]
    extra = len(paths) - len(picked)
    return picked + ([f"+{extra} more"] if extra > 0 else [])


# ---------------------------------------------------------------- GitHub (read-only)

class GhError(Exception):
    def __init__(self, message: str, stdout: str = ""):
        super().__init__(message)
        self.stdout = stdout  # what gh printed anyway: GraphQL sends partial data along with some errors


TRANSIENT = re.compile(r"internet connection|timed out|timeout|connection reset|HTTP 50[234]|EOF", re.I)


def gh(args: list[str], timeout: int = 120, retries: int = 1) -> str:
    try:
        proc = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise GhError("gh (GitHub CLI) is not on PATH") from None
    except subprocess.TimeoutExpired:
        if retries:
            return gh(args, timeout, retries - 1)
        raise GhError(f"gh {' '.join(args[:2])} timed out") from None
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout or "").strip().splitlines()
        message = lines[-1] if lines else f"gh exited with {proc.returncode}"
        if retries and TRANSIENT.search(message):
            time.sleep(2)
            return gh(args, timeout, retries - 1)
        raise GhError(message, proc.stdout or "")
    return proc.stdout


# Only the fields the ledger uses, so a page of 50 PRs stays far below GraphQL's node limit
# (`gh pr list --json commits` also pulls every commit's authors and hits it at 100 PRs).
# commits(last: 100): rework commits are the newest ones; parents tells a merge commit (catching up with
# the base branch, not rework) from the rest. draftEvents: the first of these events tells
# whether the PR opened as a draft (ReadyForReviewEvent first) or was converted later. lastReady: when
# it was last marked ready, for the `ready` event.
PR_FIELDS = """
fragment pr on PullRequest {
  number title url state isDraft createdAt mergedAt closedAt headRefName headRefOid baseRefName
  mergeCommit { oid }
  additions deletions changedFiles mergeable
  author { __typename login }
  comments { totalCount }
  reviews { totalCount }
  files(first: 100) { pageInfo { hasNextPage endCursor } nodes { path additions deletions } }
  commits(last: 100) { totalCount nodes { commit { authoredDate parents { totalCount } } } }
  draftEvents: timelineItems(itemTypes: [READY_FOR_REVIEW_EVENT, CONVERT_TO_DRAFT_EVENT], first: 1) {
    nodes { __typename ... on ReadyForReviewEvent { createdAt } ... on ConvertToDraftEvent { createdAt } }
  }
  lastReady: timelineItems(itemTypes: [READY_FOR_REVIEW_EVENT], last: 1) {
    nodes { ... on ReadyForReviewEvent { createdAt } }
  }
  last: commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 50) { nodes {
    __typename
    ... on CheckRun { name status conclusion }
    ... on StatusContext { context state }
  } } } } } }
}
"""

PR_QUERY = """
query($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: $first, after: $after, orderBy: {field: CREATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes { ...pr }
    }
  }
}
""" + PR_FIELDS

FILES_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      files(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { path additions deletions } }
    }
  }
}
"""


def normalize_pr(node: dict) -> dict:
    author = node.get("author") or {}
    login = author.get("login")
    if login and author.get("__typename") == "Bot":
        login = f"app/{login}"  # the form `gh pr list` prints, e.g. app/dependabot
    last = (node.get("last") or {}).get("nodes") or [{}]
    rollup = (last[0].get("commit") or {}).get("statusCheckRollup") or {}
    files = node.get("files") or {}
    more_files = files.get("pageInfo") or {}
    commits = node.get("commits") or {}
    first_event = ((node.get("draftEvents") or {}).get("nodes") or [None])[0] or {}
    last_ready = ((node.get("lastReady") or {}).get("nodes") or [None])[0] or {}
    if first_event.get("__typename") == "ReadyForReviewEvent":
        review_since = first_event.get("createdAt")  # opened as a draft: review starts when it was marked ready
    elif node.get("isDraft") and not first_event:
        review_since = None  # a draft that was never ready for review
    else:
        review_since = node.get("createdAt")
    return {
        "number": node["number"], "title": node.get("title"), "url": node.get("url"),
        "state": node.get("state"), "isDraft": node.get("isDraft"), "createdAt": node.get("createdAt"),
        "reviewSince": review_since, "lastReadyAt": last_ready.get("createdAt"),
        "mergedAt": node.get("mergedAt"), "closedAt": node.get("closedAt"),
        "headRefName": node.get("headRefName"), "headRefOid": node.get("headRefOid"),
        "baseRefName": node.get("baseRefName"),
        "mergeCommit": (node.get("mergeCommit") or {}).get("oid"), "additions": node.get("additions"),
        "deletions": node.get("deletions"), "changedFiles": node.get("changedFiles"),
        "mergeable": node.get("mergeable"), "author": {"login": login},
        "comments_count": (node.get("comments") or {}).get("totalCount", 0),
        "reviews_count": (node.get("reviews") or {}).get("totalCount", 0),
        "files": files.get("nodes") or [],
        "files_after": more_files.get("endCursor") if more_files.get("hasNextPage") else None,
        "commits": [n.get("commit") or {} for n in commits.get("nodes") or []],
        "commit_count": commits.get("totalCount"),
        "statusCheckRollup": (rollup.get("contexts") or {}).get("nodes") or [],
    }


def graphql(query: str, **variables) -> dict:
    """The `data` of a read-only GraphQL query; ints go as typed fields (-F), the rest as strings (-f)."""
    args = ["api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if value is not None:
            args += ["-F" if isinstance(value, int) else "-f", f"{key}={value}"]
    return json.loads(gh(args) or "{}").get("data") or {}


def fetch_prs(repo: str, limit: int) -> list[dict]:
    """The most recent `limit` PRs of owner/name, newest first."""
    owner, name = repo.split("/", 1)
    prs: list[dict] = []
    after = None
    while len(prs) < limit:
        repository = graphql(PR_QUERY, owner=owner, name=name, first=min(50, limit - len(prs)),
                             after=after).get("repository")
        if repository is None:
            raise GhError(f"{repo}: repository not found or not visible to gh")
        page = repository["pullRequests"]
        prs += [normalize_pr(n) for n in page["nodes"]]
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    return complete_files(repo, prs)


def fetch_prs_by_number(repo: str, numbers: list[int]) -> tuple[list[dict], list[int]]:
    """Given PRs of owner/name, 25 per query, and the numbers GitHub does not have."""
    owner, name = repo.split("/", 1)
    prs: list[dict] = []
    missing: list[int] = []
    for i in range(0, len(numbers), 25):
        fields = " ".join(f"p{int(n)}: pullRequest(number: {int(n)}) {{ ...pr }}" for n in numbers[i:i + 25])
        query = ("query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { "
                 + fields + " } }" + PR_FIELDS)
        try:
            data = graphql(query, owner=owner, name=name)
        except GhError as err:
            # An unknown number gets a NOT_FOUND error and a null alias; gh exits 1 but still prints
            # the other PRs. Any other error stops the sync of this project.
            try:
                body = json.loads(err.stdout or "{}")
            except ValueError:
                raise err from None
            if (not isinstance(body, dict) or not body.get("errors")
                    or any(e.get("type") != "NOT_FOUND" for e in body["errors"])):
                raise err from None
            data = body.get("data") or {}
        repository = data.get("repository") or {}
        prs += [normalize_pr(n) for n in repository.values() if n]
        missing += [int(alias[1:]) for alias, n in repository.items() if n is None]
    return complete_files(repo, prs), missing


def complete_files(repo: str, prs: list[dict]) -> list[dict]:
    """Read the files past the first 100 of a large PR, so its line counts cover every file."""
    owner, name = repo.split("/", 1)
    for pr in prs:
        after = pr.pop("files_after", None)
        while after:
            data = graphql(FILES_QUERY, owner=owner, name=name, number=pr["number"], after=after)
            files = ((data.get("repository") or {}).get("pullRequest") or {}).get("files") or {}
            pr["files"] = pr["files"] + (files.get("nodes") or [])
            page = files.get("pageInfo") or {}
            after = page.get("endCursor") if page.get("hasNextPage") else None
    return prs


ROADMAP_PATHS = ("ROADMAP.md", "docs/ROADMAP.md")


def fetch_file(repo: str, path: str) -> str | None:
    """A file from the default branch (GET), or None when it does not exist."""
    try:
        return gh(["api", "-H", "Accept: application/vnd.github.raw", f"repos/{repo}/contents/{path}"])
    except GhError as err:
        if "404" in str(err) or "Not Found" in str(err):
            return None
        raise


def fetch_roadmap(repo: str) -> tuple[str, str] | None:
    for path in ROADMAP_PATHS:
        text = fetch_file(repo, path)
        if text is not None:
            return path, text
    return None


# ---------------------------------------------------------------- roadmap mirror

RISK_CELL = re.compile(r"^(Lo|Med|Hi|-)\s*/\s*(Lo|Med|Hi|-)$")
SIZE_CELL = re.compile(r"^(Sm|Md|Lg|-)\s*/\s*(Sm|Md|Lg|-)$")
HEADING = re.compile(r"^#{2,6}\s+(.+)$")
MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
ISSUE_LINK_SUFFIX = re.compile(r"\s*\(#\d+\)\s*$")  # "Case study ([#29](…))" once the link is stripped


def strip_md(text: str) -> str:
    """The cell's text without code spans, bold or link targets: "[P0-01](…/issues/8)" reads "P0-01"."""
    return MD_LINK.sub(r"\1", text or "").replace("`", "").replace("**", "").strip()


def split_rating(cell: str | None, pattern) -> tuple[str | None, str | None]:
    m = pattern.match(strip_md(cell or ""))
    if not m:
        return None, None
    return tuple(None if part == "-" else part for part in m.groups())


def table_cells(line: str) -> list[str] | None:
    text = line.strip()
    if not text.startswith("|"):
        return None
    text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", text)]


def roadmap_cells(text: str):
    """Yield (issue ID, field, line number, cell index, value) for each roadmap cell an issue owns.

    Field is title, status, risk, size or acceptance. Reads both layouts in use: issue tables with
    "Expected/Seen Risk" and "Expected/Seen Size" columns, and one key/value table per issue under a
    heading that starts with the ID (its title comes from the heading, with line number None). In a table
    whose ID column is "ID", an "Issue" column holds the title and a "Scope" column stands in for
    "Acceptance" (plantao). An ID may be a link to its GitHub issue.
    """
    lines = text.splitlines()
    heading: tuple[str, str] | None = None
    i = 0
    while i < len(lines):
        h = HEADING.match(lines[i].strip())
        if h:
            first, _, rest = h.group(1).strip().partition(" ")
            iid = norm_issue(first.rstrip(":.—-"))
            heading = (iid, rest.strip(" —-:")) if iid else None
            i += 1
            continue
        cells = table_cells(lines[i])
        if cells and "Expected/Seen Risk" in cells and "Expected/Seen Size" in cells:
            col = {strip_md(c): n for n, c in enumerate(cells)}
            id_col = col.get("ID", col.get("Issue", 0))
            title_col = col.get("Title", col.get("Issue") if "ID" in col else None)
            fields = [("title", title_col), ("status", col.get("Status")),
                      ("risk", col.get("Expected/Seen Risk")), ("size", col.get("Expected/Seen Size")),
                      ("acceptance", col.get("Acceptance", col.get("Scope"))), ("milestone", col.get("Milestone")),
                      ("scope", col.get("Scope")), ("criteria", col.get("Acceptance"))]
            i += 1
            while i < len(lines):
                row = table_cells(lines[i])
                if row is None:
                    break
                i += 1
                if all(re.fullmatch(r":?-{3,}:?", c) for c in row if c):
                    continue
                iid = norm_issue(strip_md(row[id_col])) if id_col < len(row) else None
                if not iid or len(row) <= max(col["Expected/Seen Risk"], col["Expected/Seen Size"]):
                    continue
                for field, n in fields:
                    if n is not None and n < len(row):
                        yield iid, field, i - 1, n, row[n]
            continue
        if cells and heading and len(cells) >= 2:
            field = {"Expected/Seen Risk": "risk", "Expected/Seen Size": "size", "Status": "status",
                     "Acceptance": "acceptance", "Scope": "scope"}.get(strip_md(cells[0]))
            if field:
                yield heading[0], "title", None, None, heading[1]
                yield heading[0], field, i, 1, cells[1]
                if field == "acceptance":
                    yield heading[0], "criteria", i, 1, cells[1]
        i += 1


def parse_roadmap(text: str) -> dict[str, dict]:
    """Issue ID -> {title, risk: (exp, seen), size: (exp, seen), status, acceptance, scope, criteria}.
    `acceptance` falls back to a Scope column (phases issue bodies); `criteria` is an Acceptance column or key
    only, and `scope` a Scope column or key only (the epics migration keeps them apart)."""
    issues: dict[str, dict] = {}
    for iid, field, line, _, value in roadmap_cells(text):
        rec = issues.setdefault(iid, {})
        if field == "risk":
            rec["risk"] = split_rating(value, RISK_CELL)
        elif field == "size":
            rec["size"] = split_rating(value, SIZE_CELL)
        elif field == "title" and line is None:  # from the heading: only names an issue it opens
            rec.setdefault("title", strip_md(value))
        elif field == "title":
            rec["title"] = ISSUE_LINK_SUFFIX.sub("", strip_md(value))
        elif field in ("acceptance", "scope", "criteria"):
            rec[field] = value.strip().replace("\\|", "|")  # markdown kept: `@scope/pkg` stays code, not a mention
        else:
            rec[field] = strip_md(value)
    return issues


def import_roadmap(con, project: str, path: str, text: str) -> int:
    issues = parse_roadmap(text)
    ts = iso(now_utc())
    con.execute("UPDATE projects SET roadmap = ? WHERE name = ?", (path, project))
    for iid, rec in issues.items():
        exp_risk, seen_risk = rec.get("risk") or (None, None)
        exp_size, seen_size = rec.get("size") or (None, None)
        con.execute(
            "INSERT INTO issues(project, issue, title, exp_risk, seen_risk, exp_size, seen_size, status, synced_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(project, issue) DO UPDATE SET "
            "title = excluded.title, exp_risk = excluded.exp_risk, seen_risk = excluded.seen_risk, "
            "exp_size = excluded.exp_size, seen_size = excluded.seen_size, status = excluded.status, "
            "synced_at = excluded.synced_at",
            (project, iid, rec.get("title"), exp_risk, seen_risk, exp_size, seen_size, rec.get("status"), ts))
    con.execute("DELETE FROM issues WHERE project = ? AND synced_at <> ?", (project, ts))
    return len(issues)


# ---------------------------------------------------------------- GitHub issues

# Each roadmap issue not done has one GitHub issue titled "<ID>: <title>" (frameworks/phases.md, "GitHub issues").
# The title prefix is the whole mapping: the roadmap needs no column for it.
DONE_STATUSES = {"delivered", "verified", "withdrawn", "done", "merged", "closed", "cancelled", "canceled"}
GH_TITLE_ID = re.compile(r"^\s*(" + ISSUE_RE + r")\s*:")
PHASE_PREFIX = re.compile(r"^([A-Za-z]*\d+)[-.]")
CLOSING = r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#{n}\b"
LINKING = r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?)\s*:?\s+#{n}\b"  # closes it, or only advances it
LABEL_COLORS = {"phase": "1d76db", "risk": "d93f0b", "size": "0e8a16"}


def row_done(rec: dict) -> bool:
    status = (rec.get("status") or "").strip().split(" ")[0].strip(".,;:").lower()
    return status in DONE_STATUSES


def github_issue_ids(issues: list[dict]) -> dict[str, list[dict]]:
    """Roadmap issue ID -> the GitHub issues whose title starts with "<ID>:" (exact ID, any case)."""
    found: dict[str, list[dict]] = {}
    for item in issues:
        m = GH_TITLE_ID.match(item.get("title") or "")
        iid = norm_issue(m.group(1)) if m else None
        if iid:
            found.setdefault(iid, []).append(item)
    return found


def phase_label(iid: str) -> str | None:
    """phase:P1 for P1-03, phase:7 for 7.2; none for an ID without a numbered prefix (I-14)."""
    m = PHASE_PREFIX.match(iid)
    return f"phase:{m.group(1).upper()}" if m else None


def issue_labels(iid: str, rec: dict) -> list[str]:
    labels = [phase_label(iid)]
    labels.append(f"risk:{rec['risk'][0]}" if (rec.get("risk") or (None,))[0] else None)
    labels.append(f"size:{rec['size'][0]}" if (rec.get("size") or (None,))[0] else None)
    return [label for label in labels if label]


def fetch_issues(repo: str) -> list[dict]:
    return json.loads(gh(["issue", "list", "-R", repo, "--state", "all", "--limit", "5000",
                          "--json", "number,title,state"]) or "[]")


def find_issue(repo: str, iid: str) -> dict | None:
    """The GitHub issue for one roadmap ID (the oldest, if there are several), or None."""
    out = gh(["issue", "list", "-R", repo, "--state", "all", "--limit", "100", "--search", f"{iid} in:title",
              "--json", "number,title,state"])
    matches = github_issue_ids(json.loads(out or "[]")).get(iid) or []
    return min(matches, key=lambda i: i["number"]) if matches else None


def issue_body(iid: str, rec: dict, roadmap_path: str) -> str:
    parts = []
    if rec.get("acceptance") and rec["acceptance"] not in ("—", "-"):
        parts.append(f"**Acceptance:** {rec['acceptance']}")
    parts.append(f"Tracked in `{roadmap_path}` as {iid}; the roadmap is the source of truth for scope, "
                 "rating and status. The PR that completes it says `Closes #<this issue>`.")
    return "\n\n".join(parts)


def checkout_roadmap(info) -> tuple[Path, str]:
    if not info:
        die("run inside the project's checkout: the roadmap is read from its working tree", 2)
    top = Path(info[2])
    path = next((top / p for p in ROADMAP_PATHS if (top / p).exists()), None)
    if path is None:
        die(f"no roadmap in {top} ({' or '.join(ROADMAP_PATHS)})", 2)
    return path, str(path.relative_to(top))


def issues_drift(con, project: str, roadmap: dict[str, dict], by_id: dict[str, list[dict]]) -> dict[str, list[list]]:
    merged = {}
    for r in con.execute("SELECT id, issue, pr FROM changes WHERE project = ? AND status = 'merged' "
                         "AND issue IS NOT NULL ORDER BY id", (project,)):
        merged.setdefault(r["issue"], r)
    missing = [[iid, rec.get("title") or "", rec.get("status") or "-"]
               for iid, rec in roadmap.items() if iid not in by_id and not row_done(rec)]
    orphans = [[iid, ", ".join(f"#{i['number']}" for i in items), items[0]["state"].lower()]
               for iid, items in by_id.items() if iid not in roadmap]
    stale = []
    for iid, items in by_id.items():
        for item in items:
            if item["state"] != "OPEN" or iid not in roadmap:
                continue
            if row_done(roadmap[iid]):
                stale.append([iid, f"#{item['number']}", f"row is {roadmap[iid]['status']}"])
            elif iid in merged:
                m = merged[iid]
                stale.append([iid, f"#{item['number']}", f"change #{m['id']} merged"
                              + (f" (PR #{m['pr']})" if m["pr"] else "")])
    dups = [[iid, ", ".join(f"#{i['number']}" for i in items)] for iid, items in by_id.items() if len(items) > 1]
    return {"missing": missing, "orphans": orphans, "stale": stale, "dups": dups}


def cmd_issues(args) -> None:
    """Roadmap rows against the repo's GitHub issues: a read-only drift report, or --create."""
    con = connect()
    project, info = here(con, args.project)
    if not info:
        die("run inside the project's checkout", 2)
    block = read_block(info[2])
    if block["framework"] == "none":
        print(f"{project['name']}: Framework none" + (" (no Framework line)" if not block.get("framework_raw") else
                                                      f" (unknown value {block['framework_raw']!r}; fix the line)"
                                                      if block.get("framework_invalid") else "")
              + ": no roadmap or GitHub-issue rules to check")
        return
    if block["framework"] == "epics":
        if args.create or args.ids:
            die("under epics, issues are created with --new (IDs come from the issue number)", 2)
        cmd_issues_epics(args, project, info, block)
        return
    if args.new or args.new_epic or args.move:
        die("--new, --new-epic and --move are for projects with **Framework:** epics", 2)
    path, rel = checkout_roadmap(info)
    repo = info[1]
    roadmap = parse_roadmap(path.read_text(encoding="utf-8"))
    by_id = github_issue_ids(fetch_issues(repo))
    if not args.create:
        if args.ids or args.yes:
            die("IDs and --yes go with --create", 2)
        drift = issues_drift(con, project["name"], roadmap, by_id)
        sections = (("missing", "Rows with no GitHub issue (create them with --create)", ["Issue", "Title", "Status"]),
                    ("stale", "GitHub issues still open after the work was done", ["Issue", "GitHub", "Why"]),
                    ("orphans", "GitHub issues with no roadmap row", ["Issue", "GitHub", "State"]),
                    ("dups", "Roadmap IDs with more than one GitHub issue", ["Issue", "GitHub"]))
        for key, heading, headers in sections:
            if drift[key]:
                print(f"{heading}:\n\n{md_table(headers, drift[key])}\n")
        print(f"{rel}: {plural(len(roadmap), 'row')}, {plural(sum(map(len, by_id.values())), 'GitHub issue')} "
              f"with an ID in {repo}; drift: " + ", ".join(f"{len(drift[k])} {k}" for k, *_ in sections))
        return
    wanted = [norm_issue(i) or i for i in args.ids] if args.ids else None
    todo = []
    for iid in wanted or roadmap:
        rec = roadmap.get(iid)
        if rec is None:
            print(f"skipped: {iid} is not in {rel}")
        elif iid in by_id:
            if wanted:
                print(f"skipped: {iid} already has #{by_id[iid][0]['number']}")
        elif row_done(rec):
            if wanted:
                print(f"skipped: {iid} is {rec['status']}")
        elif not rec.get("title"):
            print(f"skipped: {iid} has no title in {rel}")
        else:
            todo.append((iid, rec))
    if not todo:
        print(f"nothing to create in {repo}")
        return
    visibility = gh(["repo", "view", repo, "--json", "visibility", "-q", ".visibility"]).strip() or "unknown"
    rows = [[f"{iid}: {rec['title']}", ", ".join(issue_labels(iid, rec))] for iid, rec in todo]
    if not args.yes:
        print(f"{repo} ({visibility}): would create {plural(len(todo), 'issue')} from {rel}:\n")
        print(md_table(["Title", "Labels"], rows))
        print("\nrun again with --yes to create them")
        return
    have = {item["name"].lower() for item in json.loads(gh(["label", "list", "-R", repo, "--limit", "1000",
                                                            "--json", "name"]) or "[]")}  # GitHub ignores case
    print(f"{repo} ({visibility}):")
    made = 0
    for iid, rec in todo:
        labels = issue_labels(iid, rec)
        for label in labels:
            if label.lower() not in have:
                gh(["label", "create", label, "-R", repo, "--color", LABEL_COLORS[label.split(":")[0]]], retries=0)
                have.add(label.lower())
        argv = ["issue", "create", "-R", repo, "--title", f"{iid}: {rec['title']}",
                "--body", issue_body(iid, rec, rel)]
        for label in labels:
            argv += ["--label", label]
        url = gh(argv, retries=0).strip()  # a retry after a lost response would make a duplicate
        made += 1
        print(f"  {iid}: {url}")
    print(f"created {plural(made, 'issue')}")


# ---------------------------------------------------------------- project framework (claude/frameworks/)

# The "Agent workflow" block names the project's framework: epics, phases or none. A block without the line
# is none: no roadmap or GitHub-issue rules. The epics lines (ID prefix, Hi areas, Release notes, Extra labels,
# Report labels) are in claude/frameworks/epics.md.
FRAMEWORKS = ("epics", "phases", "none")
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DEFAULT_RELEASE_NOTES = ("CHANGELOG.md", "English")


def block_line(text: str, name: str) -> str | None:
    """The value of "- **<name>:** value" in an Agent workflow block (or a header list), or None."""
    m = re.search(rf"^\s*[-*]\s*\*\*{re.escape(name)}\s*:?\s*\*\*\s*:?[ \t]*(.*)$", text or "", re.I | re.M)
    return m.group(1).strip() if m else None


def split_list(value: str | None) -> list[str]:
    return [p.strip().strip("`").strip() for p in (value or "").split(",") if p.strip().strip("`").strip()]


def parse_block(text: str) -> dict:
    framework = (block_line(text, "Framework") or "").replace("`", "").strip().split(" ")[0].strip(".,;").lower()
    prefix = re.match(r"`?([A-Z]{2,4})\b", block_line(text, "ID prefix") or "")
    notes = split_list(block_line(text, "Release notes"))
    raw = block_line(text, "Framework")
    return {"framework": framework if framework in FRAMEWORKS else "none",
            "framework_invalid": bool(raw) and framework not in FRAMEWORKS,
            "framework_raw": block_line(text, "Framework"),
            "prefix": prefix.group(1) if prefix and prefix.group(1) not in NOT_ISSUES else None,
            "hi_areas": [a for a in split_list(block_line(text, "Hi areas")) if SLUG.match(a)],
            "release_notes": (notes[0], notes[1]) if len(notes) >= 2 else (notes[0], "English") if notes
            else DEFAULT_RELEASE_NOTES,
            "extra_labels": split_list(block_line(text, "Extra labels")),
            "report_labels": split_list(block_line(text, "Report labels"))}


def read_block(top) -> dict:
    text = ""
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = Path(top) / name
        if path.is_file():
            text += path.read_text(encoding="utf-8", errors="replace") + "\n"
    return parse_block(text)


def project_block(con, project: str, offline: bool = False) -> dict | None:
    """The block of the project's checkout in the working directory, else of AGENTS.md on its default
    branch; None when neither can be read."""
    info = checkout_info(Path.cwd())
    if info and info[0] == project:
        return read_block(info[2])
    if offline:
        return None
    repo = con.execute("SELECT repo FROM projects WHERE name = ?", (project,)).fetchone()["repo"]
    try:
        return parse_block(fetch_file(repo, "AGENTS.md") or "")
    except GhError:
        return None


# ---------------------------------------------------------------- epics: GitHub state

# Labels of the epics scheme (claude/frameworks/epics.md, "Labels"): name -> (colour, description).
TYPES = ("fix", "user-requested", "planned", "optimization", "infrastructure", "security", "visibility",
         "maintenance", "research")
SCHEME_LABELS = {
    "risk:Lo": ("c2e0c6", "Risk Lo: a mistake is visible and cheap"),
    "risk:Med": ("fbca04", "Risk Med: caught by the standard tests"),
    "risk:Hi": ("d93f0b", "Risk Hi: a mistake is silent or costly"),
    "size:Sm": ("c5def5", "Size Sm: about one session"),
    "size:Md": ("77b5f0", "Size Md: one to two sessions"),
    "size:Lg": ("1d76db", "Size Lg: more than two sessions"),
    "type:fix": ("d73a4a", "Something does not work as intended"),
    "type:user-requested": ("a2eeef", "Came from using the product: playtests, readers, players, users"),
    "type:planned": ("0052cc", "Came from design or planning"),
    "type:optimization": ("0e8a16", "Same behaviour, faster, cheaper or smaller"),
    "type:infrastructure": ("5319e7", "CI, deploy, hosting, data stores, agent and dev tooling"),
    "type:security": ("b60205", "Vulnerability, secrets, auth or privacy hardening"),
    "type:visibility": ("f9d0c4", "Marketing, SEO, public presence"),
    "type:maintenance": ("cfd3d7", "Docs, chores, dependency bumps, refactors"),
    "type:research": ("d4c5f9", "Spike or research; the outcome is a decision or report"),
    "epic": ("3e4b9e", "This issue is an epic"),
    "needs:filipe": ("fef2c0", "Waiting on Filipe's decision"),
    "blocked": ("000000", "Blocked by something outside the project"),
}
EPIC_LABEL_COLOR, HI_LABEL_COLOR = "c5b4e3", "9e1c23"
RATING_PREFIXES = ("risk:", "size:", "type:", "epic:", "hi:")
EPIC_DOC = "docs/epics/{slug}.md"
MARKER = "<!-- epics-migrate:{kind} -->"
PART_OF = r"\bpart\s+of\s*:?\s+#{n}\b"
HEADING_SCOPE = re.compile(r"^#{1,4}\s*Scope\b", re.I | re.M)
HEADING_ACCEPTANCE = re.compile(r"^#{1,4}\s*Acceptance\b", re.I | re.M)
# Milestones are named "vX.Y.Z <value delivered>" (claude/frameworks/epics.md, "Milestones and order").
MILESTONE_NAME = re.compile(r"^v\d+\.\d+\.\d+\s+\S")
# Shared Hi areas (claude/frameworks/epics.md, "Risk areas"): every project has agent-ci; an old name maps to one.
HI_AREA_ALIASES = {"player-data": "personal-data", "deploy-release": "deploy", "publishing": "deploy",
                   "production": "deploy", "legal-compliance": "legal", "legal-text": "legal", "keys-and-spend": "secrets"}
HI_AREA_MAYBE = {"data-exposure": "personal-data"}  # shared only when it is about personal data
ACCEPTANCE_TODO = "To be written when the issue is planned"
ISSUE_BODIES = "docs/history/issue-bodies/{n}.md"
ROW_LABELS = ("needs:filipe", "blocked")  # what the Issues table's Labels column sets
ORDER_LIST = re.compile(r"^#{1,6}\s+.*\b(?:suggested|recommended|execution|work)\s+order\b", re.I | re.M)


def scheme_labels(slugs, areas) -> dict[str, tuple[str, str]]:
    labels = dict(SCHEME_LABELS)
    for slug in slugs:
        labels[f"epic:{slug}"] = (EPIC_LABEL_COLOR, f"Belongs to the {slug} epic")
    for area in areas:
        labels[f"hi:{area}"] = (HI_LABEL_COLOR, f"Hi-risk area: {area}")
    return labels


ISSUE_FIELDS = """
  id databaseId number title body state stateReason
  labels(first: 50) { nodes { name } }
  milestone { number title state }
  parent { number state }
  subIssues(first: 100) { nodes { number state } }
  blockedBy(first: 50) { nodes { number } }
  linkedPrs: closedByPullRequestsReferences(first: 1, includeClosedPrs: true) { totalCount }
  closedEvents: timelineItems(itemTypes: [CLOSED_EVENT], last: 1) { nodes { ... on ClosedEvent { closer { __typename } } } }
  comments(last: 50) { nodes { body } }
"""
REPO_ISSUES_QUERY = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    issues(first: 50, after: $after, orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
    milestones(first: 100, states: [OPEN, CLOSED]) { nodes { number title state dueOn description } }
    labels(first: 100) { nodes { name color description } }
  }
}
""" % ISSUE_FIELDS
ONE_ISSUE_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      %s
      parent { number title state subIssues(first: 100) { nodes { number state } } }
      milestone { number title state open: issues(states: OPEN, first: 100) { totalCount nodes { number } }
                  closed: issues(states: CLOSED) { totalCount } }
    }
  }
}
""" % ISSUE_FIELDS.replace("milestone { number title state }", "").replace("parent { number state }", "")


def issue_record(n: dict) -> dict:
    """One GitHub issue as the epics code reads it."""
    m, p = n.get("milestone") or None, n.get("parent") or None
    closers = [e.get("closer") for e in (n.get("closedEvents") or {}).get("nodes") or [] if e]
    return {
        "id": n.get("id"), "db": n.get("databaseId"), "number": n["number"], "title": n.get("title") or "",
        "body": n.get("body") or "", "state": n.get("state"), "reason": n.get("stateReason"),
        "labels": [x["name"] for x in (n.get("labels") or {}).get("nodes") or []],
        "milestone": m["title"] if m else None, "milestone_number": m["number"] if m else None,
        "milestone_state": m.get("state") if m else None,
        "milestone_open": [x["number"] for x in (m.get("open") or {}).get("nodes") or []] if m else [],
        "milestone_closed": (m.get("closed") or {}).get("totalCount", 0) if m else 0,
        "parent": p["number"] if p else None, "parent_state": p.get("state") if p else None,
        "parent_subs": [(x["number"], x["state"]) for x in (p.get("subIssues") or {}).get("nodes") or []] if p else [],
        "subs": [(x["number"], x["state"]) for x in (n.get("subIssues") or {}).get("nodes") or []],
        "blocked_by": [x["number"] for x in (n.get("blockedBy") or {}).get("nodes") or []],
        "linked_pr": ((n.get("linkedPrs") or {}).get("totalCount") or 0) > 0,
        "closer": closers[-1]["__typename"] if closers and closers[-1] else None,
        "comments": [c.get("body") or "" for c in (n.get("comments") or {}).get("nodes") or []],
    }


def fetch_repo_state(repo: str) -> dict:
    owner, name = repo.split("/", 1)
    issues, after, data = [], None, {}
    while True:
        data = graphql(REPO_ISSUES_QUERY, owner=owner, name=name, after=after).get("repository") or {}
        page = data.get("issues") or {}
        issues += [issue_record(n) for n in page.get("nodes") or [] if n]
        if not (page.get("pageInfo") or {}).get("hasNextPage"):
            break
        after = page["pageInfo"]["endCursor"]
    return {"issues": issues,
            "milestones": [{"number": m["number"], "title": m["title"], "state": m["state"],
                            "due": (m.get("dueOn") or "")[:10] or None, "description": m.get("description") or ""}
                           for m in (data.get("milestones") or {}).get("nodes") or []],
            "labels": [{"name": x["name"], "color": (x.get("color") or "").lower(),
                        "description": x.get("description") or ""}
                       for x in (data.get("labels") or {}).get("nodes") or []]}


def fetch_one_issue(repo: str, number: int) -> dict | None:
    owner, name = repo.split("/", 1)
    node_ = (graphql(ONE_ISSUE_QUERY, owner=owner, name=name, number=number).get("repository") or {}).get("issue")
    return issue_record(node_) if node_ else None


def gh_write(repo: str, method: str, path: str, fields=(), raw=()) -> dict | None:
    """One REST write to the repo: -f fields go as strings, -F raw ones as numbers, true, false or null.
    No retry: a lost answer would make a duplicate."""
    args = ["api", "-X", method, f"repos/{repo}/{path}"]
    for key, value in fields:
        args += ["-f", f"{key}={value}"]
    for key, value in raw:
        args += ["-F", f"{key}={value}"]
    out = gh(args, retries=0)
    try:
        return json.loads(out) if out and out.strip() else None
    except json.JSONDecodeError:
        return None


def qlabel(name: str) -> str:
    from urllib.parse import quote
    return quote(name, safe="")


def title_id(title: str) -> str | None:
    m = GH_TITLE_ID.match(title or "")
    return norm_issue(m.group(1)) if m else None


def issue_for_id(repo: str, iid: str, block: dict) -> dict | None:
    """The GitHub issue of an ID: <prefix>-<n> is issue n (its title must carry the ID); a legacy ID is
    found by its title, or after the migration by the issue's `Formerly <ID>:` comment."""
    m = re.fullmatch(r"([A-Z]{2,4})-(\d+)", iid or "")
    if m and block.get("prefix") and m.group(1) == block["prefix"]:
        found = fetch_one_issue(repo, int(m.group(2)))
        return found if found and title_id(found["title"]) == iid else None
    legacy = find_issue(repo, iid)
    if legacy:
        return fetch_one_issue(repo, legacy["number"])
    out = gh(["issue", "list", "-R", repo, "--state", "all", "--limit", "20", "--search",
              f'"Formerly {iid}" in:comments', "--json", "number,title,state"])
    for item in sorted(json.loads(out or "[]"), key=lambda i: i["number"]):
        found = fetch_one_issue(repo, item["number"])
        if found and former_id(found) == iid:
            return found
    # GitHub's search index can lag behind a fresh migration: read every issue instead
    return next((i for i in sorted(fetch_repo_state(repo)["issues"], key=lambda i: i["number"])
                 if former_id(i) == iid), None)


def epic_lines(issue: dict) -> tuple[list[str], int | None, bool]:
    """What `start` prints for an issue under epics, the epic's number, and whether this issue is the epic's
    last open sub-issue (its PR then closes the epic too)."""
    n, epic = issue["number"], issue["parent"]
    last = bool(epic) and all(s == "CLOSED" for num, s in issue["parent_subs"] if num != n)
    slug = next((x.split(":", 1)[1] for x in issue["labels"] if x.startswith("epic:")), None)
    lines = [f"GitHub issue: #{n} ({issue['state'].lower()}) · epic "
             + (f"#{epic} {slug or '(no epic: label)'}" if epic else "none (no parent epic: drift D4)")
             + f" · milestone {issue['milestone'] or 'none (later work)'}"]
    if issue["milestone"]:
        others = [x for x in issue["milestone_open"] if x != n]
        if not others and issue["state"] == "OPEN":
            lines.append(f"Milestone end: #{n} is the last open issue of \"{issue['milestone']}\": record the seen "
                         "rating, run `change-ledger roadmap --write` and `change-ledger milestone`, and walk the "
                         "milestone-close checklist")
        elif not issue["milestone_closed"]:
            lines.append(f"Milestone start: nothing in \"{issue['milestone']}\" is closed yet: check each of its "
                         "issues has a current rating, its roadmap row and its dependencies")
    if ACCEPTANCE_TODO in issue.get("body", ""):
        lines.append(f"Acceptance: \"{ACCEPTANCE_TODO}\": the plan writes it; on approval, put it in the issue body "
                     f"(`gh issue edit {n} --body-file …` in the same command as the first implementation step)")
    links = [f"Closes #{n}"] + ([f"Closes #{epic}" if last else f"Part of #{epic}"] if epic else [])
    lines.append("PR body: " + " / ".join(f"\"{x}\"" for x in links)
                 + (" (last open sub-issue: the PR closes the epic too)" if last else ""))
    if epic and issue["parent_state"] == "CLOSED":
        lines.append(f"Epic #{epic} is closed: reopen it (`gh issue reopen {epic}`), since it has open work again")
    return lines, epic, last


# ---------------------------------------------------------------- epics: drift (claude/frameworks/epics.md)

def roadmap_epics(text: str) -> dict[str, int | None]:
    """The roadmap's Epics table: slug -> epic issue number (from "#N", an ID with its number, or an issue URL)."""
    out: dict[str, int | None] = {}
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        cells = table_cells(line)
        if not cells or strip_md(cells[0]) != "Epic" or "Issue" not in [strip_md(c) for c in cells]:
            continue
        col = [strip_md(c) for c in cells].index("Issue")
        for row_line in lines[i + 2:]:
            row = table_cells(row_line)
            if row is None:
                break
            slug = strip_md(row[0])
            cell = row[col] if col < len(row) else ""
            m = re.search(r"/issues/(\d+)", cell) or re.search(r"#(\d+)", cell) or re.search(r"-(\d+)\b", strip_md(cell))
            if slug:
                out[slug] = int(m.group(1)) if m else None
        break
    return out


def epics_drift(block: dict, state: dict, roadmap_text: str, top: Path | None) -> dict[str, list[list]]:
    """Each epics drift check (D1-D16) -> rows [issue, detail]. Pure: GitHub state and files are passed in.
    Issues carrying a Report label (opened by automation) are exempt from the per-issue checks."""
    issues = state["issues"]
    by_number = {i["number"]: i for i in issues}
    roadmap = parse_roadmap(roadmap_text or "")
    table_epics = roadmap_epics(roadmap_text or "")
    areas = set(block.get("hi_areas") or [])
    report = {x.lower() for x in block.get("report_labels") or []}

    def reported(i: dict) -> bool:
        return any(x.lower() in report for x in i["labels"])

    def settled(i: dict) -> bool:
        return i["state"] == "CLOSED" and i["reason"] in ("NOT_PLANNED", "DUPLICATE")

    epics = {i["number"]: i for i in issues if "epic" in i["labels"] or i["number"] in table_epics.values()}
    epic_by_slug = {}
    for e in epics.values():
        for x in e["labels"]:
            if x.startswith("epic:"):
                epic_by_slug.setdefault(x.split(":", 1)[1], e["number"])
    d: dict[str, list[list]] = {k: [] for k in ("D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10",
                                                 "D11", "D12", "D13", "D14", "D15", "D16")}
    open_ms = [m["title"] for m in state["milestones"] if m["state"] == "OPEN"]
    if len(open_ms) > 3:
        d["D1"].append(["-", f"{len(open_ms)} open milestones: {', '.join(open_ms)}"])
    if "agent-ci" not in areas:
        d["D7"].append(["block", "Hi areas lack agent-ci (every project has it)"])
    for area in sorted(areas & set(HI_AREA_ALIASES)):
        d["D7"].append(["block", f"Hi area {area} has the shared name {HI_AREA_ALIASES[area]}"])
    for m in state["milestones"]:
        holds = any(i["milestone"] == m["title"] and i["number"] not in epics and not settled(i) and not reported(i)
                    for i in issues)
        if (m["state"] == "OPEN" or holds) and not MILESTONE_NAME.match(m["title"]):
            d["D16"].append([m["title"], "not named vX.Y.Z <value delivered>"])
    row_of = {}
    for i in issues:
        if reported(i):
            continue
        iid = title_id(i["title"])
        if iid:
            row_of.setdefault(iid, []).append(i)
    for i in issues:
        ref = f"#{i['number']}"
        if settled(i) or (reported(i) and i["number"] not in epics):
            continue
        want_id = f"{block['prefix']}-{i['number']}" if block.get("prefix") else None
        have_id = title_id(i["title"])
        if want_id and have_id and have_id != want_id:
            d["D9"].append([ref, f"title starts with {have_id}, not {want_id}"])
        if i["number"] in epics:
            e = i
            slugs = [x.split(":", 1)[1] for x in e["labels"] if x.startswith("epic:")]
            if "epic" not in e["labels"]:
                d["D12"].append([ref, "epic without the `epic` label"])
            for slug in slugs[:1]:
                doc = EPIC_DOC.format(slug=slug)
                if top is not None and not (Path(top) / doc).is_file():
                    d["D12"].append([ref, f"no {doc}"])
                if doc not in e["body"]:
                    d["D12"].append([ref, f"body does not link {doc}"])
                if slug not in table_epics:
                    d["D10"].append([ref, f"epic {slug} is not in the roadmap's Epics table"])
            if not slugs:
                d["D12"].append([ref, "epic without an `epic:<slug>` label"])
            continue
        labels = i["labels"]
        iid = title_id(i["title"])
        rec = roadmap.get(iid) if iid else None
        later = i["state"] == "OPEN" and rec is not None and strip_md(rec.get("milestone") or "-") in ("-", "—", "")
        if not i["milestone"] and not later:
            d["D2"].append([ref, "no milestone" + ("" if i["state"] == "OPEN" else " (closed)")])
        if i["milestone"] and i["state"] == "OPEN" and i["milestone_state"] == "CLOSED":
            d["D2"].append([ref, f"open in closed milestone {i['milestone']}"])
        epic_labels = [x for x in labels if x.startswith("epic:")]
        if len(epic_labels) != 1:
            d["D3"].append([ref, f"{len(epic_labels)} epic: labels"])
        if not i["parent"]:
            d["D4"].append([ref, "no parent epic"])
        elif len(epic_labels) == 1:
            want = epic_by_slug.get(epic_labels[0].split(":", 1)[1])
            if want != i["parent"]:
                d["D4"].append([ref, f"parent #{i['parent']} but label {epic_labels[0]}"
                                + (f" (epic #{want})" if want else " (no such epic)")])
        types = [x for x in labels if x.startswith("type:")]
        if len(types) != 1:
            d["D5"].append([ref, f"{len(types)} type: labels"])
        risks, sizes = [x for x in labels if x.startswith("risk:")], [x for x in labels if x.startswith("size:")]
        if len(risks) != 1 or len(sizes) != 1:
            d["D6"].append([ref, f"{len(risks)} risk: and {len(sizes)} size: labels"])
        his = [x.split(":", 1)[1] for x in labels if x.startswith("hi:")]
        if "risk:Hi" in labels and not his:
            d["D7"].append([ref, "risk:Hi without a hi: area"])
        for area in his:
            if area not in areas:
                d["D7"].append([ref, f"hi:{area} is not in the block's Hi areas"])
        if (i["state"] == "CLOSED" and i["reason"] != "NOT_PLANNED" and not i["linked_pr"]
                and i["closer"] not in ("PullRequest", "Commit")
                and not any(re.search(r"\bCompleted in [0-9a-f]{7,40}\b", c) for c in i["comments"])):
            d["D8"].append([ref, "closed as completed with no linked PR or closing commit"])
        if not iid:
            d["D9"].append([ref, "title does not start with an ID"])
        elif rec is None:
            d["D10"].append([ref, f"{iid} has no roadmap row"])
        if i["state"] == "OPEN" and not (HEADING_SCOPE.search(i["body"]) and HEADING_ACCEPTANCE.search(i["body"])):
            d["D15"].append([ref, "body lacks ## Scope or ## Acceptance"])
    for iid, rec in roadmap.items():
        if iid not in row_of:
            m = re.fullmatch(r"([A-Z]{2,4})-(\d+)", iid)
            other = by_number.get(int(m.group(2))) if m and m.group(1) == block.get("prefix") else None
            d["D9"].append([iid, f"#{other['number']}'s title does not start with {iid}" if other
                            else "roadmap row with no GitHub issue"])
    for iid, items in row_of.items():
        live = [x for x in items if not (x["state"] == "CLOSED" and x["reason"] in ("NOT_PLANNED", "DUPLICATE"))]
        if len(live) > 1:
            d["D14"].append([iid, ", ".join(f"#{x['number']}" for x in live)])
    allowed = ({k.lower() for k in scheme_labels(epic_by_slug, areas)} | {x.lower() for x in block.get("extra_labels") or []}
               | report)
    for label in state["labels"]:
        if label["name"].lower() not in allowed:
            d["D11"].append([label["name"], "label outside the scheme and Extra labels"])
    if ORDER_LIST.search(roadmap_text or ""):
        d["D13"].append(["ROADMAP", "has an order list section"])
    return d


DRIFT_TITLES = {
    "D1": "more than 3 open milestones", "D2": "milestone", "D3": "epic label", "D4": "epic parent",
    "D5": "type label", "D6": "risk and size labels", "D7": "Hi area", "D8": "closed without a PR",
    "D9": "roadmap row or title ID", "D10": "missing roadmap row", "D11": "labels outside the scheme",
    "D12": "epic issue", "D13": "order list", "D14": "duplicate ID", "D15": "issue body", "D16": "milestone name",
}


def print_drift(drift: dict[str, list[list]], rel: str, repo: str, count: int) -> None:
    for key, rows in drift.items():
        if rows:
            print(f"{key} {DRIFT_TITLES[key]}:\n\n{md_table(['Issue', 'Detail'], rows)}\n")
    total = sum(map(len, drift.values()))
    print(f"{rel} against {repo} ({plural(count, 'issue')}): "
          + ("zero drift" if not total else f"drift {total}: " + ", ".join(
              f"{k} {len(v)}" for k, v in drift.items() if v)))


# ---------------------------------------------------------------- epics: issues --new, --new-epic, --move

def epic_body(repo: str, slug: str, definition: str) -> str:
    doc = EPIC_DOC.format(slug=slug)
    return (f"**Definition:** {definition}\n\n**Doc:** [{doc}](https://github.com/{repo}/blob/HEAD/{doc}): "
            "decisions, reports, feedback, limitations and risks.\n\nThis epic's work is its sub-issues. It closes "
            "with the PR that closes its last open sub-issue.")


def ensure_labels(repo: str, state: dict, names, report=print) -> None:
    have = {x["name"].lower() for x in state["labels"]}
    for name in names:
        if name.lower() in have:
            continue
        color, desc = (SCHEME_LABELS.get(name) or ((EPIC_LABEL_COLOR, f"Belongs to the {name[5:]} epic")
                                                   if name.startswith("epic:") else
                                                   (HI_LABEL_COLOR, f"Hi-risk area: {name[3:]}")))
        gh_write(repo, "POST", "labels", [("name", name), ("color", color), ("description", desc)])
        state["labels"].append({"name": name, "color": color, "description": desc})
        have.add(name.lower())
        report(f"  created label {name}")


def add_blocked_by(repo: str, issue: dict, blockers: list[int], by_number: dict, report=print) -> None:
    """GitHub dependencies; on a 404 or 422 from that endpoint, the `Depends on: #N` body line instead."""
    for b in blockers:
        if b in issue["blocked_by"]:
            continue
        try:
            gh_write(repo, "POST", f"issues/{issue['number']}/dependencies/blocked_by", raw=[("issue_id", by_number[b]["db"])])
            issue["blocked_by"].append(b)
            report(f"  #{issue['number']} blocked by #{b}")
        except GhError as err:
            if not re.search(r"\b(404|422)\b|Not Found|Unprocessable", str(err)):
                raise
            line = f"Depends on: #{b}"
            if line not in issue["body"]:
                issue["body"] = (issue["body"].rstrip() + f"\n\n{line}").strip()
                gh_write(repo, "PATCH", f"issues/{issue['number']}", [("body", issue["body"])])
            report(f"  #{issue['number']}: dependencies endpoint failed ({err}); wrote \"{line}\" in the body")


def set_parent(repo: str, epic: int, issue: dict) -> None:
    gh_write(repo, "POST", f"issues/{epic}/sub_issues", raw=[("sub_issue_id", issue["db"]), ("replace_parent", "true")])
    issue["parent"] = epic


def cmd_issues_epics(args, project, info, block: dict) -> None:
    repo, top = info[1], Path(info[2])
    path = next((top / p for p in ROADMAP_PATHS if (top / p).exists()), None)
    rel = str(path.relative_to(top)) if path else "ROADMAP.md (missing)"
    if not (args.new or args.new_epic or args.move):
        if args.yes:
            die("--yes goes with --new, --new-epic or --move", 2)
        state = fetch_repo_state(repo)
        print_drift(epics_drift(block, state, path.read_text(encoding="utf-8") if path else "", top), rel, repo,
                    len(state["issues"]))
        return
    if not block.get("prefix"):
        die("the Agent workflow block has no \"ID prefix\" line", 2)
    state = fetch_repo_state(repo)
    by_number = {i["number"]: i for i in state["issues"]}
    epics = {x.split(":", 1)[1]: i for i in state["issues"] if "epic" in i["labels"]
             for x in i["labels"] if x.startswith("epic:")}
    if args.new_epic:
        slug = args.new_epic
        if not SLUG.match(slug) or not args.title or not args.definition:
            die("--new-epic <slug> needs a kebab-case slug, --title and --definition", 2)
        if slug in epics:
            die(f"epic {slug} already exists: #{epics[slug]['number']}", 2)
        print(f"{repo}: new epic \"{block['prefix']}-<n>: {args.title}\" with labels epic, epic:{slug}; "
              f"its doc is {EPIC_DOC.format(slug=slug)} (write it in this PR)")
        if not args.yes:
            print("run again with --yes to create it")
            return
        ensure_labels(repo, state, ["epic", f"epic:{slug}"])
        made = gh_write(repo, "POST", "issues", [("title", args.title), ("body", epic_body(repo, slug, args.definition)),
                                                 ("labels[]", "epic"), ("labels[]", f"epic:{slug}")])
        n = made["number"]
        gh_write(repo, "PATCH", f"issues/{n}", [("title", f"{block['prefix']}-{n}: {args.title}")])
        print(f"created {block['prefix']}-{n}: {made.get('html_url', '')}\nroadmap Epics row: "
              f"| {slug} | [{block['prefix']}-{n}](https://github.com/{repo}/issues/{n}) | "
              f"[{EPIC_DOC.format(slug=slug)}]({EPIC_DOC.format(slug=slug)}) |")
        return
    if args.move:
        issue = by_number.get(args.move)
        if not issue or not args.epic or not args.why:
            die("--move <N> needs an existing issue, --epic <slug> and --why", 2)
        if args.epic not in epics:
            die(f"no epic {args.epic} (an issue labelled epic and epic:{args.epic})", 2)
        epic = epics[args.epic]
        old = [x for x in issue["labels"] if x.startswith("epic:")]
        print(f"#{issue['number']}: {', '.join(old) or 'no epic'} -> epic:{args.epic} (parent #{epic['number']}); "
              f"comment: {args.why}" + ("; reopens the epic" if epic["state"] == "CLOSED" else ""))
        if not args.yes:
            print("run again with --yes to move it")
            return
        for x in old:
            if x != f"epic:{args.epic}":
                gh_write(repo, "DELETE", f"issues/{issue['number']}/labels/{qlabel(x)}")
        ensure_labels(repo, state, [f"epic:{args.epic}"])
        gh_write(repo, "POST", f"issues/{issue['number']}/labels", [("labels[]", f"epic:{args.epic}")])
        if epic["state"] == "CLOSED":
            gh_write(repo, "PATCH", f"issues/{epic['number']}", [("state", "open")])
        set_parent(repo, epic["number"], issue)
        gh_write(repo, "POST", f"issues/{issue['number']}/comments",
                 [("body", f"Moved to epic {args.epic} (#{epic['number']}): {args.why}")])
        print(f"moved #{issue['number']} to {args.epic}")
        return
    # --new
    title = args.new
    typ = (args.type or "").removeprefix("type:")
    risk, size = validated(args.risk, RISKS, "--risk"), validated(args.size, SIZES, "--size")
    areas = split_list(args.hi)
    problems = []
    if args.epic not in epics:
        problems.append(f"no epic {args.epic!r}")
    if typ not in TYPES:
        problems.append(f"--type takes {', '.join(TYPES)}")
    if not risk or not size:
        problems.append("--risk and --size are required")
    if (risk == "Hi") != bool(areas) or any(a not in block["hi_areas"] for a in areas):
        problems.append(f"--hi names one or more of {', '.join(block['hi_areas']) or '(no Hi areas)'} exactly when risk is Hi")
    if (args.milestone or "").strip().lower() == "none":  # --help: none means later work, as no --milestone
        args.milestone = None
    milestone = next((m for m in state["milestones"] if m["title"] == args.milestone), None) if args.milestone else None
    if args.milestone and not (milestone and milestone["state"] == "OPEN"):
        problems.append(f"no open milestone {args.milestone!r}")
    blockers = [int(x.strip().lstrip("#")) for x in (args.blocked_by or "").split(",") if x.strip()]
    if any(b not in by_number for b in blockers):
        problems.append("--blocked-by names an issue that does not exist")
    body = Path(args.body_file).read_text(encoding="utf-8") if args.body_file and Path(args.body_file).is_file() else ""
    if not (HEADING_SCOPE.search(body) and HEADING_ACCEPTANCE.search(body)):
        problems.append("--body-file must exist and have ## Scope and ## Acceptance")
    if problems:
        die("; ".join(problems), 2)
    epic = epics[args.epic]
    labels = [f"epic:{args.epic}", f"type:{typ}", f"risk:{risk}", f"size:{size}"] + [f"hi:{a}" for a in areas]
    print(f"{repo}: new issue \"{block['prefix']}-<n>: {title}\" · {', '.join(labels)} · parent #{epic['number']} · "
          f"milestone {args.milestone or 'none (later)'}" + (f" · blocked by {', '.join(f'#{b}' for b in blockers)}" if blockers else ""))
    if not args.yes:
        print("run again with --yes to create it")
        return
    ensure_labels(repo, state, labels)
    fields = [("title", title), ("body", body)] + [("labels[]", x) for x in labels]
    made = gh_write(repo, "POST", "issues", fields, [("milestone", milestone["number"])] if milestone else [])
    n = made["number"]
    iid = f"{block['prefix']}-{n}"
    gh_write(repo, "PATCH", f"issues/{n}", [("title", f"{iid}: {title}")])
    new = {"number": n, "db": made.get("id"), "body": body, "blocked_by": [], "parent": None}
    if epic["state"] == "CLOSED":
        gh_write(repo, "PATCH", f"issues/{epic['number']}", [("state", "open")])
        print(f"  reopened epic #{epic['number']}")
    set_parent(repo, epic["number"], new)
    add_blocked_by(repo, new, blockers, by_number)
    print(f"created {iid}: {made.get('html_url', '')}\nroadmap row: | [{iid}](https://github.com/{repo}/issues/{n}) | "
          f"{title} | {args.epic} | {typ} | {args.milestone or '-'} | {risk}/- | {size}/- | Planned |")


# ---------------------------------------------------------------- epics: milestone

def release_targets(block: dict) -> list[tuple[str, str]]:
    """Where a milestone's release notes go: CHANGELOG.md in English always, plus the `Release notes` line's
    file in its users' language when it names another one (claude/frameworks/epics.md, item 11)."""
    path, lang = block.get("release_notes") or DEFAULT_RELEASE_NOTES
    out = [DEFAULT_RELEASE_NOTES]
    if path != DEFAULT_RELEASE_NOTES[0]:
        out.append((path, lang))
    return out


def cmd_milestone(args) -> None:
    con = connect()
    project, info = here(con, args.project)
    block = read_block(info[2]) if info else project_block(con, project["name"]) or {}
    if (block or {}).get("framework") != "epics":
        die("`milestone` is for projects with **Framework:** epics", 2)
    state = fetch_repo_state(project["repo"])
    title = args.title
    if not title:
        row = None
        with contextlib.suppress(SystemExit):
            row = resolve_change(con, args)
        issue = issue_for_id(project["repo"], row["issue"], block) if row and row["issue"] else None
        title = issue["milestone"] if issue else None
    if not title:
        opened = [m["title"] for m in state["milestones"] if m["state"] == "OPEN"]
        die("name the milestone: " + (", ".join(opened) or "no open milestones"), 2)
    ms = next((m for m in state["milestones"] if m["title"] == title), None)
    if not ms:
        die(f"no milestone {title!r}", 2)
    items = [i for i in state["issues"] if i["milestone"] == title and "epic" not in i["labels"]]
    still = [i for i in items if i["state"] == "OPEN"]
    done = [i for i in items if i["state"] == "CLOSED" and i["reason"] != "NOT_PLANNED"]
    print(f"{title} ({ms['state'].lower()}): {plural(len(done), 'closed issue')}, {len(still)} open"
          + (f": {', '.join('#' + str(i['number']) for i in still)}" if still else ""))
    targets = release_targets(block)
    print(f"\nRelease notes draft for {' and '.join(f'{p} ({lang})' for p, lang in targets)}; rewrite it by the "
          "value delivered, not issue by issue" + ("" if len(targets) == 1 else f", in {targets[1][1]} for "
                                                   f"{targets[1][0]}") + ":\n")
    print(f"## {title}\n")
    by_type: dict[str, list[dict]] = {}
    for i in done:
        typ = next((x[5:] for x in i["labels"] if x.startswith("type:")), "other")
        by_type.setdefault(typ, []).append(i)
    for typ in (*TYPES, "other"):
        if typ in by_type:
            print(f"### {typ}\n")
            for i in by_type[typ]:
                text = re.sub(rf"^\s*{ISSUE_RE}\s*:\s*", "", i["title"])
                print(f"- {text} (#{i['number']})")
            print()
    template = Path(__file__).resolve().parents[2] / "claude" / "templates" / "epics" / "milestone-close.md"
    if template.is_file():
        users = (f" and in {targets[1][0]} ({targets[1][1]}) for its users" if len(targets) > 1 else "")
        print(template.read_text(encoding="utf-8").replace("<milestone title>", title)
              .replace("<user notes>", users).rstrip())


# ---------------------------------------------------------------- epics: migrate (claude/frameworks/epics-migration.md)

PLAN_COLUMNS = {
    "labels": ["Action", "Label", "New name", "Issues"],
    "milestones": ["Action", "Title", "New title", "State", "Due", "Value delivered"],
    "epics": ["Slug", "Issue", "Title", "Definition"],
    "issues": ["Issue", "Action", "Title", "Epic", "Type", "Risk", "Size", "Hi", "Milestone", "Blocked by",
               "Commit", "Into", "Body", "Comment"],
}
PLAN_HEADING = re.compile(r"^#{2,6}\s+(?:\d+[.)]\s*)?(labels|milestones|epics|issues)\s*$", re.I)
ISSUE_ACTIONS = ("keep", "later", "merge", "not-planned", "completed", "flag")
WORK_ACTIONS = ("keep", "later", "completed")
OLD_ROADMAP = "docs/history/ROADMAP-phases.md"


def parse_plan(text: str) -> tuple[dict, list[str]]:
    """The proposal file's header and four tables; errors V1 (header) and V2 (tables)."""
    errors: list[str] = []
    header = {"repo": (block_line(text, "Repo") or "").strip("` "), "prefix": (block_line(text, "Prefix") or "").strip("` "),
              "hi_areas": split_list(block_line(text, "Hi areas")), "extra_labels": split_list(block_line(text, "Extra labels")),
              "report_labels": split_list(block_line(text, "Report labels"))}
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", header["repo"]):
        errors.append("V1 header: no **Repo:** owner/name")
    if not re.fullmatch(r"[A-Z]{2,4}", header["prefix"]):
        errors.append("V1 header: **Prefix:** must be 2-4 capital letters")
    elif header["prefix"] in NOT_ISSUES:
        errors.append(f"V1 header: **Prefix:** {header['prefix']} is a word change-ledger never reads as an ID; pick another")
    if not header["hi_areas"] or any(not SLUG.match(a) for a in header["hi_areas"]):
        errors.append("V1 header: **Hi areas:** must list one or more kebab-case slugs")
    tables: dict[str, list[dict]] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = PLAN_HEADING.match(lines[i].strip())
        i += 1
        if not m:
            continue
        key = m.group(1).lower()
        while i < len(lines) and not table_cells(lines[i]) and not lines[i].lstrip().startswith("#"):
            i += 1
        cells = table_cells(lines[i]) if i < len(lines) else None
        if not cells:
            errors.append(f"V2 tables: section {key} has no table")
            continue
        cols = PLAN_COLUMNS[key]
        if key == "issues" and [strip_md(c) for c in cells] == cols + ["Labels"]:
            cols = cols + ["Labels"]  # the optional last column (round 2): needs:filipe and blocked per row
        if [strip_md(c) for c in cells] != cols:
            errors.append(f"V2 tables: {key} columns must be {' | '.join(PLAN_COLUMNS[key])}"
                          + (" (and optionally | Labels last)" if key == "issues" else ""))
            continue
        rows = []
        i += 1
        while i < len(lines):
            row = table_cells(lines[i])
            if row is None:
                break
            i += 1
            if all(re.fullmatch(r":?-{3,}:?", c) for c in row if c):
                continue
            row += [""] * (len(cells) - len(row))
            rec = {col: row[n].replace("\\|", "|").strip() for n, col in enumerate(cols)}
            if key == "issues":
                rec.setdefault("Labels", "")
            rows.append(rec)
        tables[key] = rows
    for key in PLAN_COLUMNS:
        if key not in tables and not any(e.startswith(f"V2 tables: {key}") or f"section {key}" in e for e in errors):
            errors.append(f"V2 tables: no \"{key.capitalize()}\" section")
    return {"header": header, **{k: tables.get(k, []) for k in PLAN_COLUMNS}}, errors


def issue_ref(cell: str) -> int | None:
    m = re.fullmatch(r"#?(\d+)", (cell or "").strip())
    return int(m.group(1)) if m else None


def refs(cell: str) -> list[int | None]:
    return [issue_ref(x) for x in (cell or "").split(",") if x.strip() and x.strip() != "-"]


def split_title(title: str, known: set | frozenset = frozenset()) -> tuple[str | None, str]:
    """(the ID at the start of a title, the text after it). An ID needs its colon, unless the old roadmap knows
    it ("7.2 Export"), so "Node-18 upgrade" has no ID."""
    cur = (title or "").strip()
    m = GH_TITLE_ID.match(cur)
    if m and norm_issue(m.group(1)):
        return norm_issue(m.group(1)), cur[m.end():].strip()
    m = re.match(rf"^\s*({ISSUE_RE})\s+(?=\S)", cur)
    if m and norm_issue(m.group(1)) in known:
        return norm_issue(m.group(1)), cur[m.end():].strip()
    return None, cur


def desired_title(issue: dict, text: str, prefix: str, known: set | frozenset = frozenset()) -> str:
    """"<prefix>-<number>: <text>". Every issue gets its new ID: a legacy ID at the start of the title is
    dropped (its `Formerly` comment keeps it searchable). Blank text keeps the current text."""
    rest = split_title(issue["title"], known)[1]
    return f"{prefix}-{issue['number']}: {(text or rest).strip()}"


FORMERLY = re.compile(r"^Formerly (\S+?):", re.M)


def former_id(issue: dict) -> str | None:
    """The legacy ID recorded by the migration's `Formerly <ID>:` comment."""
    for c in issue.get("comments") or []:
        m = FORMERLY.search(c) if MARKER.format(kind="formerly") in c else None
        if m:
            return norm_issue(m.group(1))
    return None


def cell_text(cell: str | None) -> str:
    """A roadmap cell as body text: `<br>` becomes a line break; an empty or dash cell is ""."""
    text = re.sub(r"<br\s*/?>", "\n", cell or "", flags=re.I).strip()
    return "" if text in ("", "-", "—") else text


# Kept notes (decision 8, round 2): what the old body says that the epics framework made stale.
# A pointer line names the roadmap and says it holds the issue: a phrase, or a line that opens with "Roadmap
# issue …"/"Backlog row …". A note that only talks about a roadmap (a parser, a page) stays.
STALE_POINTER = re.compile(r"source of (?:truth|scope)|the roadmap wins|this issue mirrors"
                           r"|^[\s_*>]*(?:roadmap (?:issue|item|row)|backlog row)\b", re.I)
POINTER_MAX = 400  # longer lines say more than where the scope lives
DEPENDS_LINE = re.compile(r"^\s*(?:[-*+]\s+)?(?:\*\*|__)?\s*depends on\b", re.I)
MIRROR_FIELDS = {"expected risk", "expected size", "expected/seen risk", "expected/seen size", "risk", "size",
                 "depends on", "status", "roadmap status", "category", "phase", "milestone"}
NOTE_ITEM_TEXT = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.*\S)\s*$")
MD_HEADING = re.compile(r"^(#{1,6})\s")


def plain_words(text: str) -> str:
    """Text without Markdown links, emphasis and code marks, lowercased, spaces collapsed: for comparing."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text or "")
    return re.sub(r"\s+", " ", re.sub(r"[`*_]|- \[[ xX]\]", " ", text)).strip().lower()


def is_pointer(line: str) -> bool:
    return len(line) <= POINTER_MAX and "roadmap" in line.lower() and bool(STALE_POINTER.search(line))


def dropped_depends(body: str) -> list[str]:
    """The `Depends on` values that kept_notes drops, other than "none"."""
    out, fence = [], False
    for line in (body or "").splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            continue
        cells = None if fence else table_cells(line)
        if cells and len(cells) == 2 and strip_md(cells[0]).lower() == "depends on":  # an attribute table's row
            value = strip_md(cells[1]).strip(" *_:.")
        elif not fence and DEPENDS_LINE.match(line):
            value = strip_md(re.sub(r"(?i)^.*?depends on\b\W*", "", line)).strip(" *_:.")
        else:
            continue
        if not re.match(r"(?i)(none\b|n/a\b|-$|—$|$)", value):
            out.append(value)
    return out


def kept_notes(body: str, head: str) -> str:
    """The old body as the new body's `## Notes`, without what went stale: lines that point at the roadmap as
    the source, `Depends on` lines (Blocked by replaces them), two-column tables that only repeat roadmap
    attributes, and items or lines already in the new Scope and Acceptance (`head`). Headings left empty go;
    the rest move one level down, so Notes never holds a second `## Scope` or `## Acceptance`."""
    ref = plain_words(head)
    lines = (body or "").strip().splitlines()
    out, fence, i = [], False, 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        if fence or line.lstrip().startswith(("```", "~~~")):
            out.append(line)
            i += 1
            continue
        cells = table_cells(line)
        if cells is not None:
            j = i
            while j < len(lines) and table_cells(lines[j]) is not None:
                j += 1
            rows = [table_cells(x) for x in lines[i + 1:j]]
            rows = [rw for rw in rows if not all(re.fullmatch(r":?-{3,}:?", c) for c in rw if c)]
            if not (len(cells) == 2 and rows and all(strip_md(rw[0]).lower() in MIRROR_FIELDS for rw in rows)):
                out += lines[i:j]
            i = j
            continue
        i += 1
        if is_pointer(line) or DEPENDS_LINE.match(line):
            continue
        item = NOTE_ITEM_TEXT.match(line)
        text = plain_words(item.group(1) if item else line)
        if not MD_HEADING.match(line) and len(text) >= (12 if item else 20) and text in ref:
            continue
        out.append(line)
    # drop headings whose section is now empty, then move the rest one level down
    kept, fence = [], False
    for n, line in enumerate(out):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        h = None if fence else MD_HEADING.match(line)
        if h:
            rest = []
            for nxt in out[n + 1:]:
                nh = MD_HEADING.match(nxt)
                if nh and len(nh.group(1)) <= len(h.group(1)):
                    break
                rest.append(nxt)
            if not any(x.strip() and not MD_HEADING.match(x) for x in rest):  # empty, or only empty subheadings
                continue
            line = "#" + line if len(h.group(1)) < 6 else line
        kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def has_marker(issue: dict, kind: str) -> bool:
    return any(MARKER.format(kind=kind) in c for c in issue["comments"])


class Migration:
    """A proposal file checked against the repo's GitHub state, and the writes that make GitHub match it."""

    def __init__(self, plan: dict, state: dict, repo: str, top: Path, block: dict):
        self.plan, self.state, self.repo, self.top, self.block = plan, state, repo, Path(top), block
        h = plan["header"]
        self.prefix, self.areas, self.extra = h["prefix"], h["hi_areas"], h["extra_labels"]
        self.report = h.get("report_labels") or []
        self.by_number = {i["number"]: i for i in state["issues"]}
        self.rows = {}
        for r in plan["issues"]:
            n = issue_ref(r["Issue"])
            if n is not None and n not in self.rows:
                self.rows[n] = r
        self.slugs = [e["Slug"] for e in plan["epics"]]
        self.final_ms = {(m["New title"] if m["Action"].lower() == "rename" and m["New title"] else m["Title"]): m
                         for m in plan["milestones"]}
        old = self.top / OLD_ROADMAP
        self.old_roadmap = parse_roadmap(old.read_text(encoding="utf-8")) if old.is_file() else {}
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.owner: list[str] = []

    # -- lookups against the current state

    def label_names(self) -> dict[str, dict]:
        return {x["name"].lower(): x for x in self.state["labels"]}

    def milestone(self, title: str) -> dict | None:
        return next((m for m in self.state["milestones"] if m["title"] == title), None)

    def epic_number(self, slug: str) -> int | None:
        row = next((e for e in self.plan["epics"] if e["Slug"] == slug), None)
        if row and issue_ref(row["Issue"]):
            return issue_ref(row["Issue"])
        found = [i["number"] for i in self.state["issues"]
                 if "epic" in i["labels"] and f"epic:{slug}" in i["labels"]]
        return min(found) if found else None

    def epic_issues(self) -> set[int]:
        nums = {issue_ref(e["Issue"]) for e in self.plan["epics"] if issue_ref(e["Issue"])}
        nums |= {i["number"] for i in self.state["issues"] if "epic" in i["labels"]
                 and any(x.startswith("epic:") and x[5:] in self.slugs for x in i["labels"])}
        return nums

    def body_path(self, cell: str) -> Path | None:
        """A Body file inside the checkout; None for a path that leaves it (its text would go to GitHub)."""
        path = (self.top / cell).resolve()
        return path if path.is_relative_to(self.top.resolve()) else None

    def reported(self, issue: dict) -> bool:
        """An issue automation opened (a Report label): it needs no row."""
        report = {x.lower() for x in self.report}
        return any(x.lower() in report for x in issue["labels"])

    def commit_exists(self, sha: str) -> bool:
        return git(self.top, "cat-file", "-e", f"{sha}^{{commit}}") is not None

    # -- validation (V3-V15; V1 and V2 come from parse_plan)

    def validate(self) -> None:
        e, w = self.errors, self.warnings
        if self.plan["header"]["repo"] and self.plan["header"]["repo"].lower() != self.repo.lower():
            e.append(f"V1 header: Repo {self.plan['header']['repo']} is not this checkout's origin {self.repo}")
        if "agent-ci" not in self.areas:
            e.append("V1 header: Hi areas must include agent-ci (every project has it)")
        for a in self.areas:
            if a in HI_AREA_ALIASES:
                e.append(f"V1 header: Hi area {a} has the shared name {HI_AREA_ALIASES[a]}; use it")
            if a in HI_AREA_MAYBE:
                w.append(f"W5 Hi area {a}: when it is about personal data, use the shared name {HI_AREA_MAYBE[a]}")
        for old in sorted(x for x in self.old_roadmap if x.startswith(f"{self.prefix}-")):
            e.append(f"V14 IDs: {OLD_ROADMAP} has {old}, shaped like a new ID: pick a Prefix the old roadmap never used")
        epics = self.epic_issues()
        seen = set()
        for r in self.plan["issues"]:
            n = issue_ref(r["Issue"])
            if n is None or n not in self.by_number:
                e.append(f"V3 coverage: row {r['Issue'] or '(blank)'} names no issue of {self.repo}")
            elif n in seen:
                e.append(f"V3 coverage: #{n} has two rows")
            seen.add(n)
        for i in self.state["issues"]:
            if i["number"] in epics or (i["state"] == "CLOSED" and i["reason"] == "NOT_PLANNED") or self.reported(i):
                continue
            if i["number"] not in self.rows:
                e.append(f"V3 coverage: #{i['number']} has no row")
        # epics
        seen_slugs, seen_epics = set(), set()
        for ep in self.plan["epics"]:
            slug, n = ep["Slug"], ep["Issue"].strip().lower()
            if not SLUG.match(slug) or len(slug.split("-")) > 3:
                e.append(f"V7 epic: slug {slug!r} must be kebab case, at most 3 words")
            if slug in seen_slugs:
                e.append(f"V7 epic: {slug} listed twice")
            seen_slugs.add(slug)
            if n != "new":
                num = issue_ref(n)
                if num is None or num not in self.by_number:
                    e.append(f"V7 epic: {slug} names {ep['Issue']!r}, not an existing #N or new")
                elif num in seen_epics:
                    e.append(f"V7 epic: #{num} is two epics")
                elif num in self.rows:
                    e.append(f"V7 epic: #{num} is an epic and also has an Issues row")
                seen_epics.add(num)
            if not ep["Title"] or not ep["Definition"]:
                e.append(f"V7 epic: {slug} needs a Title and a Definition")
        # milestones
        ms_titles = {m["title"] for m in self.state["milestones"]}
        named = {r["Milestone"] for r in self.rows.values() if r["Milestone"] not in ("", "-")}
        listed = set()
        for m in self.plan["milestones"]:
            act = m["Action"].lower()
            if act not in ("keep", "create", "rename"):
                e.append(f"V8 milestone: action {m['Action']!r} for {m['Title']!r}")
            if m["State"].lower() not in ("open", "closed"):
                e.append(f"V8 milestone: {m['Title']!r} State must be open or closed")
            if m["Due"] and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", m["Due"]):
                e.append(f"V8 milestone: {m['Title']!r} Due must be YYYY-MM-DD")
            if act == "rename" and not m["New title"]:
                e.append(f"V8 milestone: rename of {m['Title']!r} needs a New title")
            if act in ("keep", "rename") and m["Title"] not in ms_titles and m["New title"] not in ms_titles:
                e.append(f"V8 milestone: {m['Title']!r} does not exist on GitHub (use create)")
            listed |= {m["Title"], m["New title"]}
            final = m["New title"] if act == "rename" and m["New title"] else m["Title"]
            closed = m["State"].lower() == "closed"
            if (not closed or final in named) and not MILESTONE_NAME.match(final):
                e.append(f"V8 milestone: {final!r} must be named vX.Y.Z <value delivered>")
            if act == "create" and closed and final not in named:
                e.append(f"V8 milestone: closed {final!r} holds no issue; create a past milestone only for closed issues")
            if final.lower().startswith("phase") or final in [x["Title"] for x in self.plan["epics"]]:
                w.append(f"W3 milestone {final!r} is named like a phase or an epic; name it by value delivered")
        for t in ms_titles - listed:
            e.append(f"V8 milestone: {t!r} on GitHub has no row in Milestones")
        opened = [t for t, m in self.final_ms.items() if m["State"].lower() == "open"]
        if len(opened) > 3:
            e.append(f"V9 horizon: {len(opened)} milestones would be open: {', '.join(opened)}")
        # labels
        scheme = {k.lower() for k in scheme_labels(self.slugs, self.areas)}
        extra = {x.lower() for x in self.extra + self.report}
        listed_labels = {}
        for r in self.plan["labels"]:
            act, name = r["Action"].lower(), r["Label"]
            listed_labels[name.lower()] = act
            if act not in ("rename", "delete", "keep"):
                e.append(f"V10 labels: action {r['Action']!r} for {name!r}")
            if act == "keep" and name.lower() not in extra:
                e.append(f"V10 labels: keep {name!r} needs it in Extra labels or Report labels")
            if act in ("rename", "delete") and name.lower() in scheme:
                e.append(f"V10 labels: {name!r} is a scheme label; it cannot be renamed or deleted")
            if act == "rename" and (r["New name"] or "").lower() not in scheme | extra:
                e.append(f"V10 labels: rename {name!r} must target a scheme or Extra label, not {r['New name']!r}")
        for x in self.state["labels"]:
            low = x["name"].lower()
            if low not in scheme and low not in extra and low not in listed_labels and not low.startswith("phase:"):
                e.append(f"V10 labels: {x['name']!r} is neither a scheme label nor in the Labels table")
        # issues
        deps: dict[int, list[int]] = {}
        ids: dict[str, list[int]] = {}
        old_ids = set(self.old_roadmap)
        for n, r in self.rows.items():
            issue = self.by_number.get(n)
            if not issue:
                continue
            act = r["Action"].lower()
            ref = f"#{n}"
            if act not in ISSUE_ACTIONS:
                e.append(f"V4 action: {ref} action {r['Action']!r}")
                continue
            cell = (r.get("Labels") or "").strip()
            row_labels = [] if cell in ("", "-") else split_list(cell)
            bad = [x for x in row_labels if x not in ROW_LABELS]
            if bad:
                e.append(f"V6 values: {ref} Labels takes needs:filipe, blocked or -, not {', '.join(bad)}")
            if act == "flag" and cell and "needs:filipe" not in row_labels:
                e.append(f"V6 values: {ref} is a flag; its Labels keep needs:filipe")
            if "blocked" in row_labels and "blocked" not in issue["labels"] and not r["Comment"]:
                e.append(f"V13 comments: {ref} adds blocked; name the blocker in Comment")
            if act == "later" and issue["state"] != "OPEN":
                e.append(f"V4 action: {ref} is closed; later is for open issues")
            if act == "completed" and issue["state"] != "CLOSED":
                e.append(f"V4 action: {ref} is open; completed is for closed issues")
            if act in WORK_ACTIONS:
                for col in ("Epic", "Type", "Risk", "Size"):
                    if not r[col] or r[col] == "-":
                        e.append(f"V5 required: {ref} ({act}) needs {col}")
                if act in ("keep", "completed") and (not r["Milestone"] or r["Milestone"] == "-"):
                    e.append(f"V5 required: {ref} ({act}) needs a Milestone")
                if act == "later" and r["Milestone"] not in ("", "-"):
                    e.append(f"V5 required: {ref} is later; its Milestone is -")
                if r["Type"] and r["Type"].removeprefix("type:") not in TYPES:
                    e.append(f"V6 values: {ref} Type {r['Type']!r}")
                if r["Risk"] and r["Risk"] not in RISKS:
                    e.append(f"V6 values: {ref} Risk {r['Risk']!r}")
                if r["Size"] and r["Size"] not in SIZES:
                    e.append(f"V6 values: {ref} Size {r['Size']!r}")
                his = split_list(r["Hi"])
                if (r["Risk"] == "Hi") != bool(his):
                    e.append(f"V6 values: {ref} Hi areas are given exactly when Risk is Hi")
                for a in his:
                    if a not in self.areas:
                        e.append(f"V6 values: {ref} Hi area {a!r} is not in the header")
                if r["Epic"] and r["Epic"] != "-" and r["Epic"] not in self.slugs:
                    e.append(f"V7 epic: {ref} Epic {r['Epic']!r} is not in the Epics table")
                if r["Milestone"] and r["Milestone"] != "-":
                    m = self.final_ms.get(r["Milestone"])
                    if not m:
                        e.append(f"V8 milestone: {ref} Milestone {r['Milestone']!r} is not in the Milestones table")
                    elif issue["state"] == "OPEN" and m["State"].lower() == "closed":
                        e.append(f"V8 milestone: open {ref} is in closed milestone {r['Milestone']!r}")
                if (act == "keep" and issue["state"] == "CLOSED" and issue["reason"] != "NOT_PLANNED"
                        and not issue["linked_pr"] and issue["closer"] not in ("PullRequest", "Commit")
                        and not any(re.search(r"\bCompleted in [0-9a-f]{7,40}\b", c) for c in issue["comments"])):
                    e.append(f"V11 closed without PR: {ref} has no linked PR or closing commit; use completed or flag")
                cur_epic = [x[5:] for x in issue["labels"] if x.startswith("epic:")]
                if cur_epic and r["Epic"] not in cur_epic and not r["Comment"]:
                    e.append(f"V13 comments: {ref} moves from epic {cur_epic[0]} to {r['Epic']}; say why in Comment")
                body = (r["Body"] or "").strip()
                is_file = body.lower() not in ("", "roadmap", "keep")
                needs_body = issue["state"] == "OPEN" and act != "completed" and not (
                    HEADING_SCOPE.search(issue["body"]) and HEADING_ACCEPTANCE.search(issue["body"]))
                if needs_body and body.lower() != "keep" and dropped_depends(issue["body"]) and not refs(r["Blocked by"]):
                    w.append(f"W7 #{n}: its old body says Depends on {'; '.join(dropped_depends(issue['body']))}, which "
                             "the new body drops; Blocked by is empty (keep it in a Body file if it is not an issue)")
                if is_file and body != ISSUE_BODIES.format(n=n):
                    e.append(f"V15 bodies: {ref} Body file must be {ISSUE_BODIES.format(n=n)}, not {body!r}")
                elif needs_body and body.lower() in ("", "roadmap"):
                    rec = self.old_roadmap.get(self.legacy_id(issue) or "") or {}
                    if not cell_text(rec.get("criteria")):
                        w.append(f"W6 #{n} has no Acceptance in {OLD_ROADMAP}: its body gets \"{ACCEPTANCE_TODO}\"")
                elif needs_body and is_file:
                    f = self.body_path(body)
                    text = f.read_text(encoding="utf-8") if f and f.is_file() else ""
                    if not (HEADING_SCOPE.search(text) and HEADING_ACCEPTANCE.search(text)):
                        e.append(f"V15 bodies: {ref} Body file {body!r} is missing or lacks ## Scope and ## Acceptance")
            if act == "completed":
                sha = r["Commit"].strip()
                if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
                    e.append(f"V12 links: {ref} Commit must be 7-40 hex digits")
                elif not self.commit_exists(sha):
                    e.append(f"V12 links: {ref} commit {sha} is not in this checkout")
            if act == "merge":
                into = issue_ref(r["Into"])
                target = self.rows.get(into) if into else None
                if not target or target["Action"].lower() not in WORK_ACTIONS:
                    e.append(f"V12 links: {ref} merges into {r['Into'] or '(blank)'}, which must be a keep, later or completed row")
            if act in ("merge", "not-planned", "flag") and not r["Comment"]:
                e.append(f"V13 comments: {ref} ({act}) needs a Comment")
            for b in refs(r["Blocked by"]):
                if b is None or b not in self.by_number:
                    e.append(f"V12 links: {ref} Blocked by names a missing issue")
                elif b == n:
                    e.append(f"V12 links: {ref} is blocked by itself")
                else:
                    deps.setdefault(n, []).append(b)
            if act not in ("merge", "not-planned"):
                old = self.legacy_id(issue)
                if old and not old.startswith(f"{self.prefix}-"):
                    ids.setdefault(old, []).append(n)
                    if old not in old_ids:
                        w.append(f"W4 #{n} title starts with {old!r}, which is not in {OLD_ROADMAP}: migrate drops it "
                                 "as a legacy ID; if it is a word, give the issue a Title that keeps it")
        for iid, nums in ids.items():
            if len(nums) > 1:
                e.append(f"V14 IDs: legacy ID {iid} is on {', '.join(f'#{x}' for x in nums)}: merge one into the other, "
                         "mark it not-planned or flag it")
        # cycles in Blocked by
        visiting, done = set(), set()

        def visit(n, path):
            if n in visiting:
                e.append(f"V12 links: Blocked by has a cycle: {' -> '.join(f'#{x}' for x in path + [n])}")
                return
            if n in done:
                return
            visiting.add(n)
            for b in deps.get(n, []):
                visit(b, path + [n])
            visiting.discard(n)
            done.add(n)
        for n in list(deps):
            visit(n, [])
        # warnings
        for slug in self.slugs:
            members = [r for r in self.rows.values() if r["Epic"] == slug]
            opened_members = [r for r in members if self.by_number.get(issue_ref(r["Issue"]), {}).get("state") == "OPEN"]
            if len(members) < 2 or len(opened_members) > 20:
                w.append(f"W1 epic {slug} has {len(members)} issues ({len(opened_members)} open)")
        if self.block:
            for key, mine in (("prefix", self.prefix), ("hi_areas", self.areas), ("extra_labels", self.extra),
                              ("report_labels", self.report)):
                theirs = self.block.get(key)
                if theirs and theirs != mine:
                    w.append(f"W2 AGENTS.md block {key} is {theirs}, the file says {mine}")

    # -- the writes, by stage; each op is (description, callable or None while it waits on an earlier stage)

    def stage1(self) -> list:
        ops = []
        have = self.label_names()
        scheme = scheme_labels(self.slugs, self.areas)
        renamed = set()
        for r in self.plan["labels"]:
            if r["Action"].lower() != "rename":
                continue
            old, new = r["Label"], r["New name"]
            if old.lower() in have and new.lower() not in have and new.lower() not in renamed:
                renamed.add(new.lower())
                fields = [("new_name", new)] + ([("color", scheme[new][0]), ("description", scheme[new][1])]
                                               if new in scheme else [])
                ops.append((f"rename label {old} -> {new}",
                            lambda old=old, fields=fields: gh_write(self.repo, "PATCH", f"labels/{qlabel(old)}", fields)))
        for name, (color, desc) in scheme.items():
            cur = have.get(name.lower())
            if cur is None:
                if name.lower() in renamed:
                    continue
                ops.append((f"create label {name}", lambda name=name, color=color, desc=desc: gh_write(
                    self.repo, "POST", "labels", [("name", name), ("color", color), ("description", desc)])))
            elif cur["color"] != color or cur["description"] != desc:
                ops.append((f"set colour and description of {cur['name']}", lambda cur=cur, color=color, desc=desc: gh_write(
                    self.repo, "PATCH", f"labels/{qlabel(cur['name'])}", [("color", color), ("description", desc)])))
        for m in self.plan["milestones"]:
            act, title = m["Action"].lower(), m["Title"]
            final = m["New title"] if act == "rename" and m["New title"] else title
            cur = self.milestone(final) or (self.milestone(title) if act == "rename" else None)
            fields = []
            if m["Due"]:
                fields.append(("due_on", f"{m['Due']}T00:00:00Z"))
            if m["Value delivered"]:
                fields.append(("description", m["Value delivered"]))
            if cur is None and act == "create":
                ops.append((f"create milestone {title} ({m['State'].lower()})", lambda title=title, m=m, fields=fields: gh_write(
                    self.repo, "POST", "milestones", [("title", title), ("state", m["State"].lower())] + fields)))
                continue
            if cur is None:
                continue
            patch = []
            if cur["title"] != final:
                patch.append(("title", final))
            if m["Due"] and cur.get("due") != m["Due"]:
                patch.append(("due_on", f"{m['Due']}T00:00:00Z"))
            if m["Value delivered"] and cur.get("description") != m["Value delivered"]:
                patch.append(("description", m["Value delivered"]))
            if patch:
                ops.append((f"update milestone {cur['title']}: " + ", ".join(k for k, _ in patch),
                            lambda cur=cur, patch=patch: gh_write(self.repo, "PATCH", f"milestones/{cur['number']}", patch)))
        for ep in self.plan["epics"]:
            if ep["Issue"].strip().lower() == "new" and self.epic_number(ep["Slug"]) is None:
                ops.append((f"create epic issue \"{self.prefix}-<n>: {ep['Title']}\" (epic, epic:{ep['Slug']})",
                            lambda ep=ep: self.create_epic(ep)))
        return ops

    def create_epic(self, ep: dict) -> None:
        made = gh_write(self.repo, "POST", "issues", [("title", ep["Title"]), ("body", epic_body(self.repo, ep["Slug"], ep["Definition"])),
                                                       ("labels[]", "epic"), ("labels[]", f"epic:{ep['Slug']}")])
        n = made["number"]
        gh_write(self.repo, "PATCH", f"issues/{n}", [("title", f"{self.prefix}-{n}: {ep['Title']}")])

    def legacy_id(self, issue: dict) -> str | None:
        """The issue's ID before the migration: in its title still, or in its `Formerly` comment once retitled."""
        old = split_title(issue["title"], set(self.old_roadmap))[0]
        if old and old != f"{self.prefix}-{issue['number']}":
            return old
        return former_id(issue)

    def formerly_op(self, issue: dict, title: str):
        """Before a retitle drops a legacy ID, a comment keeps it (and `start` finds the issue by it)."""
        old = split_title(issue["title"], set(self.old_roadmap))[0]
        if not old or old == title.split(":", 1)[0]:
            return None
        return self.comment_op(issue, "formerly", f"Formerly {old}: the ID before the epics migration "
                                                  f"(`{OLD_ROADMAP}` keeps it).")

    def comment_op(self, issue: dict, kind: str, text: str):
        if has_marker(issue, kind):
            return None
        body = f"{text}\n\n{MARKER.format(kind=kind)}"
        return (f"#{issue['number']}: comment \"{short(text, 70)}\"",
                lambda: gh_write(self.repo, "POST", f"issues/{issue['number']}/comments", [("body", body)]))

    def label_ops(self, issue: dict, want: set[str], strip: tuple) -> list:
        ops = []
        cur = set(issue["labels"])
        drop = sorted(x for x in cur if (x.startswith(strip) or x == "epic") and x not in want)
        add = sorted(want - cur)
        for x in drop:
            ops.append((f"#{issue['number']}: remove label {x}",
                        lambda x=x: gh_write(self.repo, "DELETE", f"issues/{issue['number']}/labels/{qlabel(x)}")))
        if add:
            ops.append((f"#{issue['number']}: add labels {', '.join(add)}",
                        lambda add=add: gh_write(self.repo, "POST", f"issues/{issue['number']}/labels", [("labels[]", x) for x in add])))
        return ops

    def stage2(self) -> list:
        ops = []
        n_of = {i["number"]: i for i in self.state["issues"]}
        for ep in self.plan["epics"]:
            num = self.epic_number(ep["Slug"])
            issue = n_of.get(num) if num else None
            if not issue:
                ops.append((f"epic {ep['Slug']}: set up once it exists", None))
                continue
            ops += self.label_ops(issue, {"epic", f"epic:{ep['Slug']}"}, ("risk:", "size:", "type:", "epic:", "hi:"))
            title = desired_title(issue, ep["Title"], self.prefix, set(self.old_roadmap))
            op = self.formerly_op(issue, title)
            ops += [op] if op else []
            patch = [("title", title)] if issue["title"] != title else []
            doc = EPIC_DOC.format(slug=ep["Slug"])
            if doc not in issue["body"]:
                patch.append(("body", epic_body(self.repo, ep["Slug"], ep["Definition"]) + ("\n\n" + issue["body"] if issue["body"] else "")))
            raw = [("milestone", "null")] if issue["milestone"] else []
            if patch or raw:
                ops.append((f"#{num}: epic " + ", ".join([k for k, _ in patch] + (["no milestone"] if raw else [])),
                            lambda num=num, patch=patch, raw=raw: gh_write(self.repo, "PATCH", f"issues/{num}", patch, raw)))
        for n, r in sorted(self.rows.items()):
            issue = n_of.get(n)
            if not issue:
                continue
            act = r["Action"].lower()
            if act in WORK_ACTIONS:
                want = {f"epic:{r['Epic']}", f"type:{r['Type'].removeprefix('type:')}", f"risk:{r['Risk']}",
                        f"size:{r['Size']}"} | {f"hi:{a}" for a in split_list(r["Hi"])}
                ops += self.label_ops(issue, want, RATING_PREFIXES)
                patch, raw = [], []
                title = desired_title(issue, r["Title"], self.prefix, set(self.old_roadmap))
                op = self.formerly_op(issue, title)
                ops += [op] if op else []
                if issue["title"] != title:
                    patch.append(("title", title))
                if act == "later":
                    if issue["milestone"]:
                        raw.append(("milestone", "null"))
                else:
                    ms = self.milestone(r["Milestone"])
                    if ms is None:
                        ops.append((f"#{n}: milestone {r['Milestone']} once it exists", None))
                    elif issue["milestone_number"] != ms["number"]:
                        raw.append(("milestone", ms["number"]))
                body = self.new_body(issue, r)
                if body is not None:
                    patch.append(("body", body))
                if patch or raw:
                    ops.append((f"#{n}: set " + ", ".join([k for k, _ in patch] + [k for k, _ in raw]),
                                lambda n=n, patch=patch, raw=raw: gh_write(self.repo, "PATCH", f"issues/{n}", patch, raw)))
                epic = self.epic_number(r["Epic"])
                if epic is None:
                    ops.append((f"#{n}: parent epic {r['Epic']} once it exists", None))
                elif issue["parent"] != epic:
                    ops.append((f"#{n}: parent -> epic #{epic} ({r['Epic']})", lambda epic=epic, issue=issue: set_parent(self.repo, epic, issue)))
                blockers = [b for b in refs(r["Blocked by"]) if b and b not in issue["blocked_by"]]
                if blockers:
                    ops.append((f"#{n}: blocked by {', '.join(f'#{b}' for b in blockers)}",
                                lambda issue=issue, blockers=blockers: add_blocked_by(self.repo, issue, blockers, self.by_number, report=lambda s: None)))
                if r["Comment"]:
                    op = self.comment_op(issue, "comment", r["Comment"])
                    ops += [op] if op else []
                if act == "completed":
                    op = self.comment_op(issue, "completed", f"Completed in {r['Commit'].strip()}")
                    ops += [op] if op else []
            elif act == "merge":
                into = issue_ref(r["Into"])
                op = self.comment_op(issue, "merge", f"Merged into #{into}: {r['Comment']}")
                ops += [op] if op else []
                target = n_of.get(into)
                if target:
                    op = self.comment_op(target, f"absorbs-{n}", f"Absorbs #{n}.")
                    ops += [op] if op else []
            elif act == "not-planned":
                op = self.comment_op(issue, "not-planned", f"Not planned: {r['Comment']}")
                ops += [op] if op else []
            elif act == "flag" and "needs:filipe" not in issue["labels"] and not (r.get("Labels") or "").strip():
                ops.append((f"#{n}: add label needs:filipe", lambda n=n: gh_write(
                    self.repo, "POST", f"issues/{n}/labels", [("labels[]", "needs:filipe")])))
            ops += self.row_label_ops(issue, r)
        return ops

    def row_label_ops(self, issue: dict, r: dict) -> list:
        """The Labels column: blank leaves needs:filipe and blocked alone; `-` removes both; a list sets exactly
        those (a flag row always keeps needs:filipe)."""
        cell = (r.get("Labels") or "").strip()
        if not cell:
            return []
        want = set() if cell == "-" else set(split_list(cell)) & set(ROW_LABELS)
        if r["Action"].lower() == "flag":
            want.add("needs:filipe")
        cur = set(issue["labels"])
        ops = [(f"#{issue['number']}: remove label {x}",
                lambda x=x: gh_write(self.repo, "DELETE", f"issues/{issue['number']}/labels/{qlabel(x)}"))
               for x in ROW_LABELS if x in cur and x not in want]
        add = sorted(want - cur)
        if add:
            ops.append((f"#{issue['number']}: add labels {', '.join(add)}", lambda: gh_write(
                self.repo, "POST", f"issues/{issue['number']}/labels", [("labels[]", x) for x in add])))
        return ops

    def new_body(self, issue: dict, r: dict) -> str | None:
        """The issue body with Scope and Acceptance, or None when it keeps its body (Q5)."""
        choice = (r["Body"] or "").strip()
        if issue["state"] != "OPEN" or r["Action"].lower() == "completed" or choice.lower() == "keep":
            return None
        if HEADING_SCOPE.search(issue["body"]) and HEADING_ACCEPTANCE.search(issue["body"]):
            return None
        if choice.lower() in ("", "roadmap"):
            rec = self.old_roadmap.get(self.legacy_id(issue) or "") or {}
            title = (r["Title"] or split_title(issue["title"], set(self.old_roadmap))[1]).strip()
            scope = cell_text(rec.get("scope")) or title
            head = f"## Scope\n\n{scope}\n\n## Acceptance\n\n{cell_text(rec.get('criteria')) or ACCEPTANCE_TODO}"
        else:
            f = self.body_path(choice)
            head = f.read_text(encoding="utf-8").strip() if f and f.is_file() else ""
            if not head:
                return None
        notes = kept_notes(issue["body"], head)
        return head + "\n\n## Notes\n\n" + (notes or f"Scope moved from `{OLD_ROADMAP}` at the epics migration.")

    def stage3(self) -> list:
        ops = []
        have = self.label_names()
        for r in self.plan["labels"]:
            act, old, new = r["Action"].lower(), r["Label"], r["New name"]
            if act == "rename" and old.lower() in have and new.lower() in have:
                carrying = [i for i in self.state["issues"] if old.lower() in [x.lower() for x in i["labels"]]
                            and new.lower() not in [x.lower() for x in i["labels"]]]
                for i in carrying:
                    ops.append((f"#{i['number']}: add label {new} (replaces {old})", lambda i=i, new=new: gh_write(
                        self.repo, "POST", f"issues/{i['number']}/labels", [("labels[]", new)])))
                real = have[old.lower()]["name"]
                ops.append((f"delete label {real} (renamed onto existing {new})",
                            lambda real=real: gh_write(self.repo, "DELETE", f"labels/{qlabel(real)}")))
            elif act == "delete" and old.lower() in have:
                real = have[old.lower()]["name"]
                ops.append((f"delete label {real}", lambda real=real: gh_write(self.repo, "DELETE", f"labels/{qlabel(real)}")))
        for x in self.state["labels"]:
            if x["name"].lower().startswith("phase:"):
                ops.append((f"delete label {x['name']}", lambda x=x: gh_write(self.repo, "DELETE", f"labels/{qlabel(x['name'])}")))
        return ops

    def owner_commands(self) -> list[str]:
        out = []
        for n, r in sorted(self.rows.items()):
            issue = self.by_number.get(n)
            if not issue or r["Action"].lower() not in ("merge", "not-planned"):
                continue
            if issue["state"] == "OPEN":
                out.append(f"gh issue close {n} -R {self.repo} --reason \"not planned\"")
            elif issue["reason"] != "NOT_PLANNED":
                out.append(f"gh api -X PATCH repos/{self.repo}/issues/{n} -f state=closed -f state_reason=not_planned")
        for m in self.plan["milestones"]:
            act = m["Action"].lower()
            final = m["New title"] if act == "rename" and m["New title"] else m["Title"]
            cur = self.milestone(final) or self.milestone(m["Title"])
            if cur and act != "create" and cur["state"].lower() != m["State"].lower():
                out.append(f"gh api -X PATCH repos/{self.repo}/milestones/{cur['number']} -f state={m['State'].lower()}"
                           f"  # {final}")
        return out


def cmd_migrate(args) -> None:
    """Apply a reviewed proposal file (claude/frameworks/epics-migration.md): a dry run until --yes."""
    con = connect()
    project, info = here(con, args.project)
    if not info:
        die("run inside the project's checkout", 2)
    repo, top = info[1], Path(info[2])
    if args.show_body is not None and args.yes:
        die("--show-body is read-only; leave out --yes", 2)
    path = Path(args.plan)
    if not path.is_absolute():
        path = Path.cwd() / path
    if not path.is_file():
        die(f"{args.plan}: no such file", 2)
    plan, errors = parse_plan(path.read_text(encoding="utf-8"))
    block = read_block(top)
    state = fetch_repo_state(repo)
    mig = Migration(plan, state, repo, top, block)
    mig.errors[:0] = errors
    if not errors:
        mig.validate()
    if args.show_body is not None:  # read-only: the body this run would write for one issue
        issue, row = mig.by_number.get(args.show_body), mig.rows.get(args.show_body)
        if not issue or not row:
            die(f"#{args.show_body} has no row in {args.plan}", 2)
        body = mig.new_body(issue, row) if row["Action"].lower() in WORK_ACTIONS else None
        print(body if body is not None else f"#{args.show_body} keeps its body")
        return
    for w in mig.warnings:
        print(f"warning: {w}")
    if mig.errors:
        print(f"{len(mig.errors)} errors; nothing was written:\n" + "\n".join(f"  {x}" for x in mig.errors))
        sys.exit(1)
    stages = (mig.stage1(), mig.stage2(), mig.stage3())
    total = sum(len(s) for s in stages)
    owner = mig.owner_commands()
    if not args.yes:
        for name, ops in zip(("labels, milestones and new epics", "issues", "labels to delete"), stages):
            if ops:
                print(f"{name}:\n" + "\n".join(f"  {d}" for d, _ in ops))
        if owner:
            print("for Filipe to run (migrate closes nothing):\n" + "\n".join(f"  {c}" for c in owner))
        print(f"{repo}: {plural(total, 'change')} to make, {len(mig.warnings)} warnings, 0 errors"
              + ("; run again with --yes to apply" if total else "; nothing to do"))
        return
    made = 0
    for stage in (1, 2, 3):
        if stage > 1:  # later stages see what the earlier ones made (new epics, milestones, renamed labels)
            mig = Migration(plan, fetch_repo_state(repo), repo, top, mig.block)
        ops = (mig.stage1, mig.stage2, mig.stage3)[stage - 1]()
        for desc, fn in ops:
            if fn is None:
                warn(f"skipped: {desc}")
                continue
            try:
                fn()
            except GhError as err:
                print(f"failed: {desc}: {err}\n{plural(made, 'change')} made; fix the cause and run again "
                      "(a re-run makes only what is still missing)")
                sys.exit(1)
            made += 1
            print(f"  {desc}")
    print(f"{repo}: {plural(made, 'change')} made")
    if owner:
        print("for Filipe to run (migrate closes nothing):\n" + "\n".join(f"  {c}" for c in owner))
    print("run the dry run again: it must report nothing to do")


# ---------------------------------------------------------------- dump and restore (local only)

def refuse_git_path(path: Path) -> None:
    """A dump never sits in a git work tree, where a commit could take it off the machine."""
    probe = path if path.is_dir() else path.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if git(probe, "rev-parse", "--show-toplevel"):
        die(f"{path} is inside a git work tree; keep the dump outside every repository "
            "(an external disk or a private sync folder)", 2)


def export_db(con, out: Path, force: bool) -> None:
    refuse_git_path(out)
    if out == db_path().expanduser().resolve():
        die(f"{out} is the live ledger; write the dump elsewhere", 2)
    if out.exists() and not force:
        die(f"{out} exists; pass --force to overwrite it", 2)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    with closing_sqlite(part) as dst:
        con.backup(dst)
    os.replace(part, out)
    n = con.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
    print(f"wrote the whole ledger ({plural(n, 'change')}, schema {SCHEMA_VERSION}) to {out}; nothing was uploaded")


@contextlib.contextmanager
def closing_sqlite(path: Path, uri: bool = False):
    con = sqlite3.connect(str(path), uri=uri)
    try:
        yield con
    finally:
        con.close()


def cmd_import(args) -> None:
    """Restore a dump that `export --format db` wrote: into an empty ledger, or with --replace after keeping
    the current file as a .bak copy beside it."""
    src_path = Path(args.path).expanduser().resolve()
    refuse_git_path(src_path)
    if not src_path.is_file():
        die(f"{src_path}: no such file", 2)
    with closing_sqlite(Path(src_path.as_uri() + "?mode=ro"), uri=True) as src:
        try:
            version = src.execute("PRAGMA user_version").fetchone()[0]
            count = src.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
        except sqlite3.DatabaseError:
            die(f"{src_path} is not a change-ledger dump", 2)
        if version > SCHEMA_VERSION:
            die(f"{src_path} uses schema {version}; this change-ledger knows {SCHEMA_VERSION}. Pull agent-config.")
        live = db_path()
        live.parent.mkdir(parents=True, exist_ok=True)
        if live.exists():
            with closing_sqlite(live) as cur:
                try:
                    have = cur.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
                    what = plural(have, "change")
                except sqlite3.OperationalError as err:
                    if "locked" in str(err) or "busy" in str(err):
                        die(f"{live} is in use by another change-ledger: try again when it finishes")
                    have, what = (0, "") if live.stat().st_size == 0 else (-1, "an unreadable database")
                except sqlite3.DatabaseError:  # unreadable: the usual reason to restore, and still kept
                    have, what = -1, "an unreadable database"
                if have and not args.replace:
                    die(f"{live} already holds {what}; pass --replace to swap it for the dump "
                        "(the current file is kept as a .bak copy)", 2)
                if have:
                    bak = live.with_name(f"{live.name}.bak-{now_utc().strftime('%Y%m%dT%H%M%SZ')}")
                    if have < 0:  # SQLite cannot read it, so keep its bytes
                        import shutil
                        for suffix in ("", "-wal", "-shm"):  # the WAL may hold transactions not yet in the file
                            if Path(f"{live}{suffix}").exists():
                                shutil.copy2(f"{live}{suffix}", f"{bak}{suffix}")
                    else:
                        with closing_sqlite(bak) as dst:
                            cur.backup(dst)
                    print(f"kept the current ledger as {bak}")
            if have < 0:  # its bytes are in the .bak copy; SQLite cannot write over it
                for path in (live, Path(f"{live}-wal"), Path(f"{live}-shm")):
                    path.unlink(missing_ok=True)
        with closing_sqlite(live) as dst:
            src.backup(dst)
    connect()  # brings an older dump up to this schema
    print(f"imported {plural(count, 'change')} from {src_path} into {live}")


# ---------------------------------------------------------------- sync

STATE_TO_STATUS = {"OPEN": "pr_open", "MERGED": "merged", "CLOSED": "closed"}


def pr_fields(pr: dict) -> dict:
    code = doc = 0
    weighted = []
    for item in pr.get("files") or []:
        path = item.get("path") or ""
        added = item.get("additions") or 0
        kind = classify_path(path)
        if kind == "code":
            code += added
        elif kind == "doc":
            doc += added
        weighted.append((added + (item.get("deletions") or 0), path))
    weighted.sort(key=lambda w: (-w[0], w[1]))
    created = parse_ts(pr.get("createdAt"))
    # Rework is counted from the moment the PR is up for review (a draft: when it was marked ready).
    # Author dates survive a rebase, commit dates do not, so a rebase alone does not count as rework.
    opened = parse_ts(pr["reviewSince"]) if "reviewSince" in pr else created
    commits = pr.get("commits") or []
    after = 0
    if opened:
        for commit in commits:
            if ((commit.get("parents") or {}).get("totalCount") or 0) > 1:
                continue  # a merge commit catches up with the base branch; a conflict shows in `mergeable` instead
            when = parse_ts(commit.get("authoredDate"))
            if when and when > opened + timedelta(seconds=90):
                after += 1
    ci, failing = ci_state(pr.get("statusCheckRollup"))
    return {
        "pr": pr["number"],
        "pr_url": pr.get("url"),
        "branch": pr.get("headRefName") or None,
        "author": (pr.get("author") or {}).get("login"),
        "additions": pr.get("additions"),
        "deletions": pr.get("deletions"),
        "files": pr.get("changedFiles"),
        "code_lines": code,
        "doc_lines": doc,
        "paths": json.dumps([p for _, p in weighted[:40]]),
        "commits": pr["commit_count"] if pr.get("commit_count") is not None else len(commits),
        "commits_after_open": after,
        "ci": ci,
        "failing": failing,
        "mergeable": pr.get("mergeable") or None,
        "gh_comments": (pr.get("comments_count") or 0) + (pr.get("reviews_count") or 0),
        "opened_at": iso(opened),  # up for review; None while the PR is a draft that was never ready
        "merged_at": iso(parse_ts(pr.get("mergedAt"))),
        "closed_at": iso(parse_ts(pr.get("closedAt"))),
        "created": iso(created),  # not stored: the time of the pr_opened event and of a new row
        "draft": bool(pr.get("isDraft")),
    }


SYNCED_FIELDS = ("pr", "pr_url", "branch", "author", "additions", "deletions", "files", "code_lines",
                 "doc_lines", "paths", "commits", "commits_after_open", "ci", "mergeable", "gh_comments",
                 "opened_at", "merged_at", "closed_at")


def upsert_pr(con, project, pr: dict) -> tuple[int, int]:
    """Create or refresh the change for one PR. Returns (created, updated) as 0/1."""
    name = project["name"]
    f = pr_fields(pr)
    row = con.execute("SELECT * FROM changes WHERE project = ? AND pr = ?", (name, f["pr"])).fetchone()
    if row is None and f["branch"]:
        row = con.execute("SELECT * FROM changes WHERE project = ? AND pr IS NULL AND branch = ? "
                          "ORDER BY id DESC LIMIT 1", (name, f["branch"])).fetchone()
    title = pr.get("title") or f"PR #{f['pr']}"
    created = row is None
    if created:
        ts = f["created"] or iso(now_utc())
        cur = con.execute(
            "INSERT INTO changes(project, issue, title, kind, status, profile, source, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'pr_open', ?, 'github', ?, ?)",
            (name, issue_of(title, f["branch"]), title, kind_of(title, f["branch"]), project["profile"], ts, ts))
        row = get_change(con, cur.lastrowid)
    status = STATE_TO_STATUS.get(pr.get("state"), row["status"])
    if status == "pr_open" and f["draft"]:  # a draft is still being worked on, not waiting on Filipe
        status = row["status"] if row["status"] in ("planning", "awaiting_approval", "in_progress") else "in_progress"
    if row["status"] == "abandoned" and status == "closed":
        status = "abandoned"
    events = []
    if row["pr"] is None:
        events.append({"kind": "pr_opened", "ts": f["created"], "actor": "github",
                       "note": f"PR #{f['pr']}" + (" as a draft" if f["draft"] else "")})
    elif status == "pr_open" and row["status"] == "in_progress" and pr.get("lastReadyAt"):
        events.append({"kind": "ready", "ts": pr["lastReadyAt"], "actor": "github", "note": "marked ready for review"})
    if status == "merged" and row["status"] != "merged":
        events.append({"kind": "merged", "ts": f["merged_at"], "actor": "github"})
    if status == "closed" and row["status"] not in ("closed", "abandoned"):
        events.append({"kind": "closed", "ts": f["closed_at"], "actor": "github", "note": "closed without merging"})
    if f["ci"] == "fail" and row["ci"] != "fail":
        events.append({"kind": "ci", "actor": "github", "verdict": "fail", "note": f["failing"]})
    elif f["ci"] == "pass" and row["ci"] == "fail":
        events.append({"kind": "ci", "actor": "github", "verdict": "pass", "note": "checks green again"})
    if f["mergeable"] == "CONFLICTING" and row["mergeable"] != "CONFLICTING":
        events.append({"kind": "conflict", "actor": "github", "note": "conflicts with the base branch"})
    updates = {k: f[k] for k in SYNCED_FIELDS}
    updates["status"] = status
    updates["conflicted"] = 1 if row["conflicted"] or f["mergeable"] == "CONFLICTING" else 0
    if not row["kind"]:
        updates["kind"] = kind_of(title, f["branch"])
    if not row["issue"]:
        updates["issue"] = issue_of(title, f["branch"])
    if row["source"] == "github":
        updates["title"] = title
    changed = any(row[k] != v for k, v in updates.items())
    if changed:
        update_change(con, row["id"], **updates)
    for event in events:
        add_event(con, row["id"], **event)
    return int(created), int(changed and not created)


STRANDED_DAYS = 30  # how far back the stranded-merge audit looks, so an old, settled case stops warning


def stranded_merges(repo: str, prs: list[dict]) -> list[str]:
    """Warnings for merged PRs whose merge commit is not on the default branch: a PR stacked on another
    branch and merged after that branch was already merged and deleted. Read-only: it asks GitHub's
    compare API whether each merge commit is an ancestor of the default branch. PRs merged into the
    default branch itself, and those merged more than STRANDED_DAYS ago, are not checked. A stranded PR
    whose head commit later reached the default branch (another PR re-landed its branch) is settled and
    does not warn."""
    since = now_utc() - timedelta(days=STRANDED_DAYS)
    candidates = [pr for pr in prs if pr.get("mergedAt") and pr.get("mergeCommit") and pr.get("baseRefName")
                  and (parse_ts(pr["mergedAt"]) or since) > since]
    if not candidates:
        return []
    try:
        default = gh(["api", f"repos/{repo}", "--jq", ".default_branch"]).strip()
    except GhError as err:
        return [f"{repo}: cannot read the default branch for the stranded-merge check: {err}"]
    found = []
    def on_default(oid: str) -> bool:  # "ahead" or "diverged": the commit is not on the default branch
        status = gh(["api", f"repos/{repo}/compare/{default}...{oid}", "--jq", ".status"]).strip()
        return status in ("behind", "identical")

    for pr in candidates:
        if pr["baseRefName"] == default:
            continue
        try:
            reached = on_default(pr["mergeCommit"]) or bool(pr.get("headRefOid")) and on_default(pr["headRefOid"])
        except GhError as err:
            found.append(f"{repo}: PR #{pr['number']} merged into {pr['baseRefName']}; "
                         f"cannot check that it reached {default}: {err}")
            continue
        if not reached:
            found.append(f"{repo}: PR #{pr['number']} merged into {pr['baseRefName']}, not {default}: "
                         f"its changes are not on {default} unless a later PR brought them over")
    return found


def sync(con, names: list[str] | None = None, limit: int = 100, roadmaps: bool = True,
         report=print, tokens: bool = True) -> bool:
    projects = discover(con)
    if names:
        known = {p["name"] for p in projects}
        for missing in sorted(set(names) - known):
            warn(f"{missing}: not a known project")
        projects = [p for p in projects if p["name"] in names]
    ok = True
    for project in projects:
        # Every read from GitHub happens before the first write, so no write transaction stays open
        # while gh runs; another agent's `log` would otherwise wait on it and fail with "locked".
        try:
            prs = fetch_prs(project["repo"], limit)
        except GhError as err:
            warn(f"{project['name']}: {err}")
            ok = False
            continue
        seen = {pr["number"] for pr in prs}
        # A PR still open in the ledger but older than the window (many newer PRs since) is read by
        # number; otherwise it would stay open here after GitHub merged or closed it.
        behind = {r["pr"]: r["id"] for r in con.execute(
            "SELECT id, pr FROM changes WHERE project = ? AND pr IS NOT NULL "
            "AND status NOT IN ('merged', 'closed', 'abandoned')", (project["name"],)) if r["pr"] not in seen}
        if behind:
            try:
                older, missing = fetch_prs_by_number(project["repo"], sorted(behind))
                prs += older
            except GhError as err:
                warn(f"{project['name']}: PRs {', '.join(f'#{n}' for n in sorted(behind))}: {err}")
                ok, missing = False, []
            for n in missing:
                warn(f"{project['name']}: change #{behind[n]} names PR #{n}, which GitHub does not have; "
                     f"correct it with `change-ledger set --id {behind[n]} --pr <number>`")
        found = agents = None
        if roadmaps:  # the default branch is the truth: local checkouts often sit on old branches
            try:
                found = fetch_roadmap(project["repo"])
                agents = fetch_file(project["repo"], "AGENTS.md")
            except GhError as err:
                warn(f"{project['name']} roadmap: {err}")
                found = agents = None
        stranded = stranded_merges(project["repo"], prs)
        created = updated = 0
        for pr in prs:
            c, u = upsert_pr(con, project, pr)
            created, updated = created + c, updated + u
        note = ""
        if found:
            note = f", {import_roadmap(con, project['name'], *found)} roadmap issues"
        if agents is not None:
            m = PROFILE_RE.search(agents)
            con.execute("UPDATE projects SET profile = ? WHERE name = ?",
                        (m.group(1).lower() if m else None, project["name"]))
        con.execute("UPDATE projects SET synced_at = ? WHERE name = ?", (iso(now_utc()), project["name"]))
        con.commit()
        report(f"{project['name']}: {len(prs)} PRs read, {created} new, {updated} updated{note}")
        for line in stranded:
            warn(line)
    if tokens:
        read, matched = sync_tokens(con)
        report(f"transcripts: {read} sessions read; {matched} session slices (project and branch) matched to a change")
        sync_thread_models(con)
    return ok


# ---------------------------------------------------------------- token usage from local transcripts
# Claude Code writes one JSONL transcript per session under ~/.claude/projects/<cwd-slug>/<session>.jsonl,
# and one per subagent under <session>/subagents/. This part reads them and the T3 state database, both
# local files, and writes counts to the ledger: no message text, no tool input, no working directory.
# It runs no subprocess and opens no socket (the tests assert both), so nothing leaves the machine.

TOKEN_FLAG = 100_000_000  # a session over this many tokens is flagged in stats and the report
USAGE_FIELDS = (("input_tokens", "fresh_input"), ("output_tokens", "output"),
                ("cache_read_input_tokens", "cache_read"), ("cache_creation_input_tokens", "cache_write"))
TOKEN_COLUMNS = tuple(col for _, col in USAGE_FIELDS)
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def transcripts_root() -> Path:
    env = os.environ.get("CHANGE_LEDGER_TRANSCRIPTS")
    if env:
        return Path(env).expanduser()
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(config).expanduser() if config else Path.home() / ".claude") / "projects"


def t3_home() -> Path:
    env = os.environ.get("CHANGE_LEDGER_T3")
    return Path(env).expanduser() if env else Path.home() / ".t3"


def json_list(value) -> list:
    try:
        items = json.loads(value) if value else []
    except ValueError:
        return []
    return items if isinstance(items, list) else []


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def read_transcript(path: Path, calls: dict, subagent: bool) -> int:
    """Add one transcript's model calls to calls (message id -> counts with the call's working directory,
    branch, model and time). One call is written as several entries: it counts once, with its largest
    counts. Returns the number of unreadable lines."""
    try:
        handle = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    bad = 0
    with handle:
        for n, line in enumerate(handle):
            if '"assistant"' not in line:  # cheap filter: most lines are tool results and user turns
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant":
                continue
            msg = entry.get("message")
            if not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
                continue
            mid = _text(msg.get("id")) or f"{path}:{n}"
            counts = {col: _count(msg["usage"].get(key)) for key, col in USAGE_FIELDS}
            old = calls.get(mid)
            if old:
                old.update({col: max(counts[col], old[col]) for col in TOKEN_COLUMNS})
                continue
            model = _text(msg.get("model"))
            calls[mid] = {**counts, "subagent": subagent, "cwd": _text(entry.get("cwd")),
                          "branch": _text(entry.get("gitBranch")),
                          "model": model if model and not model.startswith("<") else None,  # not "<synthetic>"
                          "ts": iso(parse_ts(entry["timestamp"])) if _text(entry.get("timestamp")) else None}
    return bad


def session_files(root: Path):
    """(session id, main transcript, its subagent transcripts) for every session under root."""
    try:
        dirs = sorted(d for d in root.iterdir() if d.is_dir())
    except OSError:
        return
    for d in dirs:
        for main in sorted(d.glob("*.jsonl")):
            yield main.stem, main, sorted((d / main.stem / "subagents").glob("*.jsonl"))


def project_of(cwd: str | None, projects) -> str | None:
    """The project whose clone holds the working directory: the clone itself, its .claude/worktrees, or a
    T3 worktree under ~/.t3/worktrees/<clone folder name>. The longest match wins."""
    if not cwd:
        return None
    c, worktrees, best = Path(cwd), t3_home() / "worktrees", None
    for p in projects:
        if not p["path"]:
            continue
        base = Path(p["path"])
        for root in (base, worktrees / base.name):
            if (c == root or root in c.parents) and (best is None or len(str(root)) > len(str(best[1]))):
                best = (p["name"], root)
    return best[0] if best else None


def usage_slices(sid: str, calls: dict, projects) -> list[dict]:
    """A session's calls added up per (project, branch): one session can serve several changes."""
    where: dict[str | None, str | None] = {}
    slices: dict[tuple, dict] = {}
    for call in calls.values():
        if call["cwd"] not in where:
            where[call["cwd"]] = project_of(call["cwd"], projects)
        key = (where[call["cwd"]], call["branch"])
        s = slices.setdefault(key, {"session_id": sid, "project": key[0], "branch": key[1], "calls": 0,
                                    "max_context": 0, "subagent_tokens": 0, "models": set(), "first_ts": None,
                                    "last_ts": None, **{col: 0 for col in TOKEN_COLUMNS}})
        tokens = sum(call[col] for col in TOKEN_COLUMNS)
        for col in TOKEN_COLUMNS:
            s[col] += call[col]
        s["calls"] += 1
        s["max_context"] = max(s["max_context"], call["fresh_input"] + call["cache_read"] + call["cache_write"])
        s["subagent_tokens"] += tokens if call["subagent"] else 0
        if call["model"]:
            s["models"].add(call["model"])
        if call["ts"]:
            s["first_ts"] = min(s["first_ts"] or call["ts"], call["ts"])
            s["last_ts"] = max(s["last_ts"] or call["ts"], call["ts"])
    return [{**s, "models": json.dumps(sorted(s["models"]))} for s in slices.values()]


def t3_sessions() -> dict[str, set[str]]:
    """T3 thread id -> the Claude session ids T3 ran for it, read-only from T3's state database. T3 can
    change that schema at any time: anything unexpected gives no mapping, and the branch match remains."""
    path = t3_home() / "userdata" / "statev2.sqlite"
    if not path.is_file():
        return {}
    try:
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)) as t3:
            rows = t3.execute("SELECT thread_id, payload_json FROM orchestration_v2_projection_provider_threads").fetchall()
    except sqlite3.Error:
        return {}
    found: dict[str, set[str]] = {}
    for thread, payload in rows:
        if isinstance(thread, str) and isinstance(payload, str):
            found.setdefault(thread, set()).update(UUID_RE.findall(payload))
    return found


def _latest_before(candidates: list[dict], when: str | None) -> int | None:
    """The newest change started before `when`; else the oldest one (it started after the slice)."""
    if not candidates:
        return None
    before = [c for c in candidates if not when or c["created_at"] <= when]
    pick = max(before, key=lambda c: (c["created_at"], c["id"])) if before else \
        min(candidates, key=lambda c: (c["created_at"], c["id"]))
    return pick["id"]


def match_usage(con) -> int:
    """Point every slice (a session's calls in one project, on one branch) at its change. A feature branch
    matches the change on that branch. Any other slice goes to a change of its session: one that recorded
    the session id, one whose T3 thread ran it, or one another slice of the session matched. Among several,
    the newest change started before the slice's last call. A slice that matches nothing keeps its last
    match. Returns the number of slices matched."""
    changes = [dict(r) for r in con.execute("SELECT id, project, branch, thread, sessions, created_at FROM changes")]
    t3 = t3_sessions() if any(c["thread"] for c in changes) else {}
    by_branch, by_session = {}, {}
    for c in changes:
        if c["branch"] and c["branch"] not in DEFAULT_BRANCHES:
            by_branch.setdefault((c["project"], c["branch"]), []).append(c)
        for sid in {*json_list(c["sessions"]), *t3.get(c["thread"] or "", ())}:
            by_session.setdefault((c["project"], sid), []).append(c)
    rows = [dict(r) for r in con.execute("SELECT id, session_id, project, branch, change_id, last_ts FROM token_usage "
                                         "WHERE project IS NOT NULL")]
    found = {}
    for r in rows:
        if r["branch"] and r["branch"] not in DEFAULT_BRANCHES:
            found[r["id"]] = _latest_before(by_branch.get((r["project"], r["branch"]), []), r["last_ts"])
    by_id = {c["id"]: c for c in changes}
    branch_matches: dict[str, set[int]] = {}
    for r in rows:
        if found.get(r["id"]):
            branch_matches.setdefault(r["session_id"], set()).add(found[r["id"]])
    for r in rows:
        if found.get(r["id"]):
            continue
        siblings = branch_matches.get(r["session_id"], set())
        candidates = {c["id"]: c for c in by_session.get((r["project"], r["session_id"]), [])}
        candidates.update({cid: by_id[cid] for cid in siblings if by_id[cid]["project"] == r["project"]})
        found[r["id"]] = _latest_before(list(candidates.values()), r["last_ts"])
    matched = 0
    for r in rows:
        cid = found.get(r["id"]) or r["change_id"]
        if cid != r["change_id"]:
            con.execute("UPDATE token_usage SET change_id = ? WHERE id = ?", (cid, r["id"]))
        matched += cid is not None
    return matched


def sync_tokens(con) -> tuple[int, int]:
    """Read the transcripts that changed since the last sync, store their counts, then match each slice
    to a change. Returns (sessions read, slices matched). A session whose transcripts are gone keeps its
    rows, so a change's totals stay as last recorded."""
    projects = con.execute("SELECT name, path FROM projects").fetchall()
    known = {r[0]: (r[1], r[2]) for r in con.execute("SELECT session_id, file_size, file_mtime FROM token_sessions")}
    read = []  # every file is read before the first write, so no write transaction waits on the disk
    for sid, main, subs in session_files(transcripts_root()):
        try:
            stats = [f.stat() for f in (main, *subs)]
        except OSError:
            continue
        signature = (sum(st.st_size for st in stats), max(st.st_mtime for st in stats))
        if known.get(sid) == signature:
            continue
        calls = {}
        bad = read_transcript(main, calls, subagent=False)
        for sub in subs:
            bad += read_transcript(sub, calls, subagent=True)
        read.append((sid, signature, usage_slices(sid, calls, projects), bad))
    now = iso(now_utc())
    for sid, (size, mtime), slices, bad in read:
        # Claude Code may delete part of a session (a subagent file) and keep the rest: a slice never
        # shrinks, so the totals stay as last recorded for what is gone.
        previous = {(r["project"], r["branch"]): {k: r[k] for k in r.keys() if k != "id"} for r in con.execute(
            "SELECT * FROM token_usage WHERE session_id = ?", (sid,))}
        merged = dict(previous)
        for s in slices:
            old = previous.get((s["project"], s["branch"]))
            s["change_id"] = old["change_id"] if old else None
            if not old or sum(s[c] for c in TOKEN_COLUMNS) >= sum(old[c] for c in TOKEN_COLUMNS):
                merged[s["project"], s["branch"]] = s
        con.execute("DELETE FROM token_usage WHERE session_id = ?", (sid,))
        for s in merged.values():
            con.execute(f"INSERT INTO token_usage({', '.join(s)}) VALUES ({', '.join('?' * len(s))})", tuple(s.values()))
        con.execute("INSERT INTO token_sessions(session_id, file_size, file_mtime, synced_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(session_id) DO UPDATE SET file_size = excluded.file_size, "
                    "file_mtime = excluded.file_mtime, synced_at = excluded.synced_at", (sid, size, mtime, now))
        if bad:
            warn(f"transcript {sid}: {plural(bad, 'unreadable line')} skipped")
    matched = match_usage(con)
    con.commit()
    return len(read), matched


def record_session(con, cid: int) -> None:
    """Add the running Claude Code session to the change, so its tokens match without the branch."""
    sid = (os.environ.get("CLAUDE_CODE_SESSION_ID") or "").strip()
    row = get_change(con, cid)
    if not sid or len(sid) > 100 or row is None:
        return
    sessions = json_list(row["sessions"])
    if sid not in sessions:
        update_change(con, cid, sessions=json.dumps([*sessions, sid]))


def fmt_tokens(n: int | None) -> str:
    if n is None:
        return "–"
    for limit, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= limit:
            return f"{n / limit:.1f}{unit}"
    return str(n)


# ---------------------------------------------------------------- queries and metrics

def load_rows(con, project: str | None = None, since: str | None = None) -> list[dict]:
    query, params = "SELECT * FROM v_changes WHERE 1 = 1", []
    if project:
        query += " AND project = ?"
        params.append(project)
    if since:
        query += " AND COALESCE(opened_at, created_at) >= ?"
        params.append(since)
    query += " ORDER BY COALESCE(opened_at, created_at) DESC, id DESC"
    return [dict(r) for r in con.execute(query, params)]


RATING_FIELDS = ("exp_risk", "seen_risk", "exp_size", "seen_size")


def ledger_ratings(con, project: str | None = None, aliases: dict[str, str] | None = None,
                   seen_also: int | None = -1) -> dict[tuple[str, str], dict]:
    """(project, issue) -> the ledger's rating halves, each from the oldest change that has it.

    The oldest change is the issue's own PR; later ones are follow-ups (a fix, "record as verified").
    Closed and abandoned changes are left out, so a dropped attempt never hides a rating. `aliases`
    maps a legacy ID to its ID after the epics migration (legacy_aliases), so both count as one issue.
    With `seen_also` other than -1, seen halves come only from merged changes and the change with that
    id (None: no other), so a roadmap write never records an in-flight issue's seen rating."""
    query = ("SELECT id, status, project, issue, " + ", ".join(RATING_FIELDS) + " FROM changes "
             "WHERE issue IS NOT NULL AND status NOT IN ('closed', 'abandoned')")
    params: list = []
    if project:
        query += " AND project = ?"
        params.append(project)
    out: dict[tuple[str, str], dict] = {}
    for r in con.execute(query + " ORDER BY id", params):
        rec = out.setdefault((r["project"], (aliases or {}).get(r["issue"], r["issue"])), {})
        final = seen_also == -1 or r["status"] == "merged" or r["id"] == seen_also
        for f in RATING_FIELDS:
            if r[f] and f not in rec and (final or not f.startswith("seen_")):
                rec[f] = r[f]
    return out


ISSUE_LINK = re.compile(r"\]\([^)]*/issues/(\d+)\)")


def legacy_aliases(top, prefix: str | None) -> dict[str, str]:
    """Legacy ID -> `<prefix>-<n>`, read from the old roadmap that the epics migration keeps (OLD_ROADMAP):
    each row's ID links to its GitHub issue n, and the migration gave issue n the ID <prefix>-<n>.
    A row with no issue link has no new ID. Empty without a prefix or an old roadmap."""
    path = Path(top) / OLD_ROADMAP
    if not prefix or not path.is_file():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = table_cells(line)
        link = ISSUE_LINK.search(cells[0]) if cells else None
        iid = norm_issue(strip_md(cells[0])) if link else None
        if iid and iid != f"{prefix}-{link.group(1)}":
            out.setdefault(iid, f"{prefix}-{link.group(1)}")
    return out


def load_issues(con, project: str | None = None) -> list[dict]:
    """Roadmap issues (the mirror), with each rating half the roadmap leaves empty taken from the ledger.

    The seen half lives in the ledger until a phase-end PR writes it into the roadmap."""
    if project:
        rows = [dict(r) for r in con.execute("SELECT * FROM issues WHERE project = ?", (project,))]
    else:
        rows = [dict(r) for r in con.execute("SELECT * FROM issues")]
    ledger = ledger_ratings(con, project)
    for r in rows:
        for f, value in ledger.get((r["project"], r["issue"]), {}).items():
            r[f] = r[f] or value
    return rows


def roadmap_updates(text: str, ledger: dict[str, dict]) -> tuple[str, list[list[str]], list[list[str]]]:
    """The roadmap text with each empty rating half filled from the ledger; the filled cells and the
    cells whose filled half disagrees with the ledger, each as [issue, field, roadmap cell, ledger cell].
    A half the roadmap already has is never changed: it is the record people edit. Cells that are not
    a rating, and the -/- of a withdrawn issue, are left alone."""
    lines = text.splitlines(keepends=True)
    changed: list[list[str]] = []
    differ: list[list[str]] = []
    for iid, field, line, n, value in list(roadmap_cells(text)):
        if field not in ("risk", "size") or iid not in ledger:
            continue
        pattern = RISK_CELL if field == "risk" else SIZE_CELL
        if not pattern.match(strip_md(value)):  # not a rating cell (Med, TBD): never touched
            continue
        exp, seen = split_rating(value, pattern)
        if not (exp or seen):  # -/-: a withdrawn issue keeps it
            continue
        led_exp, led_seen = ledger[iid].get(f"exp_{field}"), ledger[iid].get(f"seen_{field}")
        if (exp and led_exp and exp != led_exp) or (seen and led_seen and seen != led_seen):
            differ.append([iid, field, strip_md(value), f"{led_exp or '-'}/{led_seen or '-'}"])
        new_exp, new_seen = exp or led_exp, seen or led_seen
        if (new_exp, new_seen) == (exp, seen):
            continue
        cell = f"{new_exp or '-'}/{new_seen or '-'}"
        raw = lines[line]
        body = raw.rstrip("\r\n")
        parts = re.split(r"(?<!\\)\|", body)  # parts[0] is what precedes the first pipe
        old = re.search(r"(Lo|Med|Hi|Sm|Md|Lg|-)\s*/\s*(Lo|Med|Hi|Sm|Md|Lg|-)", parts[n + 1])
        if old:  # keeps `code` or **bold** around the rating
            parts[n + 1] = parts[n + 1][:old.start()] + cell + parts[n + 1][old.end():]
        else:  # decoration inside the rating (`Lo`/`-`): the cell is written plain
            parts[n + 1] = f" {cell} "
        lines[line] = "|".join(parts) + raw[len(body):]
        changed.append([iid, field, strip_md(value), cell])
    return "".join(lines), changed, differ


def open_asks(con, project: str | None = None) -> list[dict]:
    query = ("SELECT e.*, c.project, c.issue, c.title FROM events e JOIN changes c ON c.id = e.change_id "
             "WHERE e.kind = 'ask' AND c.status NOT IN ('merged', 'closed', 'abandoned') "
             "AND NOT EXISTS (SELECT 1 FROM events a WHERE a.change_id = e.change_id "
             "AND a.kind = 'answer' AND a.id > e.id)")
    params = []
    if project:
        query += " AND c.project = ?"
        params.append(project)
    return [dict(r) for r in con.execute(query + " ORDER BY e.id", params)]


def estimate_hits(issues: list[dict], field: str, order: tuple) -> dict:
    pairs = [(r[f"exp_{field}"], r[f"seen_{field}"]) for r in issues if r[f"exp_{field}"] and r[f"seen_{field}"]]
    right = sum(1 for e, s in pairs if e == s)
    under = sum(1 for e, s in pairs if order.index(s) > order.index(e))
    return {"total": len(pairs), "right": right, "under": under, "over": len(pairs) - right - under}


def summarize(rows: list[dict], issues: list[dict]) -> dict:
    """Metrics over changes. Bot PRs (Dependabot) are left out of the rates."""
    human = [r for r in rows if not r["bot"]]
    merged = [r for r in human if r["status"] == "merged"]
    closed_prs = [r for r in human if r["status"] in ("closed", "abandoned") and r["pr"]]
    clean = [r for r in merged if r["outcome"] == "clean"]
    hours = [r["hours_to_merge"] for r in merged if r["hours_to_merge"] is not None]
    agent = [r for r in human if r["source"] == "agent"]
    asks = sum(r["asks"] for r in agent)
    open_prs = [r for r in rows if r["status"] == "pr_open"]
    by_size = {}
    for size in SIZES:
        group = [r for r in merged if r["measured_size"] == size]
        by_size[size] = (len(group), sum(1 for r in group if r["outcome"] == "clean"))
    return {
        "changes": len(human),
        "merged": len(merged),
        "closed": len(closed_prs),
        "clean": len(clean),
        "merge_rate": ratio(len(merged), len(merged) + len(closed_prs)),
        "clean_rate": ratio(len(clean), len(merged)),
        "median_hours": statistics.median(hours) if hours else None,
        "rework_commits": ratio(sum(r["commits_after_open"] or 0 for r in merged), len(merged)),
        "agent_changes": len(agent),
        "asks": asks,
        "asks_per_change": ratio(asks, len(agent)),
        "asks_by_reason": {k: sum(r[f"asks_{k}"] for r in agent) for k in ASK_REASONS},
        "review_blocks": sum(r["review_blocks"] for r in agent),
        "feedback_rounds": sum(r["feedback_rounds"] for r in agent),
        "open_prs": len(open_prs),
        "stale": sum(1 for r in open_prs if hours_since(r["opened_at"]) > STALE_HOURS),
        "ci_red": sum(1 for r in open_prs if r["ci"] == "fail"),
        "conflicting": sum(1 for r in open_prs if r["mergeable"] == "CONFLICTING"),
        "ever_conflicted": sum(1 for r in human if r["conflicted"]),
        "size_est": estimate_hits(issues, "size", SIZES),
        "risk_est": estimate_hits(issues, "risk", RISKS),
        "clean_by_size": by_size,
        "no_summary": sum(1 for r in agent if r["status"] in ("pr_open", "merged") and not r["summary"]),
        "no_seen": sum(1 for r in agent if r["status"] == "merged" and not (r["risk_seen"] and r["size_seen"])),
    }


def fmt_rate(value: float | None) -> str:
    return "-" if value is None else f"{100 * value:.0f}%"


def fmt_num(value: float | None, digits: int = 1) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


# ---------------------------------------------------------------- the PR text

NOTES_EXCLUDE = "change-ledger-*.md"


def notes_file(cwd, cid: int) -> Path | None:
    """A change's PR text file, at the checkout's top: git-ignored through info/exclude, kept when a conversation
    is compacted. Not in the git folder: Claude Code asks for approval before every write under .git/. A file an
    older version left in the git folder is still used while it exists."""
    top = git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return None
    name = f"change-ledger-{cid}.md"
    path, gitdir = Path(top) / name, git(cwd, "rev-parse", "--absolute-git-dir")
    legacy = Path(gitdir) / name if gitdir else None
    return legacy if legacy and legacy.is_file() and not path.exists() else path


def exclude_notes(cwd) -> None:
    """Keep PR text files out of `git status` in every worktree of the clone (info/exclude is shared)."""
    found = git(cwd, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    if not found:
        return
    path = Path(found)
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if NOTES_EXCLUDE not in text.splitlines():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text + ("" if not text or text.endswith("\n") else "\n") + NOTES_EXCLUDE + "\n",
                            encoding="utf-8")
    except OSError as err:
        warn(f"{path}: could not add {NOTES_EXCLUDE} ({err}); keep the PR text file out of commits")


def md_section(text: str, heading: str) -> list[str] | None:
    """The lines under a Markdown heading, up to the next heading of the same or a higher level."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if not (m and m.group(2).strip().lower() == heading.lower()):
            continue
        body = []
        for nxt in lines[i + 1:]:
            h = re.match(r"^(#{1,6})\s", nxt)
            if h and len(h.group(1)) <= len(m.group(1)):
                break
            body.append(nxt)
        return body
    return None


def first_paragraph(lines: list[str], limit: int = 300) -> str | None:
    """The first paragraph of a section, as one line: the ledger's summary when finish gets none."""
    para = []
    for line in lines:
        if line.strip():
            para.append(re.sub(r"^\s*[-*+]\s+", "", line).strip())
        elif para:
            break
    text = " ".join(para)
    return short(text, limit) if text else None


def review_verdict(word: str, note: str | None = None) -> tuple[str, str | None]:
    """A reviewer's verdict word as the defined word, and the note; a drift word is kept at the front of the note."""
    word = " ".join(word.upper().split())
    if word not in REVIEW_DRIFT:
        return word, note
    return REVIEW_DRIFT[word], f"{word}: {note}" if note else word


def parse_notes(lines: list[str]) -> tuple[list[dict], list[tuple[str | None, str]], list[str]]:
    """Events and lessons from the list items under "Questions and decisions", and the lines not understood.

    - decision|context|access|correction|blocked: <question> Answer: <answer>
    - plan approved|rejected: <adjustments or why>
    - <reviewer>: PASS|BLOCK|APPROVED|CHANGES NEEDED|NEEDS FILIPE|NEEDS INPUT, <findings that held>
      (ACCEPT, ACCEPT WITH NOTES, APPROVED WITH NOTES, REJECT, REJECTED and FAIL are read too, see REVIEW_DRIFT)
    - feedback: <what Filipe asked for after the PR opened>
    - lesson for <target>: <what would have prevented it>
    - new issue: <ID> #<GitHub issue>: <why it was found>
    """
    events: list[dict] = []
    lessons: list[tuple[str | None, str]] = []
    unknown: list[str] = []
    rounds: dict[str, int] = {}
    plans = 0
    for raw in lines:
        m = NOTE_ITEM.match(raw)
        if not m:  # prose is fine; an entry written without "- " in front would be lost, so say so
            text = raw.strip()
            if text and any(p.match(text) for p in (NOTE_ASK, NOTE_PLAN, NOTE_FEEDBACK, NOTE_LESSON, NOTE_NEW_ISSUE, NOTE_REVIEW)):
                unknown.append(f"{text} (not a list item)")
            continue
        if re.fullmatch(r"(none|nothing|n/a)\.?", m.group(1), re.I):
            continue
        item = m.group(1)
        if a := NOTE_ASK.match(item):
            events.append({"kind": "ask", "reason": a.group(1).lower(), "actor": "dev", "note": a.group(2).strip()})
        elif p := NOTE_PLAN.match(item):
            plans += 1
            events.append({"kind": "plan", "actor": "dev", "round": plans})
            events.append({"kind": p.group(1).lower(), "actor": "filipe", "note": p.group(2).strip() or None})
        elif f := NOTE_FEEDBACK.match(item):
            events.append({"kind": "feedback", "actor": "filipe", "note": f.group(1).strip()})
        elif new := NOTE_NEW_ISSUE.match(item):
            events.append({"kind": "new_issue", "actor": "dev", "note": new.group(1).strip()})
        elif lesson := NOTE_LESSON.match(item):
            lessons.append(((lesson.group(1) or "").strip() or None, lesson.group(2).strip()))
        elif r := NOTE_REVIEW.match(item):
            actor = r.group(1).lower()
            rounds[actor] = rounds.get(actor, 0) + 1
            verdict, note = review_verdict(r.group(2), r.group(3).strip() or None)
            events.append({"kind": "review", "actor": actor, "verdict": verdict, "round": rounds[actor], "note": note})
        else:
            unknown.append(item)
    return events, lessons, unknown


# ---------------------------------------------------------------- resolving the current change

def find_current(con, project, info):
    """(open change on this branch, else open change of this T3 thread, or None; current branch)."""
    branch = current_branch(info[2]) if info else None
    thread = os.environ.get("T3CODE_THREAD_ID")
    base = "SELECT * FROM changes WHERE project = ? AND status NOT IN ('merged', 'closed', 'abandoned')"
    row = None
    if branch:
        row = con.execute(base + " AND branch = ? ORDER BY id DESC LIMIT 1", (project["name"], branch)).fetchone()
    if row is None and thread:
        row = con.execute(base + " AND thread = ? ORDER BY id DESC LIMIT 1", (project["name"], thread)).fetchone()
    if row is not None and branch and row["branch"] != branch and row["pr"] is None:
        update_change(con, row["id"], branch=branch)  # the work moved to a new branch before its PR opened
        row = get_change(con, row["id"])
    return row, branch


def resolve_change(con, args):
    """--id, else the open change on this branch, else the open change of this T3 thread."""
    if getattr(args, "id", None):
        row = get_change(con, args.id)
        if not row:
            die(f"no change #{args.id}", 2)
        return row
    project, info = here(con, getattr(args, "project", None))
    row, branch = find_current(con, project, info)
    if row is None:
        die(f"no open change for this checkout of {project['name']}"
            f"{' on ' + branch if branch else ''}: pass --id, or run `change-ledger start` first", 2)
    return row


def change_line(row) -> str:
    parts = [f"#{row['id']}", row["project"]]
    if row["issue"]:
        parts.append(row["issue"])
    text = " ".join(parts) + f' "{short(row["title"], 60)}" · {row["status"]}'
    text += f" · risk {row['exp_risk'] or '-'}/{row['seen_risk'] or '-'} · size {row['exp_size'] or '-'}/{row['seen_size'] or '-'}"
    if row["pr"]:
        text += f" · PR #{row['pr']}"
    return text


# ---------------------------------------------------------------- commands

LOW_EFFORTS = ("low", "medium")  # below the high that a Hi or Lg rating wants


def dev_lines(row, model: str | None, effort: str | None) -> list[str]:
    """What `start` prints about the dev: the session's model and effort against the change's rating (from
    v_changes, so the roadmap's when the ledger has none), and a warning when a Hi or Lg change runs below
    high. Only this session's effort warns: a stored one may be an earlier session's, and an unknown one is
    no mismatch."""
    shown_model = model or (f"{row['model']} (stored)" if row["model"] else "model unknown")
    shown_effort = (f"effort {effort}" if effort
                    else f"effort {row['effort']} (stored)" if row["effort"] else "effort unknown")
    risk, size = row["risk_expected"], row["size_expected"]
    lines = [f"Dev: {shown_model} · {shown_effort} · rating {risk or '-'}/{size or '-'}"]
    reasons = [reason for reason, hit in (("Hi risk", risk == "Hi"), ("Lg size", size == "Lg")) if hit]
    if reasons and effort and effort.strip().lower() in LOW_EFFORTS:
        lines.append(f"WARNING: {' and '.join(reasons)} on effort {effort}; the rating wants high. "
                     "Say so at the top of the plan; Filipe decides any switch.")
    return lines


def validated(value: str | None, allowed: tuple, flag: str) -> str | None:
    if value is None:
        return None
    for option in allowed:
        if value.lower() == option.lower():
            return option
    die(f"{flag} takes {', '.join(allowed)}, not {value!r}", 2)


def behind_line(top) -> str | None:
    """A warning line when the checkout lacks commits of origin's default branch (as last fetched):
    its AGENTS.md, and so the Framework and Agent workflow lines read from it, may be stale."""
    for name in ("main", "master"):
        count = git(top, "rev-list", "--count", f"HEAD..origin/{name}")
        if count is not None:
            return (f"warning: this checkout is behind origin/{name} by {count} commit(s); rebase or merge it before "
                    "planning, since AGENTS.md may be stale\n") if count != "0" else None
    return None


def model_provider(model: str) -> str:
    if model.startswith("claude-"):
        return "anthropic"
    if model.startswith(("gpt-", "codex-")):
        return "openai"
    return "unknown"


def record_model_use(con, cid: int, model: str, effort: str | None, provider: str | None) -> bool:
    """Keep the start record and each subsequent change of model, effort or provider."""
    route = (provider_name(provider) if provider else model_provider(model), model, effort)
    latest = con.execute(
        "SELECT actor, verdict, reason FROM events WHERE change_id = ? AND kind = 'model_use' ORDER BY id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    if latest is not None and tuple(latest)[:2] == route[:2] and (effort is None or latest["reason"] == effort):
        return False
    add_event(con, cid, "model_use", actor=route[0], verdict=route[1], reason=route[2])
    return True


def cmd_model_use(args) -> None:
    con = connect()
    row = resolve_change(con, args)
    recorded = record_model_use(con, row["id"], args.model, args.effort, args.provider)
    con.commit()
    print(f"#{row['id']} model use {'recorded' if recorded else 'already current'}")


def cmd_start(args) -> None:
    con = connect()
    project, info = here(con, args.project)
    if not args.no_sync:  # fresh PRs for the brief (one already open for this work is taken over), and the
        sync(con, [project["name"]], limit=30, report=lambda s: None)  # roadmap's rating for the issue
    issue = (norm_issue(args.issue) or args.issue.strip()) if args.issue else None
    branch = current_branch(info[2]) if info else None
    thread = args.thread or os.environ.get("T3CODE_THREAD_ID")
    model = args.model or os.environ.get("ANTHROPIC_MODEL")
    effort = args.effort or os.environ.get("CLAUDE_EFFORT")
    risk, size = validated(args.risk, RISKS, "--risk"), validated(args.size, SIZES, "--size")
    cid = headline = None
    if not args.new:
        rows = con.execute("SELECT * FROM changes WHERE project = ? AND status NOT IN "
                           "('merged', 'closed', 'abandoned') ORDER BY id DESC", (project["name"],)).fetchall()
        for row in rows:
            same_work = (issue and row["issue"] == issue) or (not issue and branch and row["branch"] == branch)
            same_place = ((thread and row["thread"] == thread) or (branch and row["branch"] == branch)
                          or (issue and row["issue"] == issue and not row["thread"]))
            if not (same_work and same_place):
                continue
            if row["source"] != "github":
                cid, headline = row["id"], f"already open (pass --new for a second change): {change_line(row)}"
                break
            # sync found this PR before anyone started it: the agent takes it over
            adopt = {"source": "agent", "thread": thread or row["thread"], "model": model or row["model"],
                     "effort": effort or row["effort"], "exp_risk": row["exp_risk"] or risk,
                     "exp_size": row["exp_size"] or size, "rating_note": args.rating_note or row["rating_note"],
                     "issue": row["issue"] or issue, "kind": row["kind"] or (args.kind.lower() if args.kind else None)}
            update_change(con, row["id"], **adopt)
            add_event(con, row["id"], "start", actor="dev", note="took over a change that sync found first")
            con.commit()
            cid, headline = row["id"], f"adopted: {change_line(get_change(con, row['id']))}"
            break
    if cid is None:
        ts = iso(now_utc())
        cur = con.execute(
            "INSERT INTO changes(project, issue, title, kind, status, exp_risk, exp_size, rating_note, profile, "
            "model, effort, thread, branch, source, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'planning', ?, ?, ?, ?, ?, ?, ?, ?, 'agent', ?, ?)",
            (project["name"], issue, args.title, args.kind.lower() if args.kind else None, risk, size,
             args.rating_note, project["profile"], model, effort, thread, branch, ts, ts))
        add_event(con, cur.lastrowid, "start", ts, actor="dev",
                  note=f"expected risk {risk or '-'}, size {size or '-'}" + (f"; {args.rating_note}" if args.rating_note else ""))
        con.commit()
        cid, headline = cur.lastrowid, change_line(get_change(con, cur.lastrowid))
    if model:
        record_model_use(con, cid, model, effort, args.provider)
    record_session(con, cid)
    con.commit()
    print(headline)
    if info:
        print(behind_line(info[2]) or "", end="")
    print("\n".join(dev_lines(con.execute("SELECT * FROM v_changes WHERE id = ?", (cid,)).fetchone(), model, effort)))
    notes = notes_file(info[2], cid) if info else None
    if notes:
        exclude_notes(info[2])
        if not notes.exists():
            notes.write_text(f"## {NOTES_HEADING}\n\n", encoding="utf-8")
        print(f"PR text: {notes} (one line under \"{NOTES_HEADING}\" for each question, plan answer, "
              "review verdict and feedback round, written when it happens)")
    if issue and norm_issue(issue) and not args.no_sync:  # one roadmap issue, not a phase (P2)
        block = read_block(info[2]) if info else project_block(con, project["name"]) or {"framework": "none"}
        print(f"Framework: {block['framework']}" + (" (no Framework line in the Agent workflow block)"
                                                     if not block.get("framework_raw") else
                                                     f" (unknown value {block['framework_raw']!r}: read as none; "
                                                     "fix the line)" if block.get("framework_invalid") else ""))
        if block["framework"] == "phases":
            print(github_issue_line(project["repo"], issue))
        elif block["framework"] == "epics":
            try:
                found = issue_for_id(project["repo"], issue, block)
            except GhError as err:
                found = None
                print(f"GitHub issue: lookup failed ({err})")
            else:
                if found is None:
                    print(f"GitHub issue: none for {issue}; under epics an issue exists before its work starts "
                          "(change-ledger issues --new … --yes)")
                else:
                    print("\n".join(epic_lines(found)[0]))
    print(brief_text(con, project["name"]))


def github_issue_line(repo: str, iid: str) -> str:
    try:
        found = find_issue(repo, iid)
    except GhError as err:
        return f"GitHub issue: lookup failed ({err})"
    if found is None:
        return (f"GitHub issue: none titled \"{iid}: …\"; create it: "
                f"change-ledger issues --create {iid} --yes")
    return (f"GitHub issue: #{found['number']} ({found['state'].lower()}); "
            f"the PR body says \"Closes #{found['number']}\"")


def field_updates(con, row, args) -> tuple[dict, list[str], str | None]:
    """The column updates the field flags of `set` and `finish` ask for, the rating changes, and a takeover note."""
    updates = {}
    for flag in ("issue", "title", "summary", "rating_note", "merge_after", "owner_actions", "branch", "model", "effort"):
        value = getattr(args, flag, None)
        if value is not None:
            updates[flag] = value.strip() or None
    if getattr(args, "issue", None):
        updates["issue"] = norm_issue(args.issue) or args.issue.strip()
    if getattr(args, "kind", None):
        updates["kind"] = args.kind.lower()
    took_over = None
    if getattr(args, "pr", None) is not None:
        other = con.execute("SELECT * FROM changes WHERE project = ? AND pr = ? AND id <> ?",
                            (row["project"], args.pr, row["id"])).fetchone()
        if other is not None and other["source"] != "github":
            die(f"PR #{args.pr} already belongs to change #{other['id']}; pass --id {other['id']} to work on it", 2)
        if other is not None:  # sync recorded the PR before this change claimed it: fold that row into this one
            con.execute("UPDATE events SET change_id = ? WHERE change_id = ?", (row["id"], other["id"]))
            con.execute("UPDATE lessons SET change_id = ? WHERE change_id = ?", (row["id"], other["id"]))
            con.execute("DELETE FROM changes WHERE id = ?", (other["id"],))
            for key in (*SYNCED_FIELDS, "status", "conflicted"):
                updates.setdefault(key, other[key])  # a field given in this same call wins
            took_over = f"took over PR #{args.pr} from change #{other['id']}, which sync had recorded"
        updates["pr"] = args.pr
    if getattr(args, "status", None):
        updates["status"] = validated(args.status, STATUSES, "--status")
    rating_changes = []
    for flag, column, allowed in (("risk", "exp_risk", RISKS), ("size", "exp_size", SIZES),
                                  ("seen_risk", "seen_risk", RISKS), ("seen_size", "seen_size", SIZES)):
        value = getattr(args, flag, None)
        if value is None:
            continue
        value = validated(value, allowed, "--" + flag.replace("_", "-"))
        if row[column] != value:
            rating_changes.append(f"{column.replace('_', ' ')} {row[column] or '-'}→{value}")
        updates[column] = value
    return updates, rating_changes, took_over


def apply_updates(con, row, updates: dict, rating_changes: list[str], took_over: str | None, rating_note) -> None:
    if updates:
        update_change(con, row["id"], **updates)
    if took_over:
        add_event(con, row["id"], "note", actor="dev", note=took_over)
    if rating_changes:
        add_event(con, row["id"], "rated", actor="dev",
                  note="; ".join(rating_changes) + (f" ({rating_note})" if rating_note else ""))
    if updates.get("status") == "abandoned":
        add_event(con, row["id"], "note", actor="dev", note="abandoned")


def cmd_set(args) -> None:
    con = connect()
    row = resolve_change(con, args)
    updates, rating_changes, took_over = field_updates(con, row, args)
    if not updates:
        die("nothing to set: pass at least one field (see `change-ledger set --help`)", 2)
    apply_updates(con, row, updates, rating_changes, took_over, args.rating_note)
    con.commit()
    print(change_line(get_change(con, row["id"])))


def event_key(e) -> tuple:
    """What makes two events the same line of the PR text."""
    get = e.__getitem__ if isinstance(e, sqlite3.Row) else e.get
    return tuple(get(k) for k in ("kind", "reason", "actor", "verdict", "round", "note"))


def record_notes(con, row, notes: list[str]) -> None:
    """Bring the events and lessons that came from the PR text in line with its section.

    Only rows marked source = 'pr_text' change: what `log`, `start` and sync wrote stays. A line that was
    already recorded keeps its time and a lesson keeps its number; an emptied section changes nothing.
    """
    events, lessons, unknown = parse_notes(notes)
    blocked = any(e["kind"] == "review" and e.get("verdict") in BLOCKING_VERDICTS for e in events)
    if lessons and not blocked:  # a lesson explains a blocking review round; without one there is nothing to learn
        warn(f"{plural(len(lessons), 'lesson')} not recorded: a lesson line belongs only in a PR with a "
             f"{' or '.join(BLOCKING_VERDICTS)} review round")
        lessons = []
    elif len(lessons) > 1:
        warn(f"only the first lesson recorded: one lesson per PR ({len(lessons) - 1} more listed)")
        lessons = lessons[:1]
    for item in unknown:
        hint = f"; a reviewer verdict is one of {', '.join(REVIEW_VERDICTS)}" if NOTE_REVIEWER.match(item) else ""
        warn(f"not a known line under \"{NOTES_HEADING}\" (formats in issue-cycle{hint}): {short(item, 90)}")
    old = con.execute("SELECT * FROM events WHERE change_id = ? AND source = 'pr_text'", (row["id"],)).fetchall()
    if not events and not lessons:
        kept_lessons = con.execute("SELECT COUNT(*) FROM lessons WHERE change_id = ? AND source = 'pr_text'",
                                   (row["id"],)).fetchone()[0]
        if old or kept_lessons:
            warn(f"\"{NOTES_HEADING}\" lists nothing now: kept the {plural(len(old), 'event')} and "
                 f"{plural(kept_lessons, 'lesson')} recorded before")
        return
    stamps: dict[tuple, list[str]] = {}
    for e in old:
        stamps.setdefault(event_key(e), []).append(e["ts"])
    now = iso(now_utc())
    con.execute("DELETE FROM events WHERE change_id = ? AND source = 'pr_text'", (row["id"],))
    for event in events:
        kept = stamps.get(event_key(event))
        ts = kept.pop(0) if kept else now
        kind = event.pop("kind")
        add_event(con, row["id"], kind, ts=ts, source="pr_text", **event)
    listed = set()
    for target, text in lessons:
        listed.add(text)
        if not con.execute("SELECT 1 FROM lessons WHERE change_id = ? AND text = ?", (row["id"], text)).fetchone():
            con.execute("INSERT INTO lessons(project, change_id, ts, text, target, updated_at, source) "
                        "VALUES (?, ?, ?, ?, ?, ?, 'pr_text')", (row["project"], row["id"], now, text, target, now))
        else:  # the same lesson, maybe pointed at another file
            con.execute("UPDATE lessons SET target = ?, updated_at = ? WHERE change_id = ? AND text = ? "
                        "AND source = 'pr_text' AND COALESCE(target, '') <> COALESCE(?, '')",
                        (target, now, row["id"], text, target))
    for lesson in con.execute("SELECT id, text FROM lessons WHERE change_id = ? AND source = 'pr_text' "
                              "AND state = 'open'", (row["id"],)).fetchall():
        if lesson["text"] not in listed:  # its line was removed or reworded
            con.execute("DELETE FROM lessons WHERE id = ?", (lesson["id"],))


def require_issue_link(con, row, args, text: str | None, origin: str | None) -> None:
    """Exit before anything is recorded when the change's roadmap issue has a GitHub issue and the PR text
    neither closes nor refs it. When the issue cannot be confirmed (no lookup under --no-sync, or the lookup
    failed), fail too: --no-issue-link "<why>" is the one way past, for a PR that deliberately links nothing."""
    iid = row["issue"]
    if not iid or not norm_issue(iid) or row["status"] == "merged":  # no issue, a phase (P2), or settled
        return
    if args.no_issue_link is not None:
        if not args.no_issue_link.strip():
            die("--no-issue-link needs the reason this PR links no issue", 2)
        print(f"issue link not checked for {iid}: {args.no_issue_link.strip()}")
        return
    escape = f"or pass --no-issue-link \"<why>\" for a PR that deliberately links no issue"
    block = project_block(con, row["project"], offline=args.no_sync)
    if block and block["framework"] == "none":  # no issue rules in this project
        return
    if args.no_sync:
        die(f"cannot confirm the GitHub issue for {iid} under --no-sync: run finish without it, {escape}")
    repo = con.execute("SELECT repo FROM projects WHERE name = ?", (row["project"],)).fetchone()["repo"]
    if block is None:
        die(f"cannot read the project's Agent workflow block for {iid}: run finish in its checkout, {escape}")
    if block["framework"] == "epics":
        require_epic_links(repo, iid, block, text, origin, escape)
        return
    try:
        found = find_issue(repo, iid)
    except GhError as err:
        die(f"GitHub issue for {iid}: lookup failed ({err}): run finish again, {escape}")
    if found and not re.search(LINKING.format(n=found["number"]), text or "", re.I):
        die(f"{origin or 'the PR text'} has no \"Closes #{found['number']}\" for {iid}: add it so the merge "
            f"closes the issue (\"Refs #{found['number']}\" when the PR does not finish it), {escape}; "
            "nothing was recorded")


def require_epic_links(repo: str, iid: str, block: dict, text: str | None, origin: str | None, escape: str) -> None:
    """Under epics the PR closes its issue and names its epic: "Part of #E", or "Closes #E" when the issue is
    the epic's last open sub-issue (that PR closes the epic too)."""
    try:
        found = issue_for_id(repo, iid, block)
    except GhError as err:
        die(f"GitHub issue for {iid}: lookup failed ({err}): run finish again, {escape}")
    if found is None:
        return
    where, n = origin or "the PR text", found["number"]
    closes = re.search(CLOSING.format(n=n), text or "", re.I)
    if not re.search(LINKING.format(n=n), text or "", re.I):
        die(f"{where} has no \"Closes #{n}\" for {iid}: add it so the merge closes the issue (\"Refs #{n}\" when "
            f"the PR does not finish it), {escape}; nothing was recorded")
    _, epic, last = epic_lines(found)
    if not epic:
        return
    closes_epic = re.search(CLOSING.format(n=epic), text or "", re.I)
    if last and closes and not closes_epic:
        die(f"{where}: #{n} is the last open sub-issue of epic #{epic}, so the PR says \"Closes #{epic}\" as well; "
            f"{escape}; nothing was recorded")
    if not (closes_epic or re.search(PART_OF.format(n=epic), text or "", re.I)):
        die(f"{where} has no \"Part of #{epic}\" for {iid}'s epic: add it so the PR shows on the epic, {escape}; "
            "nothing was recorded")


def merge_blockers(con, r: dict) -> list[str]:
    """Why the PR is not ready for Filipe to merge: a check that is red, cancelled or running, or a conflict."""
    out = []
    if r["ci"] == "fail":
        last = con.execute("SELECT note FROM events WHERE change_id = ? AND kind = 'ci' AND verdict = 'fail' "
                           "ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
        out.append("CI fail" + (f" ({last['note']})" if last and last["note"] else ""))
    elif r["ci"] == "pending":
        out.append("CI pending")
    if r["mergeable"] == "CONFLICTING":
        out.append("conflicts with base")
    return out


def cmd_finish(args) -> None:
    """Record what the work went through, from the PR text, then show the PR's CI and conflicts."""
    con = connect()
    row = resolve_change(con, args)
    path = Path(args.body).expanduser() if args.body else notes_file(Path.cwd(), row["id"])
    if args.body and not path.is_file():
        die(f"{path}: no such file", 2)
    text = origin = None
    if path and path.is_file():
        text, origin = path.read_text(encoding="utf-8", errors="replace"), str(path)
    elif row["pr"]:  # the file went with its worktree, or finish runs in another checkout: read the PR itself
        repo = con.execute("SELECT repo FROM projects WHERE name = ?", (row["project"],)).fetchone()["repo"]
        try:
            text, origin = gh(["api", f"repos/{repo}/pulls/{row['pr']}", "--jq", ".body"]), f"PR #{row['pr']} on GitHub"
        except GhError as err:
            warn(f"PR #{row['pr']}: {err}")
    require_issue_link(con, row, args, text, origin)
    notes = md_section(text, NOTES_HEADING) if text else None
    updates, rating_changes, took_over = field_updates(con, row, args)
    if "summary" not in updates and not row["summary"] and text:
        summary = first_paragraph(md_section(text, "What changed") or md_section(text, "Summary") or [])
        if summary:
            updates["summary"] = summary
        else:
            warn(f"{origin} has no \"## What changed\" paragraph: no summary recorded; add one, or pass --summary")
    apply_updates(con, row, updates, rating_changes, took_over, args.rating_note)
    record_session(con, row["id"])
    if notes is not None:
        record_notes(con, row, notes)
    elif text:
        warn(f"{origin} has no \"{NOTES_HEADING}\" section: no questions, plan rounds or reviews recorded")
    elif not row["pr"]:  # with a PR, the failed read of its description was reported above
        warn(f"no PR text: no file at {path or '(not a git checkout)'} and no PR on record yet; pass --body <file>")
    con.commit()
    if not args.no_sync:
        sync(con, [row["project"]], limit=30, roadmaps=False, report=lambda s: None)
    r = dict(con.execute("SELECT * FROM v_changes WHERE id = ?", (row["id"],)).fetchone())
    if notes is not None and not r["plan_rounds"] and r["risk_expected"] and r["size_expected"]:
        info = checkout_info(Path.cwd())
        rule = read_plan_stops(info[2]) if info and info[0] == row["project"] else None
        if plan_stops(r["risk_expected"], r["size_expected"], rule):
            why = ("the project's \"Plan stops\" line" if rule else
                   "workflow.md's default (above Sm + Lo; this checkout states no \"Plan stops\" rule)")
            warn(f"rated {r['risk_expected']}/{r['size_expected']}, so the plan went to Filipe under {why}: "
                 f"add its \"- plan approved: …\" line under \"{NOTES_HEADING}\" and run finish again")
    reasons = ", ".join(f"{k} {r['asks_' + k]}" for k in ASK_REASONS if r["asks_" + k])
    print(change_line(get_change(con, row["id"])))
    print(f"recorded: {plural(r['asks'], 'question')}" + (f" ({reasons})" if reasons else "")
          + f", {plural(r['plan_rounds'], 'plan round')}, {plural(r['review_rounds'], 'review')}"
          f" ({r['review_blocks']} blocking), {plural(r['feedback_rounds'], 'feedback round')}")
    if r["pr"]:
        print("  " + pr_line(r))
        blockers = merge_blockers(con, r) if r["status"] not in ("merged", "closed") else []
        if blockers:
            print(f"  not ready to merge: {'; '.join(blockers)}. Fix it or wait; do not ask Filipe to merge "
                  "until every check is green (list each check's state in the handoff)")
    else:
        print(f"  no PR on GitHub for branch {r['branch'] or '(none)'} yet: open it, then run finish again")


def cmd_log(args) -> None:
    kind = args.kind
    if kind == "ask" and args.reason not in ASK_REASONS:
        die("ask needs --reason " + "|".join(ASK_REASONS), 2)
    if kind == "review" and not (args.actor and args.verdict):
        die("review needs --actor <reviewer> and --verdict <verdict>", 2)
    if kind == "checks" and (args.verdict or "").lower() not in ("pass", "fail"):
        die("checks needs --verdict pass or fail", 2)
    if kind in ("ask", "feedback", "rejected") and not args.note:
        die(f"{kind} needs a note: what was asked or requested", 2)
    con = connect()
    row = resolve_change(con, args)
    verdict = args.verdict.upper() if args.verdict else None
    note = args.note
    if kind == "checks":
        verdict = verdict.lower()
    elif kind == "review":
        verdict, note = review_verdict(verdict, note)
        if verdict not in REVIEW_VERDICTS:
            warn(f"review verdict {verdict!r} is not one of {', '.join(REVIEW_VERDICTS)}; recorded as written")
    round_no = None
    if kind == "plan":
        round_no = con.execute("SELECT COUNT(*) FROM events WHERE change_id = ? AND kind = 'plan'",
                               (row["id"],)).fetchone()[0] + 1
    elif kind == "review":
        round_no = con.execute("SELECT COUNT(*) FROM events WHERE change_id = ? AND kind = 'review' AND actor = ?",
                               (row["id"], args.actor)).fetchone()[0] + 1
    actor = args.actor or ("filipe" if kind in ("approved", "rejected", "answer", "feedback") else "dev")
    add_event(con, row["id"], kind, reason=args.reason if kind == "ask" else None, actor=actor,
              verdict=verdict, round=round_no, note=note)
    if kind in STATUS_AFTER and row["status"] in ("planning", "awaiting_approval", "in_progress"):
        update_change(con, row["id"], status=STATUS_AFTER[kind])
    con.commit()
    row = get_change(con, row["id"])
    extra = f" ({args.reason})" if kind == "ask" else f" round {round_no}" if round_no else ""
    waiting = len([a for a in open_asks(con, row["project"]) if a["change_id"] == row["id"]])
    print(f"#{row['id']} {kind}{extra} logged · status {row['status']}"
          + (f" · {waiting} open question{'s' if waiting != 1 else ''}" if waiting else ""))


def cmd_lesson(args) -> None:
    con = connect()
    ts = iso(now_utc())
    if args.applied or args.drop:
        lid = args.applied or args.drop
        if not con.execute("SELECT 1 FROM lessons WHERE id = ?", (lid,)).fetchone():
            die(f"no lesson L{lid}", 2)
        state = "applied" if args.applied else "dropped"
        con.execute("UPDATE lessons SET state = ?, applied_in = COALESCE(?, applied_in), updated_at = ? WHERE id = ?",
                    (state, args.where, ts, lid))
        con.commit()
        print(f"L{lid} {state}" + (f" in {args.where}" if args.where else ""))
        return
    if args.list or not args.text:
        query, params = "SELECT * FROM lessons WHERE 1 = 1", []
        if args.project:
            query += " AND project = ?"
            params.append(args.project)
        if not args.all:
            query += " AND state = 'open'"
        rows = con.execute(query + " ORDER BY id DESC", params).fetchall()
        if not rows:
            print("no lessons" + ("" if args.all else " open"))
            return
        print(md_table(["Lesson", "Project", "Change", "Target", "State", "Text"],
                       [[f"L{r['id']}", r["project"], f"#{r['change_id']}" if r["change_id"] else "-",
                         r["target"] or "-", r["state"] + (f" ({r['applied_in']})" if r["applied_in"] else ""),
                         r["text"]] for r in rows]))
        return
    if args.id:
        change = get_change(con, args.id) or die(f"no change #{args.id}", 2)
        project = change["project"]
    else:
        proj, info = here(con, args.project)
        project = proj["name"]
        change, _ = find_current(con, proj, info)  # None: the lesson belongs to the project alone
    cur = con.execute("INSERT INTO lessons(project, change_id, ts, text, target, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                      (project, change["id"] if change else None, ts, args.text.strip(), args.target, ts))
    con.commit()
    print(f"L{cur.lastrowid} open · {project}" + (f" #{change['id']}" if change else "")
          + (f" · target {args.target}" if args.target else ""))


def object_json(value) -> dict:
    try:
        obj = json.loads(value or "{}")
    except (ValueError, TypeError):
        return {}
    return obj if isinstance(obj, dict) else {}


def provider_name(provider: str) -> str:
    return {"claudeAgent": "anthropic", "claude": "anthropic", "codex": "openai"}.get(provider, provider)


def selection_effort(selection) -> str | None:
    if not isinstance(selection, dict):
        return None
    options = selection.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and option.get("id") in {"effort", "reasoningEffort"}:
                return _text(option.get("value"))
    return None


def t3_model_rows():
    path = t3_home() / "userdata" / "statev2.sqlite"
    if not path.is_file():
        return
    try:
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)) as db:
            turns = db.execute("""
                SELECT t.provider_turn_id, t.thread_id, p.payload_json, COALESCE(p.driver, p.provider, p.provider_instance_id),
                       t.started_at, t.payload_json, r.payload_json
                FROM orchestration_v2_projection_provider_turns t
                JOIN orchestration_v2_projection_provider_threads p USING (provider_thread_id)
                LEFT JOIN orchestration_v2_projection_run_attempts a ON a.attempt_id = t.run_attempt_id
                LEFT JOIN orchestration_v2_projection_runs r USING (run_id)
            """)
            for record, thread, provider_payload, provider, stamp, payload, run in turns:
                native = object_json(provider_payload).get("nativeThreadRef")
                session = _text(native.get("nativeId")) if isinstance(native, dict) else None
                turn = object_json(payload)
                usage = turn.get("turnTokenUsage")
                models = usage.get("models") if isinstance(usage, dict) else None
                observed = {x for x in models if _text(x)} if isinstance(models, list) else set()
                if not observed and _text(turn.get("model")):
                    observed.add(turn["model"])
                effort = selection_effort(object_json(run).get("modelSelection")) if len(observed) == 1 else None
                for model in sorted(observed):
                    yield ("t3-turn", record, thread, session, provider_name(provider or "unknown"),
                           model, effort, stamp)
            native = db.execute("""
                SELECT subagent_id, thread_id, COALESCE(driver, provider, provider_instance_id), started_at, payload_json
                FROM orchestration_v2_projection_subagents
                WHERE origin = 'provider_native' AND started_at IS NOT NULL
            """)
            for record, thread, provider, stamp, payload in native:
                subagent = object_json(payload)
                if model := _text(subagent.get("model")):
                    yield ("t3-subagent", record, thread, None, provider_name(provider or "unknown"),
                           model, selection_effort(subagent.get("modelSelection")), stamp)
    except sqlite3.Error:
        warn("could not read T3 model metadata from the installed state schema")


def codex_model_rows():
    root = Path(os.environ.get("CHANGE_LEDGER_CODEX") or os.environ.get("CODEX_HOME")
                or Path.home() / ".codex").expanduser()
    paths = list((root / "sessions").rglob("*.jsonl")) + list((root / "archived_sessions").glob("*.jsonl"))
    for path in paths:
        session = None
        provider = None
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    entry = object_json(line)
                    payload = entry.get("payload")
                    if not isinstance(payload, dict):
                        continue
                    if entry.get("type") == "session_meta":
                        session = _text(payload.get("id"))
                        provider = _text(payload.get("model_provider"))
                    elif entry.get("type") == "turn_context" and session and provider:
                        model, turn = _text(payload.get("model")), _text(payload.get("turn_id"))
                        if model and turn:
                            yield ("codex-session", turn, session, session, provider_name(provider),
                                   model, _text(payload.get("effort")), _text(entry.get("timestamp")))
        except OSError:
            continue


def sync_thread_models(con) -> None:
    records = [*t3_model_rows(), *codex_model_rows()]
    con.executemany("""INSERT INTO thread_models VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source, record_id, provider, model) DO UPDATE SET
        requested_effort = COALESCE(excluded.requested_effort, thread_models.requested_effort),
        session_id = COALESCE(excluded.session_id, thread_models.session_id)""",
        records)
    con.commit()


def thread_model_rows(con):
    """Register across all threads. Reuse the existing Claude transcript catalogue."""
    return con.execute("""
        SELECT t.thread_id, t.provider, t.model, t.requested_effort, t.observed_at, t.source
          FROM thread_models t
         WHERE t.source != 'codex-session' OR NOT EXISTS (
             SELECT 1 FROM thread_models p WHERE p.source = 't3-turn'
             AND p.session_id = t.session_id AND p.provider = t.provider AND p.model = t.model)
        UNION ALL
        SELECT u.session_id, 'anthropic', m.value, NULL, MAX(u.last_ts), 'claude-transcript'
          FROM token_usage u, json_each(u.models) m
         WHERE NOT EXISTS (
             SELECT 1 FROM thread_models p WHERE p.source = 't3-turn'
             AND p.session_id = u.session_id AND p.provider = 'anthropic' AND p.model = m.value)
         GROUP BY u.session_id, m.value
    """)


def cmd_thread_models(args) -> None:
    con = connect()
    rows = [row for row in thread_model_rows(con) if not args.thread or row["thread_id"] == args.thread]
    rows.sort(key=lambda row: (row["observed_at"] or "", row["thread_id"]), reverse=True)
    print(md_table(["Thread or session", "Provider", "Model", "Requested effort", "Source"],
                   [[row["thread_id"], row["provider"], row["model"], row["requested_effort"] or "-",
                     row["source"]] for row in rows[:args.limit]]))


def cmd_sync(args) -> None:
    con = connect()
    names = [args.project] if args.project else None
    if not sync(con, names, limit=args.limit, roadmaps=not args.no_roadmaps,
                report=(lambda s: None) if args.quiet else print, tokens=not args.no_tokens):
        raise SystemExit(1)


def pr_line(row: dict) -> str:
    bits = [f"PR #{row['pr']}" + (f" {row['issue']}" if row["issue"] else ""), short(row["title"], 60),
            f"open {fmt_age(row['opened_at'])}"]
    if row["ci"] and row["ci"] != "none":
        bits.append(f"CI {row['ci']}")
    if row["mergeable"] == "CONFLICTING":
        bits.append("CONFLICTS with base")
    if hours_since(row["opened_at"]) > STALE_HOURS:
        bits.append("stale")
    if row["merge_after"]:
        bits.append(f"merge after {row['merge_after']}")
    if row["owner_actions"]:
        bits.append(f"at merge: {' '.join(row['owner_actions'].split())}")  # in full: it is Filipe's to-do
    paths = hot_paths(row["paths"])
    if paths:
        bits.append("edits " + ", ".join(paths))
    return " · ".join(bits)


def brief_text(con, name: str) -> str:
    """Start-of-work context: open PRs and the files they edit, work in progress, open lessons, recent rates."""
    project = con.execute("SELECT * FROM projects WHERE name = ?", (name,)).fetchone()
    rows = load_rows(con, project=name)
    out = [f"{name} · profile {project['profile'] or 'unset (AGENTS.md has no Agent workflow block)'}"
           f" · synced {fmt_age(project['synced_at']) + ' ago' if project['synced_at'] else 'never'}"]
    open_prs = [r for r in rows if r["status"] == "pr_open"]
    if open_prs:
        out.append("Open PRs:")
        out += ["  " + pr_line(r) for r in open_prs]
    else:
        out.append("Open PRs: none")
    active = [r for r in rows if r["status"] in ("planning", "awaiting_approval", "in_progress")]
    if active:
        out.append("In progress:")
        for r in active[:6]:
            line = f"  #{r['id']}{' ' + r['issue'] if r['issue'] else ''} {short(r['title'], 50)}"
            if r["pr"]:  # a synced PR in progress is a draft; its files can conflict like an open PR's
                line += f" · draft PR #{r['pr']}" if r["pr_url"] else f" · PR #{r['pr']}, not synced yet"
                paths = hot_paths(r["paths"])
                line += f" · edits {', '.join(paths)}" if paths else ""
            else:
                line += f" ({r['branch']})" if r["branch"] else ""
                if hours_since(r["updated_at"]) > IDLE_HOURS:  # a thread that stopped before its PR
                    line += f" · idle {fmt_age(r['updated_at'])}"
            out.append(line)
    lessons = con.execute("SELECT * FROM lessons WHERE project = ? AND state = 'open' ORDER BY id DESC",
                          (name,)).fetchall()
    if lessons:
        out.append("Open lessons (check the plan against them):")
        out += [f"  L{lesson['id']} [{lesson['target'] or 'no target'}] {short(lesson['text'], 120)}"
                for lesson in lessons[:4]]
        if len(lessons) > 4:
            out.append(f"  … {len(lessons) - 4} more: change-ledger lesson --list --project {name}")
    recent = summarize(load_rows(con, project=name, since=iso(now_utc() - timedelta(days=30))), [])
    out.append(f"Last 30 days: {recent['merged']} merged, {recent['clean']} clean"
               f" · {fmt_num(recent['asks_per_change'])} questions per change")
    return "\n".join(out)


def cmd_brief(args) -> None:
    con = connect()
    project, _ = here(con, args.project)
    if not args.no_sync:
        sync(con, [project["name"]], limit=30, roadmaps=False, report=lambda s: None)
    print(brief_text(con, project["name"]))


def cmd_roadmap(args) -> None:
    con = connect()
    project, info = here(con, args.project)
    path, rel = checkout_roadmap(info)
    block = read_block(info[2])
    aliases = legacy_aliases(info[2], block["prefix"]) if block["framework"] == "epics" else {}
    sync(con, [project["name"]], limit=30, roadmaps=False, report=lambda s: None)  # merges since start count
    current, _ = find_current(con, project, info)  # the milestone-close PR's own change counts before its merge
    ledger = {issue: rec for (proj, issue), rec in
              ledger_ratings(con, project["name"], aliases, current["id"] if current else None).items()}
    text, changed, differ = roadmap_updates(path.read_text(), ledger)
    if differ:
        print("Filled in the roadmap and different in the ledger (left as is; fix by hand if the roadmap is wrong):\n")
        print(md_table(["Issue", "Rating", "Roadmap", "Ledger"],
                       [[iid, f.capitalize(), old, new] for iid, f, old, new in differ]) + "\n")
    if not changed:
        print(f"{rel} has no empty rating half the ledger can fill")
        return
    print(md_table(["Issue", "Rating", "Roadmap", "Filled"],
                   [[iid, f.capitalize(), old, new] for iid, f, old, new in changed]))
    if args.write:
        path.write_text(text)
        print(f"\nwrote {len(changed)} cells to {rel}")
    else:
        print("\nrun again with --write to update the file")


LIST_HEADERS = ["Change", "Project", "Issue", "Title", "Outcome", "Expected/Seen Risk", "Expected/Seen Size",
                "Code lines", "PR", "CI", "Questions", "Rework commits", "Opened", "To merge"]


def list_row(r: dict) -> list:
    return [f"#{r['id']}", r["project"], r["issue"] or "-", short(r["title"], 50), r["outcome"],
            r["risk"], r["size"], r["code_lines"] if r["code_lines"] is not None else "-",
            f"#{r['pr']}" if r["pr"] else "-", r["ci"] or "-", r["asks"],
            r["commits_after_open"] if r["commits_after_open"] is not None else "-",
            fmt_local(r["opened_at"] or r["created_at"])[:10], fmt_hours(r["hours_to_merge"])]


def cmd_list(args) -> None:
    con = connect()
    if args.sync:
        sync(con, [args.project] if args.project else None, report=lambda s: None)
    rows = load_rows(con, args.project, parse_since(args.since))
    if args.status:
        rows = [r for r in rows if r["status"] == args.status or r["outcome"] == args.status]
    if not args.bots:
        rows = [r for r in rows if not r["bot"]]
    rows = rows[: args.limit]
    if not rows:
        print("no changes match")
        return
    print(md_table(LIST_HEADERS, [list_row(r) for r in rows]))


def cmd_show(args) -> None:
    con = connect()
    row = con.execute("SELECT * FROM v_changes WHERE id = ?", (args.change,)).fetchone()
    if not row:
        die(f"no change #{args.change}", 2)
    r = dict(row)
    fields = [
        ("Project", r["project"]), ("Issue", r["issue"] + (f" ({r['issue_title']})" if r["issue_title"] else "") if r["issue"] else "-"),
        ("Title", r["title"]), ("Kind", r["kind"]), ("Summary", r["summary"]),
        ("Status", f"{r['status']} ({r['outcome']})"),
        ("Expected/Seen Risk", r["risk"] + (f" (from {r['rating_from']})" if r["rating_from"] else "")),
        ("Expected/Seen Size", r["size"] + (f", measured {r['measured_size']}" if r["measured_size"] else "")),
        ("Rating note", r["rating_note"]),
        ("Lines added", f"code {r['code_lines']}, docs {r['doc_lines']} (+{r['additions']}/-{r['deletions']} in {r['files']} files)"
         if r["additions"] is not None else None),
        ("PR", f"#{r['pr']} {r['pr_url']}" if r["pr"] else None), ("Branch", r["branch"]),
        ("CI", r["ci"]),
        ("Mergeable", (r["mergeable"] or "?") + (" (conflicted before)" if r["conflicted"] else "")
         if r["status"] == "pr_open" else "had conflicts" if r["conflicted"] else None),
        ("Rework", f"{plural(r['commits_after_open'], 'commit')} after the PR opened, "
                   f"{plural(r['feedback_rounds'], 'feedback round')}" if r["commits_after_open"] is not None else None),
        ("Questions", f"{r['asks']} (decision {r['asks_decision']}, context {r['asks_context']}, access {r['asks_access']}, "
                      f"correction {r['asks_correction']}, blocked {r['asks_blocked']})"),
        ("Plan", f"{plural(r['plan_rounds'], 'round')}, {r['plan_rejections']} rejected"),
        ("Reviews", f"{plural(r['review_rounds'], 'round')}, {r['review_blocks']} blocking"),
        ("Tokens", token_line(con, r)),
        ("Merge after", r["merge_after"]), ("At merge", r["owner_actions"]),
        ("Dev", " · ".join(x for x in (r["model"], r["effort"] and f"effort {r['effort']}", r["thread"] and f"thread {r['thread']}") if x) or None),
        ("Opened", fmt_local(r["opened_at"])), ("Merged", fmt_local(r["merged_at"])),
        ("Time to merge", fmt_hours(r["hours_to_merge"])),
    ]
    print(md_table([f"Change #{r['id']}", "Detail"], [[k, v] for k, v in fields if v not in (None, "", "-") or k in ("Summary",)]))
    events = con.execute("SELECT * FROM events WHERE change_id = ? ORDER BY ts, id", (r["id"],)).fetchall()
    if events:
        print()
        print(md_table(["When", "Event", "Who", "Detail"],
                       [[fmt_local(e["ts"]), e["kind"] + (f" ({e['reason']})" if e["reason"] else "")
                         + (f" r{e['round']}" if e["round"] else ""), e["actor"] or "-",
                         " ".join(x for x in (e["verdict"], e["note"]) if x)] for e in events]))
    lessons = con.execute("SELECT * FROM lessons WHERE change_id = ?", (r["id"],)).fetchall()
    if lessons:
        print()
        print(md_table(["Lesson", "Target", "State", "Text"],
                       [[f"L{x['id']}", x["target"] or "-", x["state"], x["text"]] for x in lessons]))


def token_line(con, r: dict) -> str:
    if not r["tokens"]:
        return "none recorded (no transcript matched this change)"
    models = sorted({m for row in con.execute("SELECT models FROM token_usage WHERE change_id = ? AND calls > 0",
                                              (r["id"],)) for m in json_list(row["models"])})
    share = r["token_subagent_share"] or 0
    return (f"{fmt_tokens(r['tokens'])} (output {fmt_tokens(r['tokens_output'])}, cache read "
            f"{fmt_tokens(r['tokens_cache_read'])}, cache write {fmt_tokens(r['tokens_cache_write'])}, fresh input "
            f"{fmt_tokens(r['tokens_input'])}) · {plural(r['token_calls'], 'call')} · largest context "
            f"{fmt_tokens(r['token_max_context'])} · subagents {share:.0%} · "
            f"{plural(r['token_session_count'], 'session')}" + (f" · {', '.join(models)}" if models else ""))


REVIEW_BUCKETS = (("0", 0, 0), ("1", 1, 1), ("2-3", 2, 3), ("4+", 4, None))
OUTCOME_ORDER = ("clean", "rework", "open", "in_progress", "dropped")


def token_rows(rows: list[dict]) -> list[list]:
    """The stats table of tokens per change, by expected rating, by outcome and by review rounds."""
    data = [r for r in rows if not r["bot"] and r["tokens"]]

    def line(by: str, group: str, members: list[dict]) -> list:
        return [by, group, len(members), fmt_tokens(statistics.median(r["tokens"] for r in members)),
                fmt_tokens(statistics.median(r["tokens_output"] for r in members)),
                f"{statistics.median(r['token_subagent_share'] or 0 for r in members):.0%}",
                fmt_tokens(sum(r["tokens"] for r in members))]

    out = []
    ratings = sorted({(r["risk_expected"] or "-", r["size_expected"] or "-") for r in data},
                     key=lambda k: (RISKS.index(k[0]) if k[0] in RISKS else 9, SIZES.index(k[1]) if k[1] in SIZES else 9))
    for risk, size in ratings:
        out.append(line("Expected rating", f"{risk}/{size}", [r for r in data if (r["risk_expected"] or "-", r["size_expected"] or "-") == (risk, size)]))
    for outcome in OUTCOME_ORDER:
        members = [r for r in data if r["outcome"] == outcome]
        if members:
            out.append(line("Outcome", outcome, members))
    for name, low, high in REVIEW_BUCKETS:
        members = [r for r in data if r["review_rounds"] >= low and (high is None or r["review_rounds"] <= high)]
        if members:
            out.append(line("Review rounds", name, members))
    if data:
        out.append(line("All", "changes with token data", data))
    return out


def print_tokens(con, project: str | None, since: str | None, rows: list[dict]) -> int:
    """The stats Tokens section; returns how many agent changes with a PR have no token data."""
    print("\n### Tokens per change\n")
    table = token_rows(rows)
    if table:
        print(md_table(["Tokens by", "Group", "Changes", "Median tokens", "Median output", "Median subagent share",
                        "Total tokens"], table))
    else:
        print("No token data yet: `change-ledger sync` reads it from Claude Code's transcripts.")
    query, params = ("SELECT u.*, c.title FROM token_usage u LEFT JOIN changes c ON c.id = u.change_id "
                     "WHERE u.project IS NOT NULL AND u.calls > 0"), []
    if project:
        query += " AND u.project = ?"
        params.append(project)
    if since:
        query += " AND u.last_ts >= ?"
        params.append(since)
    slices = [dict(x) for x in con.execute(query, params)]
    total = lambda x: sum(x[c] for c in TOKEN_COLUMNS)  # noqa: E731
    sessions: dict[str, dict] = {}
    for x in slices:
        s = sessions.setdefault(x["session_id"], {"tokens": 0, "projects": set(), "changes": {}})
        s["tokens"] += total(x)
        s["projects"].add(x["project"])
        if x["change_id"]:
            s["changes"][x["change_id"]] = x["title"]
    big = sorted(((sid, s) for sid, s in sessions.items() if s["tokens"] > TOKEN_FLAG), key=lambda kv: -kv[1]["tokens"])
    if big:
        print(f"\nSessions over {fmt_tokens(TOKEN_FLAG)} tokens:\n")
        print("\n".join(f"- {sid[:8]} · {', '.join(sorted(s['projects']))} · "
                        + ("; ".join(f"change #{k} {short(v, 50)}" for k, v in sorted(s["changes"].items()))
                           or "unattributed") + f" · {fmt_tokens(s['tokens'])}" for sid, s in big))
    loose = {}
    for x in slices:
        if x["change_id"] is None:
            n, t = loose.get(x["project"], (set(), 0))
            loose[x["project"]] = (n | {x["session_id"]}, t + total(x))
    if loose:
        print("\nUnattributed (sessions matched to no change, such as design or exploration work):\n")
        print(md_table(["Project", "Sessions", "Tokens"], [[k, len(n), fmt_tokens(t)] for k, (n, t) in sorted(loose.items())]))
    return sum(1 for r in rows if r["source"] == "agent" and not r["bot"] and r["pr"] and not r["tokens"])


def print_model_stats(con, rows: list[dict]) -> None:
    routes = {}
    for event in con.execute("SELECT change_id, actor, verdict FROM events WHERE kind = 'model_use'"):
        routes.setdefault(event["change_id"], set()).add((event["actor"], event["verdict"]))

    for usage in con.execute("SELECT change_id, models FROM token_usage WHERE change_id IS NOT NULL"):
        routes.setdefault(usage["change_id"], set()).update(
            ("anthropic", model) for model in json_list(usage["models"]) if _text(model))
    by_thread = {}
    for change in con.execute("SELECT id, created_at, thread, sessions FROM changes"):
        ids = set(json_list(change["sessions"]))
        if change["thread"]:
            ids.add(change["thread"])
        for key in ids:
            by_thread.setdefault(key, []).append(dict(change))
    for registered in thread_model_rows(con):
        change_id = _latest_before(by_thread.get(registered["thread_id"], []), registered["observed_at"])
        if change_id is not None:
            routes.setdefault(change_id, set()).add((registered["provider"], registered["model"]))
    groups = {}
    for row in rows:
        if row["bot"]:
            continue
        used = set(routes.get(row["id"], ()))
        if row["model"] and all(model != row["model"] for _, model in used):
            used.add((model_provider(row["model"]), row["model"]))
        for route in used:
            groups.setdefault(route, []).append(row)

    if groups:
        print("\n### Outcomes by recorded provider and model (any role)\n")
        print("A change that used multiple models contributes to each model's row. "
              "Compare the ratings and sample sizes before interpreting differences.\n")
        table = []
        for (provider, model), changes in sorted(groups.items()):
            merged = sum(r["status"] == "merged" for r in changes)
            clean = sum(r["outcome"] == "clean" for r in changes)
            high_risk = sum((r["risk_seen"] or r["risk_expected"]) == "Hi" for r in changes)
            table.append([provider, model, len(changes), high_risk, merged, clean, pct(clean, merged)])
        print(md_table(["Provider", "Model", "Changes", "Hi risk", "Merged", "Clean", "Clean rate"], table))


def cmd_stats(args) -> None:
    con = connect()
    if args.sync:
        sync(con, [args.project] if args.project else None, report=lambda s: None)
    since = parse_since(args.since)
    projects = [args.project] if args.project else [p["name"] for p in con.execute(
        "SELECT DISTINCT project AS name FROM changes ORDER BY project")]
    table = []
    for name in projects + ([None] if len(projects) > 1 else []):
        s = summarize(load_rows(con, name, since), load_issues(con, name))
        if name and not s["changes"] and not s["open_prs"]:
            continue
        profile = con.execute("SELECT profile FROM projects WHERE name = ?", (name,)).fetchone() if name else None
        table.append([name or "**All**", (profile[0] if profile else None) or "-", s["changes"], s["merged"],
                      fmt_rate(s["merge_rate"]), fmt_rate(s["clean_rate"]), fmt_hours(s["median_hours"]),
                      fmt_num(s["rework_commits"]), s["asks"], fmt_num(s["asks_per_change"]),
                      s["open_prs"], s["stale"], s["ci_red"], s["ever_conflicted"]])
    scope = f"since {fmt_local(since)[:10]}" if since else "all time"
    print(f"## Change ledger · {args.project or 'all projects'} · {scope}\n")
    print(md_table(["Project", "Profile", "Changes", "Merged", "Merge rate", "Clean merges", "Median to merge",
                    "Rework commits per PR", "Questions", "Questions per change", "Open PRs", "Stale",
                    "CI red", "Ever conflicted"], table))
    total = summarize(load_rows(con, args.project, since), load_issues(con, args.project))
    print("\n### Questions to Filipe, by reason\n")
    reasons = sorted(total["asks_by_reason"].items(), key=lambda kv: -kv[1])
    print(md_table(["Reason", "Questions", "Share", "Meaning"],
                   [[k, v, pct(v, total["asks"]), ASK_REASONS[k]] for k, v in reasons]))
    print("\n### Estimates against the roadmaps (issues with both halves)\n")
    est = [["Size", total["size_est"]], ["Risk", total["risk_est"]]]
    print(md_table(["Rating", "Issues", "Right", "Under-estimated", "Over-estimated"],
                   [[k, e["total"], f"{e['right']} ({pct(e['right'], e['total'])})", e["under"], e["over"]]
                    for k, e in est]))
    print("\n### Clean merges by measured size (code lines)\n")
    print(md_table(["Measured size", "Merged", "Clean", "Clean rate"],
                   [[k, n, c, pct(c, n)] for k, (n, c) in total["clean_by_size"].items()]))
    rows = load_rows(con, args.project, since)
    print_model_stats(con, rows)
    no_tokens = print_tokens(con, args.project, since, rows)
    gaps = []
    if no_tokens:
        gaps.append(f"{no_tokens} agent changes with a PR but no token data (their transcripts were deleted "
                    "before a sync, or no session matched them)")
    if total["no_summary"]:
        gaps.append(f"{total['no_summary']} agent changes with a PR but no summary (`change-ledger finish` was not run)")
    if total["no_seen"]:
        gaps.append(f"{total['no_seen']} merged agent changes without the seen half of both ratings")
    if gaps:
        print("\n### Data gaps\n")
        print("\n".join(f"- {g}" for g in gaps))
    print("\nClean merge: merged with no commit after the PR opened and no feedback round. "
          "Dependabot PRs are left out of the rates. Questions are counted on changes agents started.")


EXPORT_COLUMNS = ["id", "project", "issue", "issue_title", "title", "kind", "summary", "status", "outcome",
                  "risk", "size", "risk_expected", "risk_seen", "size_expected", "size_seen", "rating_from",
                  "rating_note", "measured_size", "code_lines", "doc_lines", "additions", "deletions", "files",
                  "pr", "pr_url", "branch", "author", "ci", "ci_failures", "mergeable", "conflicted",
                  "commits", "commits_after_open", "asks", "asks_decision", "asks_context", "asks_access",
                  "asks_correction", "asks_blocked", "plan_rounds", "plan_rejections", "review_rounds",
                  "review_blocks", "feedback_rounds", "merge_after", "owner_actions", "profile", "model",
                  "effort", "thread", "source", "bot", "created_at", "opened_at", "merged_at", "closed_at",
                  "hours_to_merge", "tokens", "tokens_output", "tokens_cache_read", "tokens_cache_write",
                  "tokens_input", "token_calls", "token_max_context", "token_subagent_share",
                  "token_session_count", "token_max_session"]


def write_export(con, rows: list[dict], args, out) -> None:
    if args.format == "csv":
        writer = csv.writer(out)
        writer.writerow(EXPORT_COLUMNS)
        for r in rows:
            writer.writerow([r[c] for c in EXPORT_COLUMNS])
        return
    ids = [r["id"] for r in rows]
    marks = ",".join("?" * len(ids)) or "NULL"
    data = {
        "changes": [{c: r[c] for c in EXPORT_COLUMNS} for r in rows],
        "events": [dict(e) for e in con.execute(f"SELECT * FROM events WHERE change_id IN ({marks}) ORDER BY id", ids)],
        "lessons": [dict(x) for x in con.execute("SELECT * FROM lessons ORDER BY id")],
        "issues": load_issues(con, args.project),
    }
    json.dump(data, out, indent=2, ensure_ascii=False)
    out.write("\n")


def cmd_export(args) -> None:
    con = connect()
    if args.format == "db":
        if not args.out:
            die("--format db needs --out <path> outside every git repository", 2)
        export_db(con, Path(args.out).expanduser().resolve(), args.force)
        return
    rows = load_rows(con, args.project, parse_since(args.since))
    if not args.out:
        write_export(con, rows, args, sys.stdout)
        return
    with open(args.out, "w", encoding="utf-8", newline="") as out:
        write_export(con, rows, args, out)
    print(f"wrote {len(rows)} changes to {args.out}")


REPORT_COLUMNS = ["id", "project", "issue", "issue_title", "title", "kind", "summary", "status", "outcome",
                  "risk", "size", "risk_expected", "risk_seen", "size_expected", "size_seen", "rating_from",
                  "measured_size", "code_lines", "doc_lines", "pr", "pr_url", "ci", "mergeable", "conflicted",
                  "commits_after_open", "asks", "asks_decision", "asks_context", "asks_access", "asks_correction",
                  "asks_blocked", "plan_rounds", "plan_rejections", "review_rounds", "review_blocks",
                  "feedback_rounds", "merge_after", "owner_actions", "branch", "bot", "source", "model", "effort",
                  "created_at", "opened_at", "merged_at", "hours_to_merge", "tokens", "tokens_output",
                  "token_subagent_share", "token_max_session"]


def report_data(con) -> dict:
    asks = [{"change_id": e["change_id"], "project": e["project"], "issue": e["issue"], "title": e["title"],
             "ts": e["ts"], "reason": e["reason"], "note": e["note"]}
            for e in con.execute("SELECT e.*, c.project, c.issue, c.title FROM events e "
                                 "JOIN changes c ON c.id = e.change_id WHERE e.kind = 'ask' ORDER BY e.ts DESC, e.id")]
    return {
        "generated": iso(now_utc()),
        "db": str(db_path()),
        "stale_hours": STALE_HOURS,
        "token_flag": TOKEN_FLAG,
        "reasons": ASK_REASONS,
        "projects": [dict(p) for p in con.execute("SELECT name, repo, profile, roadmap, synced_at FROM projects ORDER BY name")],
        "changes": [{c: r[c] for c in REPORT_COLUMNS} for r in load_rows(con)],
        "asks": asks,
        "lessons": [dict(x) for x in con.execute("SELECT * FROM lessons ORDER BY id DESC")],
        "issues": load_issues(con),
    }


def cmd_report(args) -> None:
    con = connect()
    if args.sync:
        sync(con, report=lambda s: None)
    template = Path(__file__).resolve().with_name("report.html").read_text(encoding="utf-8")
    payload = json.dumps(report_data(con), ensure_ascii=False)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    if "/*__LEDGER_DATA__*/" not in template:
        die("report.html has no /*__LEDGER_DATA__*/ placeholder", 1)
    out = Path(args.out).expanduser() if args.out else db_path().with_name("report.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(template.replace("/*__LEDGER_DATA__*/", payload), encoding="utf-8")
    print(f"wrote {out}")
    distro = os.environ.get("WSL_DISTRO_NAME")
    full = str(out.resolve())
    drive = re.match(r"^/mnt/([a-z])(/.*)?$", full)
    if drive:
        print(f"open from Windows: {drive.group(1).upper()}:" + (drive.group(2) or "/").replace("/", "\\"))
    elif distro and full.startswith("/"):
        print("open from Windows: \\\\wsl.localhost\\" + distro + full.replace("/", "\\"))


# ---------------------------------------------------------------- argument parsing

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="change-ledger",
        description="Local database of changes per project: summaries, Expected/Seen Risk and Size, "
                    "and what each change cost (questions, plan and review rounds, rework, CI, conflicts).",
        epilog="The current change is found from --id, else the open change on this git branch, "
               "else the open change of this T3 thread (T3CODE_THREAD_ID). Data: " + str(db_path()))
    parser.add_argument("--db", help="database file (default: $CHANGE_LEDGER_DB or ~/.local/share/change-ledger/ledger.db)")
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    def add(name: str, func, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text, description=help_text)
        p.set_defaults(func=func)
        return p

    p = add("start", cmd_start, "record a new change in the current repo; prints its PR text file and the brief")
    p.add_argument("--title", required=True, help="what the change does, or the issue title")
    p.add_argument("--issue", help="roadmap issue ID, e.g. P1-03")
    p.add_argument("--kind", help="feat, fix, docs, chore, refactor, test, ci, content...")
    p.add_argument("--risk", help="expected risk: Lo, Med or Hi")
    p.add_argument("--size", help="expected size: Sm, Md or Lg")
    p.add_argument("--rating-note", help="one line of reasoning for the rating")
    p.add_argument("--model", help="the dev's model id, e.g. claude-opus-5-6")
    p.add_argument("--provider", help="provider for the dev model, inferred for common model IDs")
    p.add_argument("--effort", help="the dev's effort (default: $CLAUDE_EFFORT)")
    p.add_argument("--thread", help="T3 thread id (default: $T3CODE_THREAD_ID)")
    p.add_argument("--project", help="project name, when not running inside its checkout")
    p.add_argument("--new", action="store_true", help="start a second change even if one is open for this work")
    p.add_argument("--no-sync", action="store_true", help="do not refresh this project's PRs first")

    p = add("finish", cmd_finish, "when the PR opens (and after each feedback round): record the PR text's "
            "questions, plan answers, reviews and feedback, the summary and the seen rating; show CI and conflicts")
    p.add_argument("--body", help="the PR text file (default: the one `start` created for this change)")
    p.add_argument("--summary", help="one or two sentences (default: the first paragraph of the PR text's What changed, or Summary)")
    p.add_argument("--risk", help="expected risk, when the roadmap has none or the plan raised it")
    p.add_argument("--size", help="expected size, when the roadmap has none or the plan raised it")
    p.add_argument("--seen-risk", help="seen risk")
    p.add_argument("--seen-size", help="seen size")
    p.add_argument("--rating-note", help="why a rating was set or changed")
    p.add_argument("--merge-after", help="PRs that must merge first, e.g. agent-config#7")
    p.add_argument("--owner-actions", help="what Filipe does at merge: run install.sh, a migration, a setting")
    p.add_argument("--id", type=int, help="change id (default: the current change)")
    p.add_argument("--project")
    p.add_argument("--no-sync", action="store_true", help="do not read the PR from GitHub")
    p.add_argument("--no-issue-link", metavar="WHY",
                   help="the PR deliberately closes and refs no issue (a planning or docs PR): skips the check "
                        "that otherwise fails finish")

    p = add("set", cmd_set, "correct fields of the current change")
    p.add_argument("--id", type=int, help="change id (default: the current change)")
    p.add_argument("--project")
    p.add_argument("--summary", help="one or two sentences: what changed and why")
    p.add_argument("--risk", help="expected risk")
    p.add_argument("--size", help="expected size")
    p.add_argument("--seen-risk", help="seen risk, when the work is done")
    p.add_argument("--seen-size", help="seen size, when the work is done")
    p.add_argument("--rating-note", help="why a rating was set or changed")
    p.add_argument("--merge-after", help="PRs that must merge first, e.g. agent-config#7")
    p.add_argument("--owner-actions", help="what Filipe does before or after the merge")
    p.add_argument("--issue")
    p.add_argument("--title")
    p.add_argument("--kind")
    p.add_argument("--status", help="usually set for you; 'abandoned' drops a change")
    p.add_argument("--branch")
    p.add_argument("--pr", type=int)
    p.add_argument("--model")
    p.add_argument("--effort")

    p = add("log", cmd_log, "append one event to the current change, for corrections (finish records the usual ones)")
    p.add_argument("kind", choices=list(LOG_KINDS), help="; ".join(f"{k}: {v}" for k, v in LOG_KINDS.items()))
    p.add_argument("note", nargs="?", help="what happened, in one line")
    p.add_argument("--reason", choices=list(ASK_REASONS), help="for ask: " + "; ".join(f"{k}: {v}" for k, v in ASK_REASONS.items()))
    p.add_argument("--actor", help="for review: the reviewer (code-reviewer, po-reviewer...)")
    p.add_argument("--verdict", help="for review: PASS, BLOCK, APPROVED, CHANGES NEEDED, NEEDS FILIPE or NEEDS INPUT; for checks: pass or fail")
    p.add_argument("--id", type=int)
    p.add_argument("--project")

    p = add("model-use", cmd_model_use, "record the current provider, model and effort on a change")
    p.add_argument("--model", required=True)
    p.add_argument("--provider", help="provider, inferred for common model IDs")
    p.add_argument("--effort")
    p.add_argument("--id", type=int)
    p.add_argument("--project")

    p = add("lesson", cmd_lesson, "record what would have prevented a question or rework; list or close lessons")
    p.add_argument("text", nargs="?", help="the lesson, in one line")
    p.add_argument("--target", help="where the fix belongs: AGENTS.md, workflow.md, the issue text, a test, CI...")
    p.add_argument("--id", type=int, help="attach to this change (default: the current change, if any)")
    p.add_argument("--project")
    p.add_argument("--list", action="store_true", help="list open lessons")
    p.add_argument("--all", action="store_true", help="with --list: include applied and dropped ones")
    p.add_argument("--applied", type=int, metavar="N", help="mark lesson N applied")
    p.add_argument("--drop", type=int, metavar="N", help="mark lesson N dropped")
    p.add_argument("--in", dest="where", help="with --applied: the PR or commit that applied it")

    p = add("sync", cmd_sync, "read PRs (state, size, CI, conflicts, merge) and roadmap ratings from GitHub, "
            "and token counts from Claude Code's local transcripts")
    p.add_argument("--project", help="one project (default: every known clone)")
    p.add_argument("--limit", type=int, default=100, help="most recent PRs per repo (default 100)")
    p.add_argument("--no-roadmaps", action="store_true", help="skip the roadmap mirror")
    p.add_argument("--no-tokens", action="store_true", help="skip reading Claude Code's local transcripts")
    p.add_argument("--quiet", action="store_true")

    p = add("thread-models", cmd_thread_models, "show model use across local threads and sessions")
    p.add_argument("--thread")
    p.add_argument("--limit", type=int, default=50)

    p = add("brief", cmd_brief, "what `start` prints: open PRs with CI, conflicts and edited files, work in progress, open lessons")
    p.add_argument("--project")
    p.add_argument("--no-sync", action="store_true", help="do not refresh this project's PRs first")

    p = add("roadmap", cmd_roadmap, "the checkout's roadmap against the ledger "
            "(phase start and end): fills empty rating halves from the ledger; --write saves them")
    p.add_argument("--project")
    p.add_argument("--write", action="store_true", help="update the roadmap file in the working tree")

    p = add("issues", cmd_issues, "the checkout's roadmap against the repo's GitHub issues (titled \"<ID>: <title>\"): "
            "a read-only drift report (phases, or the epics checks D1-D16); --create (phases) or --new, "
            "--new-epic, --move (epics) write, each a dry run until --yes")
    p.add_argument("ids", nargs="*", metavar="ID", help="with --create: only these roadmap IDs")
    p.add_argument("--create", action="store_true", help="phases: list the issues to create for rows not done and without one")
    p.add_argument("--yes", action="store_true", help="with --create, --new, --new-epic or --move: make the change")
    p.add_argument("--new", metavar="TITLE", help="epics: a new issue (needs --epic, --type, --risk, --size, --body-file)")
    p.add_argument("--new-epic", metavar="SLUG", help="epics: a new epic issue (needs --title and --definition)")
    p.add_argument("--move", type=int, metavar="N", help="epics: move issue N to --epic, saying --why")
    p.add_argument("--epic", help="epic slug")
    p.add_argument("--type", help=", ".join(TYPES))
    p.add_argument("--risk")
    p.add_argument("--size")
    p.add_argument("--hi", help="Hi areas, comma-separated (with --risk Hi)")
    p.add_argument("--milestone", help="an open milestone; none for later work")
    p.add_argument("--blocked-by", help="issue numbers, comma-separated")
    p.add_argument("--body-file", help="the issue body, with ## Scope and ## Acceptance")
    p.add_argument("--title", help="with --new-epic: the epic's title")
    p.add_argument("--definition", help="with --new-epic: one sentence")
    p.add_argument("--why", help="with --move: the comment saying why")
    p.add_argument("--project")

    p = add("migrate", cmd_migrate, "epics: apply a reviewed migration proposal (claude/frameworks/epics-migration.md) "
            "to the checkout's GitHub repo; a dry run until --yes; never closes an issue or a milestone")
    p.add_argument("--plan", required=True, help="the proposal file, e.g. docs/history/epics-migration.md")
    p.add_argument("--yes", action="store_true", help="make the changes the dry run lists")
    p.add_argument("--show-body", type=int, metavar="N", help="print the body migrate would write for issue N "
                   "(writes nothing)")
    p.add_argument("--project")

    p = add("milestone", cmd_milestone, "epics: a milestone's open and closed issues, a release-notes draft and the "
            "milestone-close checklist")
    p.add_argument("title", nargs="?", help="milestone title (default: the current change's issue's milestone)")
    p.add_argument("--id", type=int, help="change id (default: the current change)")
    p.add_argument("--project")

    p = add("list", cmd_list, "table of recent changes")
    p.add_argument("--project")
    p.add_argument("--status", help="a status or an outcome: open, clean, rework, dropped, in_progress...")
    p.add_argument("--since", help="30d, 12h or a date")
    p.add_argument("--limit", type=int, default=25)
    p.add_argument("--bots", action="store_true", help="include Dependabot PRs")
    p.add_argument("--sync", action="store_true", help="sync first")

    p = add("show", cmd_show, "one change with its events and lessons")
    p.add_argument("change", type=int, help="change id")

    p = add("stats", cmd_stats, "merge rates, rework, questions by reason, estimate accuracy")
    p.add_argument("--project")
    p.add_argument("--since", help="30d, 12h or a date")
    p.add_argument("--sync", action="store_true", help="sync first")

    p = add("report", cmd_report, "write a self-contained HTML dashboard (no network)")
    p.add_argument("--out", help="output file (default: report.html next to the database)")
    p.add_argument("--sync", action="store_true", help="sync every project first")

    p = add("export", cmd_export, "changes as CSV, everything as JSON, or the whole database (--format db) "
            "to a local path outside every git repository")
    p.add_argument("--format", choices=("csv", "json", "db"), default="csv")
    p.add_argument("--force", action="store_true", help="with --format db: overwrite an existing file")
    p.add_argument("--project")
    p.add_argument("--since")
    p.add_argument("--out", help="file to write (default: stdout)")

    p = add("import", cmd_import, "restore a dump written by `export --format db` (local paths only)")
    p.add_argument("path", help="the dump file")
    p.add_argument("--replace", action="store_true", help="swap a ledger that has changes for the dump; "
                   "the current file is kept as a .bak copy beside it")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    # Python 3.10 and 3.11 leave the text of `log ask --reason context "text"` unparsed when it follows
    # an option (3.12 and later fill it in): take one leftover word as that text.
    text_arg = {cmd_log: "note", cmd_lesson: "text"}.get(getattr(args, "func", None))
    if text_arg and len(extra) == 1 and not extra[0].startswith("-") and getattr(args, text_arg) is None:
        setattr(args, text_arg, extra.pop())
    if extra:
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    if args.db:
        os.environ["CHANGE_LEDGER_DB"] = args.db
    try:
        args.func(args)
    except GhError as err:
        die(str(err))
    except sqlite3.DatabaseError as err:  # locked, constraint, corrupt file: a message, not a traceback
        die(f"database error: {err}")
    finally:
        while _CONNECTIONS:
            _CONNECTIONS.pop().close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
