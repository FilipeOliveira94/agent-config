"""Tests for change_ledger.py. No network: `gh` is replaced by a fake.

Run from the repo root: python3 -m unittest discover -s tools/change-ledger -v
"""
import csv
import io
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import mock

import change_ledger as cl

ROADMAP = """# Roadmap

| ID | Title | Depends on | Expected/Seen Risk | Expected/Seen Size | Status | Acceptance |
| --- | --- | --- | --- | --- | --- | --- |
| P1-03 | Account signup | — | Med/Hi | Md/Md | Delivered | Users sign up |
| P1-04 | Password reset | P1-03 | Lo/- | Sm/- | Not started | Reset by email |
| ADR-001 | Not an issue | — | Lo/- | Sm/- | — | — |

## Phase 7

### 7.2 Dependency updates

| Issue 7.2 | Detail |
| --- | --- |
| Status | `verified` |
| Expected/Seen Risk | Med/Med |
| Expected/Seen Size | Sm/Lg |
"""

AGENTS = "## Agent workflow\n\n- **Profile:** reviewed\n- **Language:** English\n- **Framework:** phases\n"


def ts(delta_hours: float) -> str:
    return cl.iso(cl.now_utc() + timedelta(hours=delta_hours))


def node(number, title, branch, state="OPEN", created=-3.0, merged=None, commits=(-3.1,), checks=(),
         mergeable="MERGEABLE", files=(("src/app.py", 120, 10), ("README.md", 30, 0)), bot=False,
         draft=False, first_event=None, last_ready=None, more_files=False, base="main", oid=None,
         head=None):
    """A pull request as the GraphQL query returns it. Times are hours from now. first_event is the
    first draft event on its timeline, e.g. ("ReadyForReviewEvent", -2); last_ready is when it was last
    marked ready; more_files says GitHub has a second page of files (FakeGh.more_files)."""
    events = [{"__typename": first_event[0], "createdAt": ts(first_event[1])}] if first_event else []
    ready = [{"__typename": "ReadyForReviewEvent", "createdAt": ts(last_ready)}] if last_ready is not None else []
    return {
        "number": number, "title": title, "url": f"https://github.com/acme/demo/pull/{number}",
        "state": state, "isDraft": draft, "createdAt": ts(created),
        "mergedAt": ts(merged) if merged is not None else None,
        "closedAt": ts(merged) if merged is not None else None,
        "headRefName": branch, "baseRefName": base, "mergeCommit": {"oid": oid} if oid else None,
        "headRefOid": head,
        "additions": sum(f[1] for f in files), "deletions": sum(f[2] for f in files),
        "changedFiles": len(files), "mergeable": mergeable,
        "author": {"__typename": "Bot" if bot else "User", "login": "dependabot" if bot else "acme"},
        "comments": {"totalCount": 1}, "reviews": {"totalCount": 0},
        "files": {"pageInfo": {"hasNextPage": more_files, "endCursor": "files-2" if more_files else None},
                  "nodes": [{"path": p, "additions": a, "deletions": d} for p, a, d in files]},
        "commits": {"totalCount": len(commits), "nodes": [{"commit": {"authoredDate": ts(c)}} for c in commits]},
        "draftEvents": {"nodes": events},
        "lastReady": {"nodes": ready},
        "last": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": list(checks)}} if checks else None}}]},
    }


def check(name, conclusion, status="COMPLETED"):
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}


class FakeGh:
    """Answers the three GraphQL queries from `prs` (newest first) and file GETs from `files`."""

    def __init__(self):
        self.prs = []
        self.more_files = {}  # PR number -> the files on its second page
        self.bodies = {}  # PR number -> its description on GitHub
        self.files = {"ROADMAP.md": ROADMAP, "AGENTS.md": AGENTS}
        self.on_main = set()  # merge commits that are ancestors of main
        self.issues = []  # GitHub issues: {"number", "title", "state", "labels"}
        self.labels = {"bug"}
        self.visibility = "PUBLIC"
        self.calls = []

    def issue(self, number, title, state="OPEN"):
        self.issues.append({"number": number, "title": title, "state": state, "labels": []})

    def __call__(self, args, timeout=120, retries=1):
        self.calls.append(args)
        if args[:2] == ["api", "graphql"]:
            fields = dict(a.split("=", 1) for a in args[3::2])  # -f/-F key=value pairs
            query = fields["query"]
            if "pullRequests(" in query:  # a page of the newest PRs
                start, size = int(fields.get("after", 0)), int(fields["first"])
                return json.dumps({"data": {"repository": {"pullRequests": {
                    "pageInfo": {"hasNextPage": start + size < len(self.prs), "endCursor": str(start + size)},
                    "nodes": self.prs[start:start + size]}}}})
            if "files(first: 100, after:" in query:  # the next page of one PR's files
                return json.dumps({"data": {"repository": {"pullRequest": {"files": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": self.more_files[int(fields["number"])]}}}}})
            by_number = {pr["number"]: pr for pr in self.prs}  # PRs asked for by number
            wanted = [int(n) for n in re.findall(r"p(\d+): pullRequest\(number: \d+\)", query)]
            body = {"data": {"repository": {f"p{n}": by_number.get(n) for n in wanted}}}
            unknown = [n for n in wanted if n not in by_number]
            if unknown:  # like GitHub: a NOT_FOUND error per unknown number, gh exits 1, the rest still printed
                body["errors"] = [{"type": "NOT_FOUND", "path": ["repository", f"p{n}"]} for n in unknown]
                raise cl.GhError(f"gh: Could not resolve to a PullRequest with the number of {unknown[-1]}.",
                                 json.dumps(body))
            return json.dumps(body)
        if args[0] in ("issue", "label", "repo"):
            return self.github(args)
        if args[:2] == ["api", "repos/acme/demo"]:
            return "main\n"
        if args[0] == "api" and "/compare/main..." in args[1]:
            return ("behind" if args[1].rsplit("...", 1)[1] in self.on_main else "diverged") + "\n"
        if args[0] == "api" and "/pulls/" in args[1]:
            return self.bodies.get(int(args[1].rsplit("/", 1)[1]), "") + "\n"
        if args[0] == "api" and "contents/" in args[-1]:
            path = args[-1].split("contents/", 1)[1]
            if path in self.files:
                return self.files[path]
            raise cl.GhError("gh: Not Found (HTTP 404)")
        raise AssertionError(f"unexpected gh call {args}")

    def github(self, args):
        """gh issue/label/repo subcommands, always against acme/demo."""
        assert (args[2] if args[:2] == ["repo", "view"] else args[args.index("-R") + 1]) == "acme/demo", args
        opts = {}
        for flag, value in zip(args, args[1:]):
            if flag.startswith("--"):
                opts.setdefault(flag, []).append(value)
        if args[:2] == ["issue", "list"]:
            return json.dumps([{"number": i["number"], "title": i["title"], "state": i["state"]} for i in self.issues])
        if args[:2] == ["issue", "create"]:
            number = max([i["number"] for i in self.issues] + [100]) + 1
            self.issues.append({"number": number, "title": opts["--title"][0], "state": "OPEN",
                                "labels": opts.get("--label", []), "body": opts["--body"][0]})
            return f"https://github.com/acme/demo/issues/{number}\n"
        if args[:2] == ["label", "list"]:
            return json.dumps([{"name": n} for n in sorted(self.labels)])
        if args[:2] == ["label", "create"]:
            self.labels.add(args[2])
            return ""
        if args[:2] == ["repo", "view"]:
            return self.visibility + "\n"
        raise AssertionError(f"unexpected gh call {args}")

    def writes(self):
        return [c for c in self.calls if c[:2] in (["issue", "create"], ["label", "create"], ["issue", "close"])]


class Parsing(unittest.TestCase):
    def test_issue_from_title_and_branch(self):
        cases = [
            ("feat(P0-04): Money type", None, "P0-04"),
            ("fix(p3-17): Gold metric grain", None, "P3-17"),
            ("feat(I-01): Astro structure", "feat/i-01-astro-deploy", "I-01"),
            ("fix(lakehouse): replace read tables (P3-11)", None, "P3-11"),
            ("docs: record home page", "docs/7.2-verified", "7.2"),
            ("feat(2.2): portrait", None, "2.2"),
            ("docs(ADR-003): approve", "docs/adr-003", None),
            ("chore(deps-dev): Bump typescript from 6.0.3 to 7.0.2", "dependabot/npm_and_yarn/typescript-7.0.2", None),
            ("docs: agent workflow", "chore/agent-workflow", None),
            ("refactor: runtime", "feat/p3-10-runtime-hardening", "P3-10"),
        ]
        for title, branch, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(cl.issue_of(title, branch), expected)

    def test_kind(self):
        self.assertEqual(cl.kind_of("feat(P1-01): x", None), "feat")
        self.assertEqual(cl.kind_of("ci(deps): Bump actions/checkout", None), "deps")
        self.assertEqual(cl.kind_of("Add logo", "brand/linkedin-v2-logo"), "content")
        self.assertEqual(cl.kind_of("Bump x", "dependabot/npm/x"), "deps")
        self.assertIsNone(cl.kind_of("Update things", "misc/things"))

    def test_classify_path(self):
        self.assertEqual(cl.classify_path("src/app.py"), "code")
        self.assertEqual(cl.classify_path("site/src/content/docs/index.mdx"), "code")
        self.assertEqual(cl.classify_path("README.md"), "doc")
        self.assertEqual(cl.classify_path("docs/architecture/overview.html"), "doc")
        self.assertEqual(cl.classify_path("requirements-dev.txt"), "code")
        for skipped in ("package-lock.json", "uv.lock", "dist/app.js", "web/node_modules/x/y.js",
                        "site/src/assets/fonts/urbanist.woff2", "brand/logo.svg", "app.min.js"):
            self.assertEqual(cl.classify_path(skipped), "skip", skipped)

    def test_ci_state(self):
        self.assertEqual(cl.ci_state([]), ("none", None))
        self.assertEqual(cl.ci_state([check("lint", "SUCCESS"), check("e2e", "SKIPPED")]), ("pass", None))
        self.assertEqual(cl.ci_state([check("lint", "SUCCESS"), check("tests", "", "IN_PROGRESS")]), ("pending", None))
        self.assertEqual(cl.ci_state([check("lint", "FAILURE"), {"context": "deploy", "state": "PENDING"}]), ("fail", "lint"))
        self.assertEqual(cl.ci_state([{"context": "deploy", "state": "ERROR"}]), ("fail", "deploy"))

    def test_ci_state_docs_only_skip_passes(self):
        # A docs-only PR: `changes` passes and the heavy jobs report SKIPPED or NEUTRAL.
        self.assertEqual(cl.ci_state([check("changes", "SUCCESS"), check("test", "SKIPPED"),
                                      check("build", "NEUTRAL")]), ("pass", None))
        self.assertEqual(cl.ci_state([check("lint", "NEUTRAL")]), ("pass", None))
        self.assertEqual(cl.ci_state([check("test", "SKIPPED"), check("build", "SKIPPED")]), ("pass", None))
        # A failed `changes` stays red even though the jobs it gates were skipped.
        self.assertEqual(cl.ci_state([check("changes", "FAILURE"), check("test", "SKIPPED")]), ("fail", "changes"))

    def test_parse_roadmap_both_layouts(self):
        issues = cl.parse_roadmap(ROADMAP)
        self.assertEqual(issues["P1-03"]["risk"], ("Med", "Hi"))
        self.assertEqual(issues["P1-03"]["size"], ("Md", "Md"))
        self.assertEqual(issues["P1-03"]["status"], "Delivered")
        self.assertEqual(issues["P1-04"]["risk"], ("Lo", None))
        self.assertEqual(issues["7.2"], {"title": "Dependency updates", "status": "verified",
                                         "risk": ("Med", "Med"), "size": ("Sm", "Lg")})
        self.assertNotIn("ADR-001", issues)

    def test_parse_roadmap_reads_linked_ids_and_the_issue_column(self):
        plantao = ("| ID | Issue | Scope | Expected/Seen Risk | Expected/Seen Size | Depends on |\n"
                   "| --- | --- | --- | --- | --- | --- |\n"
                   "| [P0-01](https://github.com/acme/demo/issues/8) | CI on every PR | Runs `validate` \\| e2e | Med/Med | Md/Md | none |\n"
                   "| P0-02 | Sync `AGENTS.md` | Fix the count | Lo/- | Sm/- | none |\n")
        issues = cl.parse_roadmap(plantao)
        self.assertEqual(sorted(issues), ["P0-01", "P0-02"])  # the linked ID and the plain one
        self.assertEqual(issues["P0-01"]["title"], "CI on every PR")
        self.assertEqual(issues["P0-01"]["risk"], ("Med", "Med"))
        self.assertEqual(issues["P0-01"]["acceptance"], "Runs `validate` | e2e")  # Scope stands in, pipe unescaped
        self.assertEqual(cl.parse_roadmap(ROADMAP)["P1-04"]["acceptance"], "Reset by email")
        hub = "| ID | Title | Expected/Seen Risk | Expected/Seen Size | Status |\n| --- | --- | --- | --- | --- |\n" \
              "| I-14 | Case study ([#29](https://github.com/acme/demo/issues/29)) | Hi/- | Lg/- | Not started |\n"
        self.assertEqual(cl.parse_roadmap(hub)["I-14"]["title"], "Case study")  # the issue link is not the title

    def test_github_issue_ids_match_the_exact_title_prefix(self):
        found = cl.github_issue_ids([{"number": 1, "title": "P1-1: short"}, {"number": 2, "title": "P1-10: ten"},
                                     {"number": 3, "title": "Fix the build"}, {"number": 4, "title": "7.2: deps"},
                                     {"number": 5, "title": "p1-10: again"}])
        self.assertEqual({k: [i["number"] for i in v] for k, v in found.items()},
                         {"P1-1": [1], "P1-10": [2, 5], "7.2": [4]})

    def test_phase_label(self):
        for iid, label in (("P1-03", "phase:P1"), ("F2-05", "phase:F2"), ("7.2", "phase:7"), ("I-14", None),
                           ("P11-18", "phase:P11")):
            with self.subTest(iid=iid):
                self.assertEqual(cl.phase_label(iid), label)

    def test_roadmap_updates_never_touch_status(self):
        text = ("| ID | Title | Expected/Seen Risk | Expected/Seen Size | Status |\n| --- | --- | --- | --- | --- |\n"
                "| P1-03 | Signup | Med/- | Md/- | Delivered |\n| P1-04 | Reset | Lo/- | Sm/- | Not started |\n")
        new, changed, _ = cl.roadmap_updates(text, {"P1-03": {"seen_risk": "Hi", "seen_size": "Md"},
                                                    "P1-04": {"seen_risk": "Lo", "seen_size": "Sm"}})
        self.assertEqual(len(changed), 4)
        self.assertIn("| P1-03 | Signup | Med/Hi | Md/Md | Delivered |", new)  # a Status a PR set stays
        self.assertIn("| P1-04 | Reset | Lo/Lo | Sm/Sm | Not started |", new)

    def test_roadmap_updates_fill_only_empty_halves(self):
        ledger = {"P1-04": {"exp_size": "Md", "seen_risk": "Med", "seen_size": "Md"},
                  "P1-03": {"seen_risk": "Hi"},  # already in the roadmap
                  "7.2": {"seen_size": "Md"}, "9.9": {"seen_risk": "Lo"}}  # 9.9 is not in the roadmap
        text, changed, differ = cl.roadmap_updates(ROADMAP, ledger)
        self.assertEqual(changed, [["P1-04", "risk", "Lo/-", "Lo/Med"], ["P1-04", "size", "Sm/-", "Sm/Md"]])
        self.assertEqual(differ, [["P1-04", "size", "Sm/-", "Md/Md"], ["7.2", "size", "Sm/Lg", "-/Md"]])
        self.assertIn("| P1-04 | Password reset | P1-03 | Lo/Med | Sm/Md | Not started | Reset by email |\n", text)
        before, after = ROADMAP.splitlines(), text.splitlines()
        self.assertEqual([n for n, (x, y) in enumerate(zip(before, after)) if x != y], [5])
        self.assertEqual(cl.roadmap_updates(text, ledger)[1], [])  # a second run fills nothing
        table = "| Issue 7.2 | Detail |\n| --- | --- |\n| Expected/Seen Size | `Sm/-` |\n"
        filled = cl.roadmap_updates("### 7.2 Updates\n\n" + table, {"7.2": {"seen_size": "Lg"}})[0]
        self.assertIn("| Expected/Seen Size | `Sm/Lg` |\n", filled)  # the code span stays
        odd = ("| ID | Title | Expected/Seen Risk | Expected/Seen Size |\n| --- | --- | --- | --- |\n"
               "| P2-01 | Gone | -/- | -/- |\n| P2-02 | Unsure | Med | TBD |\n")
        both = {"P2-01": {"seen_risk": "Hi", "seen_size": "Lg"}, "P2-02": {"seen_risk": "Hi", "seen_size": "Lg"}}
        self.assertEqual(cl.roadmap_updates(odd, both), (odd, [], []))
        split = "| ID | Expected/Seen Risk | Expected/Seen Size |\n| --- | --- | --- |\n| P2-03 | `Lo`/`-` | **Sm**/- |\n"
        self.assertIn("| P2-03 | Lo/Hi | Sm/Lg |", cl.roadmap_updates(split, {"P2-03": both["P2-01"]})[0])  # withdrawn and non-rating cells stay

    def test_normalize_pr_marks_bots(self):
        pr = cl.normalize_pr(node(9, "chore(deps): Bump x", "dependabot/npm/x", bot=True))
        self.assertEqual(pr["author"]["login"], "app/dependabot")
        self.assertEqual(pr["statusCheckRollup"], [])
        fields = cl.pr_fields(pr)
        self.assertEqual((fields["code_lines"], fields["doc_lines"]), (120, 30))
        self.assertEqual(fields["commits_after_open"], 0)

    def test_parse_notes(self):
        events, lessons, unknown = cl.parse_notes([
            "", "Prose around the items is ignored.", "- None.",
            "- Decision: email or SMS? Answer: email", "- plan rejected: split it first", "- plan: approved",
            "- code-reviewer: changes needed, x", "1. po-reviewer: APPROVED", "* code-reviewer: pass",
            "- feedback: rename it", "- lesson for AGENTS.md: write it down", "- lesson: no target",
            "- checks: PASS, 21 tests", "context: no list marker", "- odd line"])
        self.assertEqual([(e["kind"], e.get("reason"), e.get("verdict"), e.get("round")) for e in events], [
            ("ask", "decision", None, None), ("plan", None, None, 1), ("rejected", None, None, None),
            ("plan", None, None, 2), ("approved", None, None, None), ("review", None, "CHANGES NEEDED", 1),
            ("review", None, "APPROVED", 1), ("review", None, "PASS", 2), ("feedback", None, None, None)])
        self.assertEqual(lessons, [("AGENTS.md", "write it down"), (None, "no target")])
        self.assertEqual(unknown, ["checks: PASS, 21 tests", "context: no list marker (not a list item)", "odd line"])

    def test_parse_notes_reads_drift_verdicts_as_the_defined_words(self):
        events, _, unknown = cl.parse_notes([
            "- po-reviewer: ACCEPT WITH NOTES, DP-02 wording fixed",  # aconta #15, as po-reviewer wrote it
            "- po-reviewer: approved with notes", "- po-reviewer: Accept, fine", "- po-reviewer: REJECTED, AC 2 not met",
            "- po-reviewer: REJECT", "- privacy-auditor: FAIL, payload logged", "- code-reviewer: CHANGES  NEEDED, x",
            "- po-reviewer: PASS (ACCEPT WITH NOTES), kept", "- po-reviewer: LGTM", "- po-reviewer: ACCEPTABLE",
            "- po-reviewer: accept with changes needed: fix X", "- code-reviewer: PASS with 2 warnings"])
        self.assertEqual([(e["verdict"], e["note"]) for e in events], [
            ("APPROVED", "ACCEPT WITH NOTES: DP-02 wording fixed"), ("APPROVED", "APPROVED WITH NOTES"),
            ("APPROVED", "ACCEPT: fine"), ("CHANGES NEEDED", "REJECTED: AC 2 not met"), ("CHANGES NEEDED", "REJECT"),
            ("BLOCK", "FAIL: payload logged"), ("CHANGES NEEDED", "x"), ("PASS", "(ACCEPT WITH NOTES), kept"),
            ("PASS", "with 2 warnings")])
        self.assertEqual(unknown, ["po-reviewer: LGTM", "po-reviewer: ACCEPTABLE",
                                   "po-reviewer: accept with changes needed: fix X"])

    def test_rework_counts_author_dates_from_the_start_of_review(self):
        def after_open(pr):
            return cl.pr_fields(cl.normalize_pr(pr))["commits_after_open"]

        rebased = node(1, "feat: x", "feat/x", created=-5, commits=(-6.0, -5.5))
        for item in rebased["commits"]["nodes"]:
            item["commit"]["committedDate"] = ts(-0.1)  # a rebase rewrites commit dates, not author dates
        self.assertEqual(after_open(rebased), 0)
        self.assertEqual(after_open(node(2, "feat: y", "feat/y", draft=True, created=-5, commits=(-4.0,))), 0)
        ready = node(3, "feat: z", "feat/z", created=-5, commits=(-4.0, -1.0), first_event=("ReadyForReviewEvent", -2))
        self.assertEqual(after_open(ready), 1)
        merged_base = node(5, "feat: v", "feat/v", created=-5, commits=(-6.0, -1.0, -0.5))
        merged_base["commits"]["nodes"][1]["commit"]["parents"] = {"totalCount": 2}  # "Merge main into feat/v"
        self.assertEqual(after_open(merged_base), 1)
        self.assertEqual(cl.pr_fields(cl.normalize_pr(ready))["opened_at"], ready["draftEvents"]["nodes"][0]["createdAt"])
        # opened for review, then turned into a draft: review began when the PR opened
        converted = node(4, "feat: w", "feat/w", draft=True, created=-5, commits=(-6.0, -4.0),
                         first_event=("ConvertToDraftEvent", -3))
        self.assertEqual(after_open(converted), 1)


class FlowBase(unittest.TestCase):
    """A temporary checkout of acme/demo, a temporary ledger and a fake gh; no tests of its own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "demo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", "https://github.com/acme/demo.git")
        (self.repo / "AGENTS.md").write_text(AGENTS)
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "init")
        self.env = {k: os.environ.get(k) for k in ("CHANGE_LEDGER_DB", "CHANGE_LEDGER_ROOTS", "CHANGE_LEDGER_OWNERS",
                                                   "T3CODE_THREAD_ID", "CLAUDE_EFFORT", "ANTHROPIC_MODEL",
                                                   "CHANGE_LEDGER_TRANSCRIPTS", "CHANGE_LEDGER_T3",
                                                   "CLAUDE_CODE_SESSION_ID", "CHANGE_LEDGER_CODEX")}
        os.environ.update({"CHANGE_LEDGER_DB": str(root / "ledger.db"), "CHANGE_LEDGER_ROOTS": str(root),
                           "CHANGE_LEDGER_OWNERS": "acme", "T3CODE_THREAD_ID": "thread-1", "CLAUDE_EFFORT": "medium",
                           "CHANGE_LEDGER_TRANSCRIPTS": str(root / "transcripts"), "CHANGE_LEDGER_T3": str(root / "t3"),
                           "CHANGE_LEDGER_CODEX": str(root / "codex-fixtures")})
        os.environ.pop("ANTHROPIC_MODEL", None)
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        self.cwd = os.getcwd()
        os.chdir(self.repo)
        self.fake = FakeGh()
        self.real_gh, cl.gh = cl.gh, self.fake

    def tearDown(self):
        cl.gh = self.real_gh
        os.chdir(self.cwd)
        for key, value in self.env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def run_cli(self, *argv) -> str:
        out = io.StringIO()
        with redirect_stdout(out):
            cl.main(list(argv))
        return out.getvalue()

    def query(self, sql, params=()):
        with closing(cl.connect()) as con:
            cl._CONNECTIONS.remove(con)
            return [dict(r) for r in con.execute(sql, params)]

    def row(self, cid=1):
        return self.query("SELECT * FROM v_changes WHERE id = ?", (cid,))[0]

    def kinds(self, cid=1):
        return [r["kind"] for r in self.query("SELECT kind FROM events WHERE change_id = ? ORDER BY id", (cid,))]


class Flow(FlowBase):
    def test_pr_text_file_left_in_git_folder_is_still_used(self):
        legacy = self.repo / ".git" / "change-ledger-7.md"
        legacy.write_text("## Questions and decisions\n\n- plan approved: as proposed\n", encoding="utf-8")
        self.assertEqual(cl.notes_file(self.repo, 7), legacy.resolve())
        self.assertEqual(cl.notes_file(self.repo, 8), self.repo.resolve() / "change-ledger-8.md")
        (self.repo / "change-ledger-7.md").write_text("copied\n", encoding="utf-8")  # a copy at the top wins
        self.assertEqual(cl.notes_file(self.repo, 7), self.repo.resolve() / "change-ledger-7.md")

    def test_exclude_notes_is_idempotent(self):
        cl.exclude_notes(self.repo)
        cl.exclude_notes(self.repo)
        text = (self.repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertEqual(text.splitlines().count(cl.NOTES_EXCLUDE), 1)

    def test_issue_cycle_from_start_to_merge(self):
        out = self.run_cli("start", "--issue", "p1-03", "--title", "Account signup", "--kind", "feat",
                           "--risk", "med", "--size", "Md", "--model", "claude-opus-5-5")
        self.assertIn("#1 demo P1-03", out)
        self.assertIn("Open PRs: none", out)  # the brief comes with it
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        self.assertEqual(notes.read_text(encoding="utf-8"), "## Questions and decisions\n\n")
        # at the checkout's top, not under .git/ (Claude Code asks before each write there), and git-ignored
        self.assertEqual(notes, self.repo.resolve() / "change-ledger-1.md")
        status = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain"], capture_output=True, text=True)
        self.assertNotIn("change-ledger", status.stdout)
        self.assertIn("already open", self.run_cli("start", "--issue", "P1-03", "--title", "Account signup"))
        r = self.row()
        self.assertEqual((r["profile"], r["thread"], r["effort"], r["exp_risk"], r["exp_size"], r["seen_risk"]),
                         ("reviewed", "thread-1", "medium", "Med", "Md", None))
        self.assertEqual(r["issue_title"], "Account signup")  # start mirrors the roadmap

        # the lines the agent adds as things happen, then the PR text it writes above them at delivery
        self.git("checkout", "-q", "-b", "feat/p1-03-signup")  # found by thread, then the branch is recorded
        with notes.open("a", encoding="utf-8") as f:
            f.write("- plan approved: drop the CSV export\n"
                    "- context: where do auth errors live? Answer: apps/api/errors.py; it belongs in AGENTS.md\n"
                    "- code-reviewer: BLOCK, missing rate limit\n- code-reviewer: PASS\n"
                    "- lesson for AGENTS.md: the auth error path belongs in AGENTS.md\n- a line in no known form\n")
        notes.write_text("## Summary\n\nEmail signup with verification.\n\nMore detail.\n\n"
                         + notes.read_text(encoding="utf-8"), encoding="utf-8")
        self.fake.prs = [node(5, "feat(P1-03): account signup", "feat/p1-03-signup", created=-2,
                              commits=(-2.2,), checks=[check("tests", "FAILURE")], mergeable="CONFLICTING")]
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            out = self.run_cli("finish", "--seen-risk", "Hi", "--seen-size", "Md",
                               "--merge-after", "acme/other#2", "--owner-actions", "run make migrate")
        self.assertIn("a line in no known form", err.getvalue())
        self.assertNotIn("plan approved", err.getvalue())  # the plan gate has its line
        for expected in ("1 question (context 1), 1 plan round, 2 reviews (1 blocking), 0 feedback rounds",
                         "PR #5 P1-03", "CI fail", "CONFLICTS", "merge after acme/other#2", "at merge: run make migrate"):
            self.assertIn(expected, out)
        r = self.row()
        self.assertEqual((r["summary"], r["branch"], r["pr"], r["status"], r["ci"], r["conflicted"], r["code_lines"]),
                         ("Email signup with verification.", "feat/p1-03-signup", 5, "pr_open", "fail", 1, 120))
        self.assertEqual(r["issue_title"], "Account signup")
        self.assertIn("L1 [AGENTS.md]", self.run_cli("brief", "--no-sync"))

        # a feedback round: one more line, and a second finish replaces what the first recorded
        with notes.open("a", encoding="utf-8") as f:
            f.write("- feedback: rename the endpoint\n")
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish", "--no-sync", "--no-issue-link", "the test has no GitHub issue")
        r = self.row()
        self.assertEqual((r["asks"], r["plan_rounds"], r["review_rounds"], r["feedback_rounds"]), (1, 1, 2, 1))
        self.assertEqual(len(self.query("SELECT id FROM lessons")), 1)

        self.fake.prs = [node(5, "feat(P1-03): account signup", "feat/p1-03-signup", state="MERGED", created=-2,
                              merged=-0.5, commits=(-2.2, -1.0, -0.8), checks=[check("tests", "SUCCESS")])]
        self.run_cli("sync")
        r = self.row()
        self.assertEqual((r["status"], r["outcome"], r["commits_after_open"]), ("merged", "rework", 2))
        self.assertEqual((r["asks"], r["asks_context"], r["plan_rounds"], r["plan_rejections"], r["review_rounds"],
                          r["review_blocks"]), (1, 1, 1, 0, 2, 1))
        self.assertEqual((r["risk"], r["size"], r["rating_from"]), ("Med/Hi", "Md/Md", "ledger"))
        self.assertAlmostEqual(r["hours_to_merge"], 1.5, delta=0.05)
        self.assertEqual(self.kinds(), ["start", "model_use", "rated", "pr_opened", "ci", "conflict", "plan", "approved", "ask",
                                        "review", "review", "feedback", "merged", "ci"])

        stats = self.run_cli("stats")
        self.assertIn("| demo | reviewed | 1 | 1 | 100% | 0% |", stats)
        rows = list(csv.DictReader(io.StringIO(self.run_cli("export"))))
        self.assertEqual((rows[0]["risk"], rows[0]["outcome"], rows[0]["asks_context"]), ("Med/Hi", "rework", "1"))
        self.assertIn("auth error path", self.run_cli("lesson", "--list"))
        self.run_cli("lesson", "--applied", "1", "--in", "acme/demo#6")
        self.assertIn("no lessons open", self.run_cli("lesson", "--list"))

    def test_sync_discovers_prs_and_mirrors_the_roadmap(self):
        self.fake.prs = [
            node(3, "feat(P1-04): password reset", "feat/p1-04-reset", state="MERGED", created=-30, merged=-29,
                 commits=(-30.5,)),
            node(4, "chore(deps): Bump x from 1 to 2", "dependabot/npm/x", created=-80, bot=True),
            node(2, "docs: old idea", "docs/old-idea", state="CLOSED", created=-100, merged=-99),
        ]
        self.run_cli("sync")
        rows = {r["pr"]: r for r in self.query("SELECT * FROM v_changes")}
        self.assertEqual(rows[3]["issue"], "P1-04")
        self.assertEqual((rows[3]["risk"], rows[3]["size"], rows[3]["rating_from"]), ("Lo/-", "Sm/-", "roadmap"))
        self.assertEqual((rows[3]["source"], rows[3]["outcome"]), ("github", "clean"))
        self.assertEqual((rows[4]["kind"], rows[4]["bot"]), ("deps", 1))
        self.assertEqual(rows[2]["outcome"], "dropped")
        self.assertEqual(self.query("SELECT profile FROM projects WHERE name = 'demo'")[0]["profile"], "reviewed")
        self.assertEqual(len(self.query("SELECT * FROM issues WHERE project = 'demo'")), 3)
        s = cl.summarize(list(rows.values()), self.query("SELECT * FROM issues"))
        self.assertEqual((s["changes"], s["merged"], s["closed"], s["open_prs"], s["stale"]), (2, 1, 1, 1, 1))
        self.assertEqual(s["size_est"], {"total": 2, "right": 1, "under": 1, "over": 0})
        before = len(self.query("SELECT id FROM events"))
        self.run_cli("sync")  # nothing changed on GitHub: no new events
        self.assertEqual(len(self.query("SELECT id FROM events")), before)

    def test_stats_and_the_roadmap_command_read_the_seen_half_from_the_ledger(self):
        (self.repo / "ROADMAP.md").write_text(ROADMAP)
        self.run_cli("start", "--issue", "P1-04", "--title", "Password reset", "--kind", "feat",
                     "--risk", "Lo", "--size", "Sm")
        self.fake.prs = [node(6, "feat(P1-04): password reset", "feat/p1-04", created=-2, commits=(-2.2,))]
        self.git("checkout", "-q", "-b", "feat/p1-04")
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish", "--seen-risk", "Med", "--seen-size", "Sm")
        with closing(cl.connect()) as con:
            cl._CONNECTIONS.remove(con)
            for status, risk in (("abandoned", None), ("merged", "Lo")):  # a dropped attempt, a follow-up PR
                con.execute("INSERT INTO changes(project, issue, title, status, seen_risk, created_at, updated_at) "
                            "VALUES ('demo', 'P1-04', 'x', ?, ?, ?, ?)", (status, risk, ts(-1), ts(-1)))
            con.commit()
            issues = {r["issue"]: r for r in cl.load_issues(con, "demo")}
        self.assertEqual((issues["P1-04"]["exp_risk"], issues["P1-04"]["seen_risk"]), ("Lo", "Med"))
        self.assertEqual(issues["P1-03"]["seen_risk"], "Hi")  # roadmap-only issues still count
        risk = cl.summarize([], list(issues.values()))["risk_est"]
        self.assertEqual(risk, {"total": 3, "right": 1, "under": 2, "over": 0})
        out = self.run_cli("roadmap")
        self.assertIn("| P1-04 | Risk | Lo/- | Lo/Med |", out)
        self.assertEqual((self.repo / "ROADMAP.md").read_text(), ROADMAP)  # no --write, no change
        self.run_cli("roadmap", "--write")
        self.assertEqual(cl.parse_roadmap((self.repo / "ROADMAP.md").read_text())["P1-04"]["risk"], ("Lo", "Med"))
        self.assertIn("no empty rating half", self.run_cli("roadmap"))

    def test_sync_warns_about_a_merge_that_never_reached_main(self):
        self.fake.prs = [
            node(88, "feat(P1-05): stacked", "feat/p1-05", state="MERGED", created=-5, merged=-1,
                 base="feat/p1-04", oid="dead88", head="head88"),  # head not on main: still warns
            node(87, "feat: stacked, then its base merged", "feat/b", state="MERGED", created=-6, merged=-2,
                 base="feat/a", oid="good87"),
            node(85, "feat(P1-04): base", "feat/p1-04", state="MERGED", created=-8, merged=-3, oid="good85"),
            node(86, "feat: stranded, then re-landed by another PR", "feat/c", state="MERGED", created=-7,
                 merged=-2.5, base="feat/gone", oid="dead86", head="head86"),
            node(60, "feat: stranded long ago", "feat/old", state="MERGED", created=-2000, merged=-1999,
                 base="feat/older", oid="dead60"),
        ]
        self.fake.on_main = {"good87", "good85", "head86"}
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.run_cli("sync", "--no-roadmaps")
        self.assertIn("PR #88 merged into feat/p1-04, not main: its changes are not on main unless", err.getvalue())
        self.assertNotIn("#87", err.getvalue())
        self.assertNotIn("#86", err.getvalue())  # its head commit reached main through a later PR
        self.assertNotIn("#60", err.getvalue())  # older than STRANDED_DAYS
        compared = [c[1] for c in self.fake.calls if "/compare/" in c[1]]
        self.assertEqual(compared, ["repos/acme/demo/compare/main...dead88", "repos/acme/demo/compare/main...head88",
                                    "repos/acme/demo/compare/main...good87",
                                    "repos/acme/demo/compare/main...dead86", "repos/acme/demo/compare/main...head86"])

    def test_sync_reads_open_prs_that_fell_out_of_the_window(self):
        self.fake.prs = [node(1, "feat: old work", "feat/old-work", created=-50)]
        self.run_cli("sync", "--no-roadmaps")
        self.assertEqual(self.row()["status"], "pr_open")
        self.fake.prs = [node(3, "docs: c", "docs/c", created=-1), node(2, "docs: b", "docs/b", created=-2),
                         node(1, "feat: old work", "feat/old-work", state="MERGED", created=-50, merged=-0.5)]
        self.run_cli("sync", "--no-roadmaps", "--limit", "2")  # the window holds #3 and #2 only
        self.assertEqual(self.row()["status"], "merged")
        self.assertTrue(any("p1: pullRequest(number: 1)" in " ".join(call) for call in self.fake.calls))

    def test_a_pr_number_github_does_not_have_only_warns(self):
        self.fake.prs = [node(1, "feat: old work", "feat/old-work", created=-50)]
        self.run_cli("sync", "--no-roadmaps")
        self.git("checkout", "-q", "-b", "feat/typo")
        self.run_cli("start", "--title", "Typo in the PR number")
        self.run_cli("set", "--pr", "77")  # GitHub has no PR 77
        self.fake.prs = [node(2, "docs: b", "docs/b", created=-1),
                         node(1, "feat: old work", "feat/old-work", state="MERGED", created=-50, merged=-0.5)]
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.run_cli("sync", "--no-roadmaps", "--limit", "1")  # #1 and #77 are read by number
        self.assertEqual(self.row(1)["status"], "merged")
        self.assertIn("change #2 names PR #77, which GitHub does not have", err.getvalue())

    def test_a_draft_is_in_progress_until_it_is_marked_ready(self):
        self.fake.prs = [node(6, "feat: draft", "feat/draft", draft=True, created=-5, commits=(-5.1, -3.0))]
        self.run_cli("sync", "--no-roadmaps")
        r = self.row()
        self.assertEqual((r["status"], r["opened_at"], r["commits_after_open"]), ("in_progress", None, 0))
        brief = self.run_cli("brief", "--no-sync")
        self.assertIn("Open PRs: none", brief)
        self.assertIn("#1 feat: draft · draft PR #6 · edits src/app.py, README.md", brief)
        ready = node(6, "feat: draft", "feat/draft", created=-5, commits=(-5.1, -3.0, -0.5),
                     first_event=("ReadyForReviewEvent", -2), last_ready=-2)
        self.fake.prs = [ready]
        self.run_cli("sync", "--no-roadmaps")
        r = self.row()
        self.assertEqual((r["status"], r["opened_at"], r["commits_after_open"]),
                         ("pr_open", ready["draftEvents"]["nodes"][0]["createdAt"], 1))
        self.assertEqual(self.kinds(), ["pr_opened", "ready"])
        # back to draft, then ready again: the second event has the second time
        self.fake.prs = [node(6, "feat: draft", "feat/draft", draft=True, created=-5,
                              first_event=("ReadyForReviewEvent", -2), last_ready=-2)]
        self.run_cli("sync", "--no-roadmaps")
        self.assertEqual(self.row()["status"], "in_progress")
        again = node(6, "feat: draft", "feat/draft", created=-5, first_event=("ReadyForReviewEvent", -2), last_ready=-0.2)
        self.fake.prs = [again]
        self.run_cli("sync", "--no-roadmaps")
        ready_times = [e["ts"] for e in self.query("SELECT ts FROM events WHERE change_id = 1 AND kind = 'ready' ORDER BY id")]
        self.assertEqual(ready_times, [ready["lastReady"]["nodes"][0]["createdAt"], again["lastReady"]["nodes"][0]["createdAt"]])

    def test_a_large_pr_counts_files_past_the_first_page(self):
        self.fake.prs = [node(4, "feat: big", "feat/big", more_files=True)]
        self.fake.more_files[4] = [{"path": "src/more.py", "additions": 900, "deletions": 0}]
        self.run_cli("sync", "--no-roadmaps")
        r = self.row()
        self.assertEqual((r["code_lines"], r["measured_size"]), (1020, "Lg"))

    def test_set_pr_takes_over_the_row_sync_recorded(self):
        self.git("checkout", "-q", "-b", "feat/p1-04-reset")
        self.run_cli("start", "--title", "Password reset", "--issue", "P1-04")
        self.run_cli("log", "ask", "--reason", "decision", "email or SMS?")
        self.fake.prs = [node(9, "fix: reset", "fix/reset-renamed")]  # opened from another branch name
        self.run_cli("sync", "--no-roadmaps")
        self.assertEqual(len(self.query("SELECT id FROM changes")), 2)
        self.assertIn("PR #9", self.run_cli("set", "--pr", "9"))
        rows = self.query("SELECT * FROM v_changes")
        self.assertEqual([(r["id"], r["pr"], r["status"], r["asks"]) for r in rows], [(1, 9, "pr_open", 1)])
        self.assertEqual(self.kinds(), ["start", "ask", "pr_opened", "note"])
        self.assertIn("#1 note logged", self.run_cli("log", "note", "found through the T3 thread"))
        second = re.match(r"#(\d+) ", self.run_cli("start", "--title", "Second try", "--new")).group(1)
        err = io.StringIO()
        with (self.assertRaises(SystemExit) as caught, redirect_stdout(io.StringIO()), mock.patch("sys.stderr", err)):
            cl.main(["set", "--id", second, "--pr", "9"])  # #1, an agent's change, holds PR 9 now
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("PR #9 already belongs to change #1", err.getvalue())

    def test_finish_warns_when_a_gated_plan_has_no_line(self):
        out = self.run_cli("start", "--title", "Big change", "--risk", "Med", "--size", "Md")
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        with notes.open("a", encoding="utf-8") as f:
            f.write("- code-reviewer: PASS\n")
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            out = self.run_cli("finish", "--no-sync")
        self.assertIn("1 review (0 blocking)", out)
        self.assertIn("no PR on GitHub", out)
        self.assertIn("rated Med/Md, so the plan went to Filipe", err.getvalue())
        self.assertIn("no \"## What changed\" paragraph", err.getvalue())  # the PR text has no What changed yet

    ISSUES_ROADMAP = ("| ID | Title | Expected/Seen Risk | Expected/Seen Size | Status | Acceptance |\n"
                      "| --- | --- | --- | --- | --- | --- |\n"
                      "| P1-03 | Account signup | Med/Hi | Md/Md | Delivered | Users sign up |\n"
                      "| P1-04 | Password reset | Lo/- | Sm/- | Not started | Reset by email |\n"
                      "| P1-05 | Two-factor login | Hi/- | Md/- | Not started | TOTP |\n"
                      "| P1-06 | Old idea | -/- | -/- | Withdrawn | — |\n"
                      "| P1-07 | Sessions | Med/- | Sm/- | In progress | Expire |\n")

    def test_issues_report_lists_each_kind_of_drift(self):
        (self.repo / "ROADMAP.md").write_text(self.ISSUES_ROADMAP)
        self.fake.issue(10, "P1-03: Account signup")  # open, but the row is Delivered
        self.fake.issue(11, "P1-05: Two-factor login")
        self.fake.issue(12, "P1-05: Two-factor login (copy)")
        self.fake.issue(13, "P9-01: Gone from the roadmap")
        self.fake.issue(14, "P1-07: Sessions")
        self.run_cli("start", "--issue", "P1-07", "--title", "Sessions", "--no-sync")
        self.query("SELECT 1")  # the ledger exists
        with closing(cl.connect()) as con:
            cl._CONNECTIONS.remove(con)
            con.execute("UPDATE changes SET status = 'merged', pr = 5 WHERE issue = 'P1-07'")
            con.commit()
        out = self.run_cli("issues")
        self.assertIn("P1-04", out.split("Rows with no GitHub issue")[1].split("\n\n", 2)[1])
        self.assertNotIn("P1-06", out)  # a withdrawn row needs no issue
        self.assertRegex(out, r"P9-01 \| #13")
        self.assertRegex(out, r"P1-03 \| #10 \| row is Delivered")
        self.assertRegex(out, r"P1-07 \| #14 \| change #1 merged \(PR #5\)")
        self.assertRegex(out, r"P1-05 \| #11, #12")
        self.assertEqual(self.fake.writes(), [])

    def test_issues_create_is_a_dry_run_until_yes_and_then_idempotent(self):
        (self.repo / "ROADMAP.md").write_text(self.ISSUES_ROADMAP)
        self.fake.issue(14, "P1-07: Sessions")
        self.fake.labels |= {"Risk:Lo"}  # GitHub label names ignore case
        out = self.run_cli("issues", "--create")
        self.assertIn("acme/demo (PUBLIC)", out)
        self.assertIn("would create 2 issues", out)
        self.assertIn("P1-04: Password reset", out)
        self.assertNotIn("P1-03: Account", out)  # Delivered
        self.assertEqual(self.fake.writes(), [])

        out = self.run_cli("issues", "--create", "--yes")
        self.assertIn("created 2 issues", out)
        made = {i["title"]: i for i in self.fake.issues if i["number"] > 100}
        self.assertEqual(sorted(made), ["P1-04: Password reset", "P1-05: Two-factor login"])
        self.assertEqual(sorted(made["P1-04: Password reset"]["labels"]), ["phase:P1", "risk:Lo", "size:Sm"])
        self.assertIn("Reset by email", made["P1-04: Password reset"]["body"])
        self.assertIn("ROADMAP.md", made["P1-04: Password reset"]["body"])
        created_labels = [c[2] for c in self.fake.calls if c[:2] == ["label", "create"]]
        self.assertEqual(sorted(created_labels), ["phase:P1", "risk:Hi", "size:Md", "size:Sm"])  # risk:Lo existed
        writes = len(self.fake.writes())
        self.assertIn("nothing to create", self.run_cli("issues", "--create", "--yes"))
        self.assertEqual(len(self.fake.writes()), writes)  # a second run writes nothing
        for call in self.fake.calls:
            if call[0] in ("issue", "label"):
                self.assertEqual(call[call.index("-R") + 1], "acme/demo")

    def test_issues_create_named_ids_only(self):
        (self.repo / "ROADMAP.md").write_text(self.ISSUES_ROADMAP)
        out = self.run_cli("issues", "--create", "P1-05", "P1-03", "P8-01", "--yes")
        self.assertEqual([i["title"] for i in self.fake.issues], ["P1-05: Two-factor login"])
        self.assertIn("P1-03 is Delivered", out)
        self.assertIn("P8-01 is not in ROADMAP.md", out)

    def finish_fails(self, *argv) -> str:
        err = io.StringIO()
        with mock.patch("sys.stderr", err), self.assertRaises(SystemExit) as caught:
            self.run_cli("finish", *argv)
        self.assertNotEqual(caught.exception.code, 0)
        return err.getvalue()

    def test_start_prints_the_github_issue_and_finish_needs_its_link(self):
        self.fake.issue(42, "P1-04: Password reset")
        out = self.run_cli("start", "--issue", "P1-04", "--title", "Password reset", "--risk", "Lo", "--size", "Sm")
        self.assertIn("GitHub issue: #42 (open); the PR body says \"Closes #42\"", out)
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        notes.write_text("## Summary\n\nReset. Closes #4.\n\n## Questions and decisions\n\n"
                         "- new issue: P1-09 #77: the reset link leaked the email\n", encoding="utf-8")
        before = (self.row(), self.kinds())
        err = self.finish_fails("--seen-risk", "Med", "--seen-size", "Sm")
        self.assertIn("no \"Closes #42\" for P1-04", err)
        self.assertIn("\"Refs #42\"", err)
        self.assertIn("--no-issue-link", err)
        self.assertEqual((self.row(), self.kinds()), before)  # nothing recorded: no summary, rating or events
        for link in ("Closes #42", "Refs #42", "refs: #42", "Fixes #42", "resolves #42"):
            with self.subTest(link=link):
                notes.write_text(f"## Summary\n\nReset. {link}.\n\n## Questions and decisions\n\n"
                                 "- new issue: P1-09 #77: the reset link leaked the email\n", encoding="utf-8")
                err = io.StringIO()
                with mock.patch("sys.stderr", err):
                    self.run_cli("finish")
                self.assertNotIn("#42", err.getvalue())
        self.assertNotIn("not a known line", err.getvalue())
        self.assertIn("new_issue", self.kinds())
        self.assertEqual(self.row()["summary"], "Reset. Closes #42.")

    def test_finish_fails_closed_when_the_issue_cannot_be_confirmed(self):
        self.fake.issue(42, "P1-04: Password reset")
        out = self.run_cli("start", "--issue", "P1-04", "--title", "Password reset", "--no-sync")
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        notes.write_text("## Summary\n\nReset. Closes #42.\n\n## Questions and decisions\n\n", encoding="utf-8")
        self.assertIn("cannot confirm the GitHub issue for P1-04 under --no-sync", self.finish_fails("--no-sync"))
        real = self.fake.github

        def broken(args):
            if args[:2] == ["issue", "list"]:
                raise cl.GhError("gh: HTTP 502")
            return real(args)
        self.fake.github = broken
        self.assertIn("lookup failed (gh: HTTP 502)", self.finish_fails())
        self.assertIsNone(self.row()["summary"])
        self.assertIn("needs the reason", self.finish_fails("--no-sync", "--no-issue-link", " "))
        out = self.run_cli("finish", "--no-sync", "--no-issue-link", "planning PR, the issue stays open")
        self.assertIn("issue link not checked for P1-04: planning PR, the issue stays open", out)
        self.assertEqual(self.row()["summary"], "Reset. Closes #42.")

    def test_finish_checks_no_link_without_a_github_issue_or_a_single_issue(self):
        out = self.run_cli("start", "--issue", "P1-04", "--title", "Password reset")  # GitHub has no P1-04 issue
        Path(re.search(r"PR text: (\S+)", out).group(1)).write_text(
            "## Summary\n\nReset.\n\n## Questions and decisions\n\n", encoding="utf-8")
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish")
        self.assertEqual(self.row()["summary"], "Reset.")
        self.fake.issue(50, "P2: Phase two")
        out = self.run_cli("start", "--issue", "P2", "--title", "Phase 2", "--new")
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish", "--no-sync", "--id", "2")  # a phase-wide change links nothing
        with closing(cl.connect()) as con:
            cl._CONNECTIONS.remove(con)
            con.execute("UPDATE changes SET status = 'merged' WHERE id = 1")
            con.commit()
        self.fake.issue(42, "P1-04: Password reset")
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish", "--no-sync", "--id", "1")  # merged: the issue is settled

    def test_finish_says_not_ready_to_merge_until_checks_are_green(self):
        out = self.run_cli("start", "--title", "Small fix", "--risk", "Lo", "--size", "Sm")
        Path(re.search(r"PR text: (\S+)", out).group(1)).write_text(
            "## Summary\n\nFix.\n\n## Questions and decisions\n\n", encoding="utf-8")
        self.git("checkout", "-q", "-b", "fix/small")
        cases = (([check("api", "CANCELLED"), check("web", "SUCCESS")], "MERGEABLE", "not ready to merge: CI fail (api)"),
                 ([check("api", "TIMED_OUT")], "MERGEABLE", "not ready to merge: CI fail (api)"),
                 ([check("api", None, status="IN_PROGRESS")], "MERGEABLE", "not ready to merge: CI pending"),
                 ([check("api", "SUCCESS")], "CONFLICTING", "not ready to merge: conflicts with base"),
                 ([check("api", "SUCCESS")], "MERGEABLE", None))
        for checks, mergeable, expected in cases:
            with self.subTest(expected=expected, checks=checks):
                self.fake.prs = [node(8, "fix: small", "fix/small", created=-1, commits=(-1.1,), checks=checks,
                                      mergeable=mergeable)]
                with mock.patch("sys.stderr", io.StringIO()):
                    out = self.run_cli("finish")
                if expected:
                    self.assertIn(expected, out)
                    self.assertIn("do not ask Filipe to merge", out)
                else:
                    self.assertNotIn("not ready to merge", out)

    def test_start_without_a_github_issue_says_how_to_create_it(self):
        out = self.run_cli("start", "--issue", "P1-04", "--title", "Password reset")
        self.assertIn("GitHub issue: none titled \"P1-04: …\"; create it: change-ledger issues --create P1-04 --yes", out)
        calls = len(self.fake.calls)
        out = self.run_cli("start", "--issue", "P2", "--title", "Phase 2", "--new")
        self.assertNotIn("GitHub issue", out)  # a phase-wide change looks nothing up
        self.assertEqual([c for c in self.fake.calls[calls:] if c[0] == "issue"], [])

    def finish_warning(self, risk, size, agents=None) -> str:
        if agents is not None:
            (self.repo / "AGENTS.md").write_text(agents)
        out = self.run_cli("start", "--title", f"{risk}/{size} change", "--risk", risk, "--size", size, "--new")
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        with notes.open("a", encoding="utf-8") as f:
            f.write("- code-reviewer: PASS\n")
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.run_cli("finish", "--no-sync")
        return err.getvalue()

    def test_finish_follows_the_projects_plan_stops_line(self):
        aconta = AGENTS + ("- **Plan stops (exception, 2026-11-26):** only Hi risk or Lg size stops for Filipe's plan "
                           "approval; any other issue goes straight to the PR, above Sm + Lo or not.\n")
        self.assertNotIn("plan went to Filipe", self.finish_warning("Med", "Sm", aconta))
        self.assertNotIn("plan went to Filipe", self.finish_warning("Med", "Md", aconta))
        self.assertIn("rated Hi/Sm, so the plan went to Filipe under the project's \"Plan stops\" line",
                      self.finish_warning("Hi", "Sm", aconta))
        self.assertIn("rated Lo/Lg, so the plan went", self.finish_warning("Lo", "Lg", aconta))

    def test_plan_stops_ignores_ratings_after_a_negation(self):
        for line, expected in (("Hi risk, not Med risk", ({"Hi"}, set())),
                               ("`Lg` size or hi RISK except Md size", ({"Hi"}, {"Lg"})),
                               ("Hi risk but also Lg size, not Med risk", ({"Hi"}, {"Lg"})),
                               ("none, except Hi risk", None), ("nonexistent", None),
                               ("none", None)):
            with self.subTest(line=line):
                (self.repo / "AGENTS.md").write_text(AGENTS + f"- **Plan stops:** {line}\n")
                self.assertEqual(cl.read_plan_stops(self.repo), expected)

    def test_no_plan_goes_to_filipe_at_level_3(self):
        level_3 = "- **Batch mode, level 3 (Filipe, 2026-12-24):** on\n"
        for stops in ("none", "`none`; agents review plans"):
            self.assertNotIn("plan went to Filipe",
                             self.finish_warning("Hi", "Lg", AGENTS + f"- **Plan stops:** {stops}\n" + level_3))

    def test_none_outside_level_3_keeps_the_default(self):
        for line in ("", "- **Batch mode (Filipe, 2026-12-24):** on, not level 3 yet\n",
                     "- **Batch mode (Filipe, 2026-12-24):** on, level 3\n"):
            with self.subTest(line=line):
                self.assertIn("so the plan went to Filipe",
                              self.finish_warning("Hi", "Lg", AGENTS + "- **Plan stops:** none\n" + line))

    def test_finish_without_a_plan_stops_rule_uses_the_default(self):
        self.assertIn("rated Med/Sm, so the plan went to Filipe under workflow.md's default",
                      self.finish_warning("Med", "Sm"))
        self.assertNotIn("plan went to Filipe", self.finish_warning("Lo", "Sm"))
        default = AGENTS + "- **Plan stops:** above Sm + Lo (workflow.md default)\n"
        self.assertIn("rated Lo/Md, so the plan went to Filipe under workflow.md's default",
                      self.finish_warning("Lo", "Md", default))

    def test_drift_verdicts_count_as_blocking_and_unknown_words_get_the_list(self):
        out = self.run_cli("start", "--title", "Small fix")
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        with notes.open("a", encoding="utf-8") as f:
            f.write("- po-reviewer: REJECT, AC 1 not met\n- po-reviewer: ACCEPT WITH NOTES, wording\n"
                    "- code-reviewer: LGTM\n")
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            out = self.run_cli("finish", "--no-sync")
        self.assertIn("2 reviews (1 blocking)", out)
        self.assertIn("a reviewer verdict is one of PASS, BLOCK, APPROVED, CHANGES NEEDED, NEEDS FILIPE, NEEDS INPUT",
                      err.getvalue())
        with mock.patch("sys.stderr", io.StringIO()) as err:
            self.run_cli("log", "review", "--actor", "privacy-auditor", "--verdict", "fail", "payload logged")
            self.run_cli("log", "review", "--actor", "migration-reviewer", "--verdict", "lgtm")
        self.assertEqual(err.getvalue().count("is not one of"), 1)
        self.assertEqual(self.row()["review_blocks"], 2)
        self.assertEqual(self.query("SELECT verdict, note FROM events WHERE actor = 'privacy-auditor'"),
                         [{"verdict": "BLOCK", "note": "FAIL: payload logged"}])

    def test_finish_rewrites_only_what_came_from_the_pr_text(self):
        out = self.run_cli("start", "--title", "Small fix", "--no-sync")
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        self.run_cli("log", "ask", "--reason", "access", "need the deploy token")  # a correction, not from the file
        with notes.open("a", encoding="utf-8") as f:
            f.write("- context: where is the config? Answer: config/app.toml\n"
                    "- code-reviewer: BLOCK, config path wrong\n- lesson for AGENTS.md: name the config file\n")
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish", "--no-sync")
        self.assertEqual((self.row()["asks"], self.row()["asks_access"]), (2, 1))
        earlier = ts(-10)
        with closing(cl.connect()) as con:
            cl._CONNECTIONS.remove(con)
            con.execute("UPDATE events SET ts = ? WHERE source = 'pr_text'", (earlier,))
            con.commit()
        lesson_ids = [x["id"] for x in self.query("SELECT id FROM lessons")]

        notes.write_text("## Questions and decisions\n\n", encoding="utf-8")  # emptied by mistake
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.run_cli("finish", "--no-sync")
        self.assertIn("lists nothing now: kept the 2 events and 1 lesson", err.getvalue())
        self.assertEqual(self.row()["asks"], 2)

        with notes.open("a", encoding="utf-8") as f:  # the same lines again, one feedback round, a reworded lesson
            f.write("- context: where is the config? Answer: config/app.toml\n- code-reviewer: BLOCK, config path wrong\n"
                    "- feedback: shorter name\n- lesson for AGENTS.md: name the config file in AGENTS.md\n")
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish", "--no-sync")
        r = self.row()
        self.assertEqual((r["asks"], r["review_rounds"], r["feedback_rounds"]), (2, 1, 1))
        times = {e["kind"]: e["ts"] for e in self.query("SELECT kind, ts FROM events WHERE source = 'pr_text'")}
        self.assertEqual((times["ask"], times["review"]), (earlier, earlier))  # recorded lines keep their time
        lessons = self.query("SELECT id, text FROM lessons")
        self.assertEqual([x["text"] for x in lessons], ["name the config file in AGENTS.md"])
        self.assertNotIn(lessons[0]["id"], lesson_ids)

        notes.write_text(notes.read_text(encoding="utf-8").replace("lesson for AGENTS.md", "lesson for README.md"),
                         encoding="utf-8")  # same lesson, another file
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish", "--no-sync")
        self.assertEqual([(x["id"], x["target"]) for x in self.query("SELECT id, target FROM lessons")],
                         [(lessons[0]["id"], "README.md")])

    def test_finish_keeps_one_lesson_and_only_after_a_blocking_round(self):
        out = self.run_cli("start", "--title", "Small fix", "--no-sync")
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        notes.write_text("## What changed\n\nFixed the path.\n\n## Questions and decisions\n\n"
                         "- code-reviewer: PASS\n- lesson for AGENTS.md: kept once a round blocks\n", encoding="utf-8")
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.run_cli("finish", "--no-sync")
        self.assertIn("1 lesson not recorded", err.getvalue())
        self.assertEqual(self.query("SELECT id FROM lessons"), [])
        self.assertEqual(self.row()["summary"], "Fixed the path.")  # "What changed" stands in for "Summary"

        with notes.open("a", encoding="utf-8") as f:
            f.write("- po-reviewer: CHANGES NEEDED, a criterion NOT MET\n- lesson for the issue: the second one\n")
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.run_cli("finish", "--no-sync")
        self.assertIn("only the first lesson recorded", err.getvalue())
        self.assertEqual([x["text"] for x in self.query("SELECT text FROM lessons")], ["kept once a round blocks"])

    def test_finish_reads_the_pr_text_from_github_when_the_file_is_gone(self):
        out = self.run_cli("start", "--title", "Fix", "--no-sync")
        Path(re.search(r"PR text: (\S+)", out).group(1)).unlink()  # its worktree was removed
        self.run_cli("set", "--pr", "12")
        self.fake.bodies[12] = "## Summary\n\nFixes it.\n\n## Questions and decisions\n\n- decision: A or B? Answer: B\n"
        with mock.patch("sys.stderr", io.StringIO()):
            self.run_cli("finish", "--no-sync")
        r = self.row()
        self.assertEqual((r["asks_decision"], r["summary"]), (1, "Fixes it."))

    def test_a_version_1_ledger_gains_the_source_columns(self):
        path = Path(self.tmp.name) / "old.db"
        with closing(sqlite3.connect(path)) as con:
            con.executescript(cl.SCHEMA)
            con.executescript("ALTER TABLE events DROP COLUMN source; ALTER TABLE lessons DROP COLUMN source; "
                              "PRAGMA user_version = 1;")
        with closing(cl.connect(path)) as con:
            cl._CONNECTIONS.remove(con)
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], cl.SCHEMA_VERSION)
            for table in ("events", "lessons"):
                self.assertIn("source", [c[1] for c in con.execute(f"PRAGMA table_info({table})")])

    def test_brief_flags_idle_work(self):
        self.run_cli("start", "--title", "Forgotten work")
        with closing(cl.connect()) as con:
            cl._CONNECTIONS.remove(con)
            con.execute("UPDATE changes SET updated_at = ?", (ts(-100),))
            con.commit()
        self.assertIn("#1 Forgotten work · idle 4d", self.run_cli("brief", "--no-sync"))

    def test_logging_needs_an_open_change(self):
        with (self.assertRaises(SystemExit) as caught, redirect_stdout(io.StringIO()),
              open(os.devnull, "w") as devnull, mock.patch("sys.stderr", devnull)):
            cl.main(["log", "note", "nothing started"])
        self.assertEqual(caught.exception.code, 2)

    def test_a_branch_switch_before_the_pr_keeps_the_link(self):
        self.git("checkout", "-q", "-b", "t3/scratch")
        self.run_cli("start", "--title", "Small fix", "--issue", "P1-04")
        self.git("checkout", "-q", "-b", "fix/p1-04-reset")
        self.run_cli("log", "checks", "--verdict", "pass", "make test: 12 passed")
        self.assertEqual(self.row()["branch"], "fix/p1-04-reset")
        self.fake.prs = [node(8, "fix(P1-04): reset link", "fix/p1-04-reset")]
        self.run_cli("sync", "--no-roadmaps")
        self.assertEqual(self.row()["pr"], 8)
        self.assertEqual(len(self.query("SELECT id FROM changes")), 1)

    def test_start_adopts_a_pr_that_sync_found_first(self):
        self.git("checkout", "-q", "-b", "feat/p1-04-reset")
        self.fake.prs = [node(7, "feat(P1-04): reset link", "feat/p1-04-reset")]
        self.run_cli("sync", "--no-roadmaps")
        self.assertEqual(self.row()["source"], "github")
        out = self.run_cli("start", "--title", "Password reset", "--risk", "Lo", "--size", "Sm", "--model", "m-1")
        self.assertIn("adopted: #1", out)
        r = self.row()
        self.assertEqual((r["source"], r["thread"], r["effort"], r["model"], r["exp_risk"], r["issue"]),
                         ("agent", "thread-1", "medium", "m-1", "Lo", "P1-04"))
        self.assertIn("already open", self.run_cli("start", "--title", "Password reset"))
        self.assertEqual(len(self.query("SELECT id FROM changes")), 1)

    def test_start_prints_the_dev_line_and_warns_on_hi_or_lg_below_high(self):
        def start(*extra, new=True):
            return self.run_cli("start", "--title", "Work", "--model", "m-1", *extra, *(("--new",) if new else ()))

        out = start("--risk", "Hi", "--size", "Sm")  # $CLAUDE_EFFORT is medium
        self.assertIn("Dev: m-1 · effort medium · rating Hi/Sm", out)
        self.assertIn("WARNING: Hi risk on effort medium; the rating wants high.", out)
        self.assertIn("Filipe decides any switch", out)
        self.assertIn("WARNING: Lg size on effort low;", start("--risk", "Lo", "--size", "Lg", "--effort", "low"))
        for effort in ("high", "xhigh", "max"):
            out = start("--risk", "Hi", "--size", "Lg", "--effort", effort)
            self.assertIn(f"Dev: m-1 · effort {effort} · rating Hi/Lg", out)
            self.assertNotIn("WARNING", out)  # also: --effort wins over $CLAUDE_EFFORT=medium
        self.assertNotIn("WARNING", start("--risk", "Med", "--size", "Md"))
        out = start()
        self.assertIn("Dev: m-1 · effort medium · rating -/-", out)
        self.assertNotIn("WARNING", out)

    def test_model_registry_migrates_from_v3_without_replacing_existing_changes(self):
        self.run_cli("start", "--title", "Existing work", "--no-sync")
        with closing(cl.connect()) as con:
            con.executescript("DROP TABLE thread_models; PRAGMA user_version = 3;")
            cl._CONNECTIONS.remove(con)
        self.assertEqual(self.row()["title"], "Existing work")
        self.assertEqual(self.query("SELECT * FROM thread_models"), [])
        self.assertIn("thread_models_session", [r["name"] for r in self.query("PRAGMA index_list(thread_models)")])

    def test_sync_imports_thread_and_subagent_model_metadata_idempotently(self):
        base = Path(self.tmp.name)
        t3 = base / "t3" / "userdata" / "statev2.sqlite"
        t3.parent.mkdir(parents=True)
        with closing(sqlite3.connect(t3)) as source:
            source.executescript("""
                CREATE TABLE orchestration_v2_projection_provider_turns
                    (provider_turn_id, thread_id, provider_thread_id, run_attempt_id, started_at, payload_json);
                CREATE TABLE orchestration_v2_projection_provider_threads
                    (provider_thread_id, provider_session_id, provider_instance_id, payload_json, driver, provider);
                CREATE TABLE orchestration_v2_projection_run_attempts (attempt_id, run_id);
                CREATE TABLE orchestration_v2_projection_runs (run_id, payload_json);
                CREATE TABLE orchestration_v2_projection_subagents
                    (subagent_id, thread_id, provider_instance_id, origin, started_at, payload_json, driver, provider);
                INSERT INTO orchestration_v2_projection_provider_threads VALUES
                    ('p', 'opaque-p', 'custom-claude', '{"nativeThreadRef":{"nativeId":"claude-session"}}', 'claudeAgent', NULL),
                    ('q', 'opaque-q', 'custom-codex', '{"nativeThreadRef":{"nativeId":"codex-session"}}', 'codex', NULL);
                INSERT INTO orchestration_v2_projection_provider_turns VALUES
                    ('t1','thread-1','p','a','2026-01-01','{"turnTokenUsage":{"models":["claude-sonnet","claude-opus"]}}'),
                    ('t2','thread-1','q','b','2026-01-02','{"model":"gpt-codex"}'),
                    ('ignored','thread-2','q',NULL,'2026-01-03','{}');
                INSERT INTO orchestration_v2_projection_run_attempts VALUES ('a','r'), ('b','r2');
                INSERT INTO orchestration_v2_projection_runs VALUES
                    ('r','{"modelSelection":{"options":[{"id":"effort","value":"high"}]}}'),
                    ('r2','{"modelSelection":{"options":[{"id":"reasoningEffort","value":"medium"}]}}');
                INSERT INTO orchestration_v2_projection_subagents VALUES
                    ('s','thread-1','claudeAgent','provider_native','2026-01-01','{"model":"claude-haiku","prompt":"private"}', 'claudeAgent', NULL),
                    ('duplicate','thread-1','claudeAgent','app_owned','2026-01-01','{"model":"duplicate"}', NULL, 'claudeAgent');
            """)
        codex = base / "codex" / "sessions"
        codex.mkdir(parents=True)
        fixture = [
            {"type": "session_meta", "payload": {"id": "local", "model_provider": "openai"}},
            {"type": "turn_context", "payload": {"turn_id": "local-turn", "model": "gpt-local", "effort": "medium"}},
        ]
        overlap = [
            {"type": "session_meta", "payload": {"id": "codex-session", "model_provider": "openai"}},
            {"type": "turn_context", "payload": {"turn_id": "overlap", "model": "gpt-codex"}},
        ]
        (codex / "overlap.jsonl").write_text("\n".join(map(json.dumps, overlap)))
        (codex / "rollout.jsonl").write_text("\n".join(map(json.dumps, fixture)))
        self.run_cli("start", "--title", "Provider history", "--no-sync")
        with mock.patch.dict(os.environ, {"CHANGE_LEDGER_CODEX": str(codex.parent)}):
            self.run_cli("sync", "--no-roadmaps")
            self.run_cli("sync", "--no-roadmaps")
        with closing(cl.connect()) as con:
            con.executemany("INSERT INTO token_usage(session_id, change_id, models) VALUES (?, 1, ?)", [
                ("claude-session", '["claude-sonnet"]'),
                ("branch-only", '["claude-branch"]'),
            ])
            con.commit()
            rows = sorted((row["model"], row["requested_effort"]) for row in cl.thread_model_rows(con))
            cl._CONNECTIONS.remove(con)
        self.assertEqual(rows, [("claude-branch", None), ("claude-haiku", None), ("claude-opus", None),
                                ("claude-sonnet", None), ("gpt-codex", "medium"), ("gpt-local", "medium")])
        self.assertIn("anthropic | claude-branch", self.run_cli("stats"))
        self.assertIn("gpt-local", self.run_cli("thread-models"))
        self.assertIn("openai | gpt-codex", self.run_cli("stats"))
        self.assertNotIn("openai | gpt-local", self.run_cli("stats"))

    def test_model_history_keeps_the_start_and_reports_a_handoff(self):
        self.run_cli("start", "--title", "Work", "--model", "claude-sonnet-5-6")
        model_use = ("model-use", "--model", "gpt-6.2-sol", "--effort", "medium")
        self.run_cli(*model_use)
        self.run_cli(*model_use)
        self.run_cli("model-use", "--provider", "codex", "--model", "gpt-6.2-sol")
        self.assertEqual(self.row()["model"], "claude-sonnet-5-6")
        self.assertEqual(self.query(
            "SELECT actor, verdict, reason FROM events WHERE kind = 'model_use' ORDER BY id"
        ), [
            {"actor": "anthropic", "verdict": "claude-sonnet-5-6", "reason": "medium"},
            {"actor": "openai", "verdict": "gpt-6.2-sol", "reason": "medium"},
        ])
        self.assertIn("gpt-6.2-sol", self.run_cli("show", "1"))
        stats = self.run_cli("stats")
        self.assertIn("anthropic | claude-sonnet-5-6", stats)
        self.assertIn("openai | gpt-6.2-sol", stats)

    def test_start_warns_only_on_the_current_sessions_effort(self):
        self.run_cli("start", "--issue", "P1-04", "--title", "Reset", "--risk", "Hi", "--size", "Sm")
        os.environ.pop("CLAUDE_EFFORT")
        out = self.run_cli("start", "--issue", "P1-04", "--title", "Reset")  # reopened in a later session
        self.assertIn("already open", out)
        self.assertIn("effort medium (stored) · rating Hi/Sm", out)
        self.assertNotIn("WARNING", out)
        out = self.run_cli("start", "--title", "Other", "--risk", "Hi", "--new")
        self.assertIn("Dev: model unknown · effort unknown · rating Hi/-", out)
        self.assertNotIn("WARNING", out)

    def test_start_warns_on_a_hi_rating_from_the_roadmap(self):
        self.fake.files["ROADMAP.md"] = ROADMAP.replace("| Lo/- | Sm/- | Not started", "| Hi/- | Sm/- | Not started")
        out = self.run_cli("start", "--issue", "P1-04", "--title", "Password reset")
        self.assertIn("rating Hi/Sm", out)
        self.assertIn("WARNING: Hi risk on effort medium;", out)

    # ------------------------------------------------------------ token usage from transcripts

    def transcript(self, sid, entries, subagents=(), folder="-demo"):
        """Write a session's transcript (and its subagent transcripts) under the fake ~/.claude/projects."""
        d = Path(os.environ["CHANGE_LEDGER_TRANSCRIPTS"]) / folder
        (d / sid / "subagents").mkdir(parents=True, exist_ok=True)
        (d / f"{sid}.jsonl").write_text("".join(e if isinstance(e, str) else json.dumps(e) + "\n" for e in entries))
        for i, sub in enumerate(subagents):
            (d / sid / "subagents" / f"agent-{i}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in sub))

    def t3_db(self, threads):
        """A T3 state database that maps thread ids to the session ids in its payloads."""
        path = Path(os.environ["CHANGE_LEDGER_T3"]) / "userdata" / "statev2.sqlite"
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as con:
            con.execute("CREATE TABLE orchestration_v2_projection_provider_threads (thread_id TEXT, payload_json TEXT)")
            con.executemany("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?, ?)",
                            [(t, json.dumps({"providerSessionId": f"x:{sid}:y"})) for t, sid in threads.items()])
            con.commit()

    def test_tokens_match_sessions_to_changes_and_count_each_call_once(self):
        main_sid, renamed_sid, t3_sid, loose_sid = (f"{n}{n}{n}{n}{n}{n}{n}{n}-0000-4000-8000-00000000000{n}"
                                                    for n in "1234")
        repo, wt = str(self.repo), Path(self.tmp.name) / "t3" / "worktrees" / "demo" / "feat-new-1a2b"
        # 1: a change started on main, matched by the session id start records
        os.environ["CLAUDE_CODE_SESSION_ID"] = main_sid
        self.run_cli("start", "--issue", "P1-03", "--title", "Account signup", "--kind", "feat", "--no-sync",
                     "--risk", "Med", "--size", "Md")
        # 2: started with no session id on feat/old, renamed to feat/new before the PR: matched by branch
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        os.environ["T3CODE_THREAD_ID"] = "thread-2"
        self.git("checkout", "-q", "-b", "feat/old")
        self.run_cli("start", "--issue", "P1-04", "--title", "Password reset", "--no-sync")
        self.git("branch", "-m", "feat/new")
        self.run_cli("set", "--summary", "reset by email")  # the ledger follows the rename
        # 3: a change on main whose session only T3 knows
        self.git("checkout", "-q", "main")
        os.environ["T3CODE_THREAD_ID"] = "thread-3"
        self.run_cli("start", "--issue", "7.2", "--title", "Dependency updates", "--no-sync")
        self.t3_db({"thread-3": t3_sid})
        self.assertEqual([r["branch"] for r in self.query("SELECT branch FROM changes ORDER BY id")],
                         [None, "feat/new", None])  # the ledger keeps no default branch
        self.assertIsNone(self.query("SELECT sessions FROM changes WHERE id = 2")[0]["sessions"])

        def call(mid, branch, cwd, out=10, read=1000, write=100, inp=5, model="claude-opus-5-5", when="2099-01-01T10:00:00Z"):
            return {"type": "assistant", "timestamp": when, "cwd": cwd, "gitBranch": branch,
                    "message": {"id": mid, "model": model, "role": "assistant",
                                "content": [{"type": "text", "text": "SENTINEL-TRANSCRIPT-TEXT"}],
                                "usage": {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": read,
                                          "cache_creation_input_tokens": write}}}

        user = {"type": "user", "cwd": repo, "message": {"role": "user", "content": "SENTINEL-TRANSCRIPT-TEXT"}}
        self.transcript(main_sid, [user, call("m1", "main", repo, out=4), call("m1", "main", repo, out=10),
                                   call("m2", "main", repo)],
                        subagents=[[call("s1", "main", repo, model="claude-sonnet-5-5", read=2000, write=0, out=0, inp=0)]])
        self.transcript(renamed_sid, [call("r1", "feat/old", str(wt)), call("r2", "feat/new", str(wt))], folder="-t3-wt")
        self.transcript(t3_sid, [call("t1", "main", repo + "/.claude/worktrees/deps")], folder="-claude-wt")
        self.transcript(loose_sid, ['{"type": "assistant", not json\n', call("l1", "main", repo, read=7)])
        self.transcript("elsewhere", [call("e1", "main", "/somewhere/else")], folder="-else")
        self.fake.prs = []
        self.run_cli("sync", "--no-roadmaps")

        slices = {(r["session_id"], r["branch"]): r for r in self.query("SELECT * FROM token_usage")}
        self.assertEqual(slices[main_sid, "main"]["change_id"], 1)
        self.assertEqual(slices[renamed_sid, "feat/new"]["change_id"], 2)
        self.assertEqual(slices[renamed_sid, "feat/old"]["change_id"], 2)  # before the rename: same session
        self.assertEqual(slices[t3_sid, "main"]["change_id"], 3)
        self.assertIsNone(slices[loose_sid, "main"]["change_id"])  # main only, no id recorded: unattributed
        self.assertEqual(slices[loose_sid, "main"]["project"], "demo")
        self.assertIsNone(slices["elsewhere", "main"]["project"])
        r = self.row(1)
        # m1 twice counts once (its largest counts), m2 once, s1 from the subagent file
        self.assertEqual((r["token_calls"], r["tokens_output"], r["tokens_cache_read"], r["tokens_input"]), (3, 20, 4000, 10))
        self.assertEqual(r["tokens"], 20 + 4000 + 200 + 10)
        self.assertEqual(r["token_subagent_share"], round(2000 / 4230, 3))
        self.assertEqual(r["token_max_context"], 2000)
        self.assertEqual(json.loads(slices[main_sid, "main"]["models"]), ["claude-opus-5-5", "claude-sonnet-5-5"])
        self.assertEqual(self.row(2)["token_calls"], 2)
        show = self.run_cli("show", "1")
        self.assertIn("| Tokens | 4.2k (output 20, cache read 4.0k", show)
        self.assertIn("subagents 47%", show)
        self.assertIn("claude-sonnet-5-5", show)

        # counts only: no transcript text reaches the ledger
        for f in Path(self.tmp.name).glob("ledger.db*"):
            self.assertNotIn(b"SENTINEL-TRANSCRIPT-TEXT", f.read_bytes(), f.name)
            self.assertNotIn(b"/somewhere/else", f.read_bytes(), f.name)

        # re-syncing gives the same totals, whether the files changed or not
        before = self.query("SELECT * FROM token_usage ORDER BY session_id, branch")
        self.run_cli("sync", "--no-roadmaps")
        main_file = Path(os.environ["CHANGE_LEDGER_TRANSCRIPTS"]) / "-demo" / f"{main_sid}.jsonl"
        os.utime(main_file, (1, 1))
        self.run_cli("sync", "--no-roadmaps")
        after = self.query("SELECT * FROM token_usage ORDER BY session_id, branch")
        strip = lambda rows: [{k: v for k, v in x.items() if k != "id"} for x in rows]  # noqa: E731
        self.assertEqual(strip(after), strip(before))

        # a subagent file deleted while the main transcript stays: the slice does not shrink
        (Path(os.environ["CHANGE_LEDGER_TRANSCRIPTS"]) / "-demo" / main_sid / "subagents" / "agent-0.jsonl").unlink()
        self.run_cli("sync", "--no-roadmaps")
        self.assertEqual(self.row(1)["tokens"], 4230)

        # transcripts deleted (Claude Code's cleanupPeriodDays): the totals stay as last recorded
        for f in Path(os.environ["CHANGE_LEDGER_TRANSCRIPTS"]).rglob("*.jsonl"):
            f.unlink()
        self.run_cli("sync", "--no-roadmaps")
        self.assertEqual(self.row(1)["tokens"], 4230)
        self.assertEqual(self.row(3)["token_calls"], 1)

        stats = self.run_cli("stats")
        self.assertIn("### Tokens per change", stats)
        self.assertIn("| Expected rating | Med/Md | 1 | 4.2k |", stats)
        self.assertIn("| Review rounds | 0 | 3 |", stats)
        self.assertIn("| demo | 1 | 122 |", stats)  # the unattributed session
        report = cl.report_data(cl.connect())
        self.assertEqual(report["changes"][-1]["tokens"], 4230)

    def test_one_session_that_serves_two_changes_splits_by_branch(self):
        sid = "bbbbbbbb-0000-4000-8000-000000000000"
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid
        self.git("checkout", "-q", "-b", "feat/a")
        self.run_cli("start", "--issue", "P1-03", "--title", "First", "--no-sync")
        self.git("checkout", "-q", "-b", "feat/b")
        self.run_cli("start", "--issue", "P1-04", "--title", "Second", "--no-sync")

        def call(mid, branch, out):
            return {"type": "assistant", "cwd": str(self.repo), "gitBranch": branch, "timestamp": "2099-01-01T00:00:00Z",
                    "message": {"id": mid, "usage": {"output_tokens": out}}}

        self.transcript(sid, [call("a1", "main", 1), call("a2", "feat/a", 10), call("b1", "feat/b", 100)])
        self.run_cli("sync", "--no-roadmaps")
        self.assertEqual((self.row(1)["tokens"], self.row(2)["tokens"]), (10, 101))  # main goes to the newest

    def test_a_change_without_transcripts_says_so(self):
        self.run_cli("start", "--issue", "P1-03", "--title", "Account signup", "--no-sync")
        self.fake.prs = [node(5, "feat(P1-03): signup", "main", created=-2)]
        self.run_cli("sync", "--no-roadmaps")
        self.run_cli("set", "--pr", "5")
        self.assertIn("none recorded", self.run_cli("show", "1"))
        self.assertIn("1 agent changes with a PR but no token data", self.run_cli("stats"))

    def test_token_sync_stays_on_the_machine(self):
        """The transcript path runs no subprocess and opens no socket: patched to fail, sync_tokens still works."""
        os.environ["CLAUDE_CODE_SESSION_ID"] = "aaaaaaaa-0000-4000-8000-000000000000"
        self.run_cli("start", "--issue", "P1-03", "--title", "Account signup", "--no-sync")
        self.t3_db({"thread-1": "aaaaaaaa-0000-4000-8000-000000000000"})
        self.transcript("aaaaaaaa-0000-4000-8000-000000000000",
                        [{"type": "assistant", "cwd": str(self.repo), "gitBranch": "main",
                          "message": {"id": "m1", "usage": {"output_tokens": 3}}}])
        boom = mock.Mock(side_effect=AssertionError("no process or network on the token path"))
        with mock.patch.object(subprocess, "run", boom), mock.patch.object(subprocess, "Popen", boom), \
                mock.patch("socket.socket", boom), mock.patch("socket.create_connection", boom):
            with closing(cl.connect()) as con:
                cl._CONNECTIONS.remove(con)
                self.assertEqual(cl.sync_tokens(con), (1, 1))
        boom.assert_not_called()
        self.assertEqual(self.row(1)["tokens"], 3)

    def test_t3_lookup_survives_a_missing_or_changed_database(self):
        self.assertEqual(cl.t3_sessions(), {})  # no T3 at all
        path = Path(os.environ["CHANGE_LEDGER_T3"]) / "userdata" / "statev2.sqlite"
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as con:
            con.execute("CREATE TABLE something_else (x TEXT)")
            con.commit()
        self.assertEqual(cl.t3_sessions(), {})  # T3 changed its schema: no mapping, no error
        path.write_bytes(b"not a database")
        self.assertEqual(cl.t3_sessions(), {})


    def test_wrong_types_in_a_transcript_are_ignored(self):
        path = Path(self.tmp.name) / "odd.jsonl"
        path.write_text("\n".join(json.dumps(e) for e in [
            ["assistant"], {"type": "assistant", "message": "text"},
            {"type": "assistant", "cwd": 7, "gitBranch": None, "timestamp": "never",
             "message": {"id": "a", "model": 5, "usage": {"output_tokens": "9", "input_tokens": True,
                                                          "cache_read_input_tokens": -4, "cache_creation_input_tokens": 2}}},
        ]) + "\n{\"type\": \"assistant\" broken\n")
        calls = {}
        self.assertEqual(cl.read_transcript(path, calls, subagent=False), 1)  # the broken line
        self.assertEqual(calls, {"a": {"fresh_input": 0, "output": 0, "cache_read": 0, "cache_write": 2, "subagent": False,
                                       "cwd": None, "branch": None, "model": None, "ts": None}})

    def test_a_version_2_ledger_gains_sessions_and_token_counts(self):
        path = Path(self.tmp.name) / "v2.db"
        with closing(sqlite3.connect(path)) as con:
            con.executescript(cl.SCHEMA)
            con.executescript("DROP TABLE token_sessions; DROP TABLE token_usage; ALTER TABLE changes DROP COLUMN sessions; "
                              "PRAGMA user_version = 2;")
        with closing(cl.connect(path)) as con:
            cl._CONNECTIONS.remove(con)
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], cl.SCHEMA_VERSION)
            self.assertIn("sessions", [c[1] for c in con.execute("PRAGMA table_info(changes)")])
            self.assertIn("tokens", [c[1] for c in con.execute("PRAGMA table_info(v_changes)")])
            con.execute("SELECT * FROM token_sessions, token_usage").fetchall()

    def test_report_escapes_the_payload(self):
        self.run_cli("start", "--title", "</script><b>x</b> & more")
        out = Path(self.tmp.name) / "report.html"
        self.run_cli("report", "--out", str(out))
        html = out.read_text(encoding="utf-8")
        payload = html.split('<script id="ledger-data" type="application/json">', 1)[1].split("</script>", 1)[0]
        self.assertNotIn("<", payload)
        self.assertEqual(json.loads(payload)["changes"][0]["title"], "</script><b>x</b> & more")


# ---------------------------------------------------------------- epics framework

EPICS_AGENTS = ("## Agent workflow\n\n- **Profile:** reviewed\n- **Framework:** epics\n- **ID prefix:** DEM\n"
                "- **Hi areas:** deploy, agent-ci\n- **Extra labels:** dependencies\n")


class EpicsGh(FakeGh):
    """FakeGh plus a small GitHub: issues with labels, milestones, sub-issues, dependencies and comments,
    answering the epics GraphQL queries and the REST writes `gh api -X` makes."""

    def __init__(self):
        super().__init__()
        self.files["AGENTS.md"] = EPICS_AGENTS
        self.gl = {}  # label name -> {"color", "description"}
        self.ms = {}  # milestone number -> {"title", "state", "due", "description"}
        self.gi = {}  # issue number -> record
        self.fail_deps = self.fail_subs = False

    def label(self, name, color="ededed", description=""):
        self.gl[name] = {"color": color, "description": description}

    def milestone(self, title, state="OPEN"):
        n = max(self.ms, default=0) + 1
        self.ms[n] = {"title": title, "state": state, "due": None, "description": ""}
        return n

    def add(self, number, title, state="OPEN", reason=None, labels=(), body="", milestone=None, parent=None,
            linked_pr=False, closer=None, comments=()):
        self.gi[number] = {"number": number, "title": title, "state": state,
                           "reason": reason or ("COMPLETED" if state == "CLOSED" else None), "labels": list(labels),
                           "body": body, "milestone": milestone, "parent": parent, "blocked": [], "linked_pr": linked_pr,
                           "closer": closer, "comments": list(comments)}
        for x in labels:
            self.gl.setdefault(x, {"color": "ededed", "description": ""})

    def node(self, i, rich=False):
        m = self.ms.get(i["milestone"]) if i["milestone"] else None
        p = self.gi.get(i["parent"]) if i["parent"] else None
        subs = [x for x in self.gi.values() if x["parent"] == i["number"]]
        out = {"id": f"I_{i['number']}", "databaseId": 1000 + i["number"], "number": i["number"], "title": i["title"],
               "body": i["body"], "state": i["state"], "stateReason": i["reason"],
               "labels": {"nodes": [{"name": x} for x in i["labels"]]},
               "milestone": {"number": i["milestone"], "title": m["title"], "state": m["state"]} if m else None,
               "parent": {"number": p["number"], "state": p["state"]} if p else None,
               "subIssues": {"nodes": [{"number": x["number"], "state": x["state"]} for x in subs]},
               "blockedBy": {"nodes": [{"number": b} for b in i["blocked"]]},
               "linkedPrs": {"totalCount": 1 if i["linked_pr"] else 0},
               "closedEvents": {"nodes": [{"closer": {"__typename": i["closer"]}}] if i["closer"] else []},
               "comments": {"nodes": [{"body": c} for c in i["comments"]]}}
        if rich and p:
            psubs = [x for x in self.gi.values() if x["parent"] == p["number"]]
            out["parent"] = {"number": p["number"], "title": p["title"], "state": p["state"],
                             "subIssues": {"nodes": [{"number": x["number"], "state": x["state"]} for x in psubs]}}
        if rich and m:
            members = [x for x in self.gi.values() if x["milestone"] == i["milestone"]]
            out["milestone"] = {"number": i["milestone"], "title": m["title"], "state": m["state"],
                                "open": {"totalCount": 0, "nodes": [{"number": x["number"]} for x in members
                                                                    if x["state"] == "OPEN"]},
                                "closed": {"totalCount": sum(1 for x in members if x["state"] == "CLOSED")}}
        return out

    def by_db(self, db):
        return self.gi[int(db) - 1000]

    def __call__(self, args, timeout=120, retries=1):
        if args[:2] == ["api", "graphql"]:
            fields = dict(a.split("=", 1) for a in args[3::2])
            query = fields["query"]
            if "issues(first: 50" in query:
                self.calls.append(args)
                return json.dumps({"data": {"repository": {
                    "issues": {"pageInfo": {"hasNextPage": False, "endCursor": None},
                               "nodes": [self.node(i) for _, i in sorted(self.gi.items())]},
                    "milestones": {"nodes": [{"number": n, "title": m["title"], "state": m["state"],
                                              "dueOn": f"{m['due']}T00:00:00Z" if m["due"] else None,
                                              "description": m["description"]} for n, m in self.ms.items()]},
                    "labels": {"nodes": [{"name": k, **v} for k, v in self.gl.items()]}}}})
            if "issue(number: $number)" in query:
                self.calls.append(args)
                i = self.gi.get(int(fields["number"]))
                return json.dumps({"data": {"repository": {"issue": self.node(i, rich=True) if i else None}}})
        if args[:2] == ["api", "-X"]:
            self.calls.append(args)
            return self.rest(args)
        search = args[args.index("--search") + 1] if "--search" in args else ""
        if args[:2] == ["issue", "list"] and search.endswith(" in:comments"):
            text = search.rsplit(" in:", 1)[0].strip('"')
            return json.dumps([{"number": i["number"], "title": i["title"], "state": i["state"]}
                               for i in self.gi.values() if any(text in c for c in i["comments"])])
        if args[:2] == ["issue", "list"] and self.gi:
            self.issues = [{"number": i["number"], "title": i["title"], "state": i["state"], "labels": []}
                           for i in self.gi.values()]
        return super().__call__(args, timeout, retries)

    def rest(self, args):
        from urllib.parse import unquote
        method, path = args[2], args[3].split("repos/acme/demo/", 1)[1]
        f, raw = {}, {}
        for flag, kv in zip(args[4::2], args[5::2]):
            k, v = kv.split("=", 1)
            (f if flag == "-f" else raw).setdefault(k, []).append(v)

        def one(d, k):
            return d.get(k, [None])[0]
        parts = path.split("/")
        if parts[0] == "labels":
            if method == "POST":
                self.gl[one(f, "name")] = {"color": one(f, "color"), "description": one(f, "description")}
                return "{}"
            name = unquote(parts[1])
            if method == "DELETE":
                del self.gl[name]
                for i in self.gi.values():
                    i["labels"] = [x for x in i["labels"] if x != name]
                return ""
            label = self.gl.pop(name)
            new = one(f, "new_name") or name
            label.update({k: one(f, k) for k in ("color", "description") if k in f})
            self.gl[new] = label
            for i in self.gi.values():
                i["labels"] = [new if x == name else x for x in i["labels"]]
            return "{}"
        if parts[0] == "milestones":
            if method == "POST":
                n = self.milestone(one(f, "title"), one(f, "state").upper())
                self.ms[n].update(due=(one(f, "due_on") or "")[:10] or None, description=one(f, "description") or "")
                return json.dumps({"number": n})
            m = self.ms[int(parts[1])]
            for k, v in f.items():
                key = {"due_on": "due"}.get(k, k)
                m[key] = v[0][:10] if k == "due_on" else v[0].upper() if k == "state" else v[0]
            return "{}"
        if parts == ["issues"]:
            n = max(self.gi, default=0) + 1
            self.add(n, one(f, "title"), labels=f.get("labels[]", []), body=one(f, "body") or "",
                     milestone=int(one(raw, "milestone")) if one(raw, "milestone") else None)
            return json.dumps({"number": n, "id": 1000 + n, "html_url": f"https://github.com/acme/demo/issues/{n}"})
        i = self.gi[int(parts[1])]
        if len(parts) == 2:
            for k in ("title", "body"):
                if k in f:
                    i[k] = one(f, k)
            if "state" in f:
                i["state"] = one(f, "state").upper()
            if "milestone" in raw:
                i["milestone"] = None if one(raw, "milestone") == "null" else int(one(raw, "milestone"))
            return "{}"
        if parts[2] == "labels":
            if method == "POST":
                i["labels"] += [x for x in f["labels[]"] if x not in i["labels"]]
            else:
                i["labels"].remove(unquote(parts[3]))
            return "[]"
        if parts[2] == "comments":
            i["comments"].append(one(f, "body"))
            return "{}"
        if parts[2] == "sub_issues":
            if self.fail_subs:
                raise cl.GhError("gh: Not Found (HTTP 404)")
            self.by_db(one(raw, "sub_issue_id"))["parent"] = i["number"]
            return "{}"
        if parts[2:] == ["dependencies", "blocked_by"]:
            if self.fail_deps:
                raise cl.GhError("gh: Not Found (HTTP 404)")
            i["blocked"].append(self.by_db(one(raw, "issue_id"))["number"])
            return "{}"
        raise AssertionError(f"unexpected REST call {args}")

    def rest_writes(self):
        return [c for c in self.calls if c[:2] == ["api", "-X"]]


PLAN = """# Epics migration: acme/demo

- **Repo:** acme/demo
- **Prefix:** DEM
- **Hi areas:** deploy, agent-ci
- **Extra labels:** dependencies

## 1. Summary

Prose the tool ignores.

## 3. Labels

| Action | Label | New name | Issues |
| --- | --- | --- | --- |
| rename | bug | type:fix | 1 |
| delete | enhancement | | 0 |
| keep | dependencies | | 0 |

## 4. Milestones

| Action | Title | New title | State | Due | Value delivered |
| --- | --- | --- | --- | --- | --- |
| rename | Phase 1 | v0.2.0 Accounts live | open | 2027-01-31 | People can sign up |
| create | v0.1.0 Prototype | | closed | | First build |

## 5. Epics

| Slug | Issue | Title | Definition |
| --- | --- | --- | --- |
| accounts | #7 | Accounts | Who can sign in \\| and how |
| ops | new | Ops | How the app runs in production |

## 6. Issues

| Issue | Action | Title | Epic | Type | Risk | Size | Hi | Milestone | Blocked by | Commit | Into | Body | Comment |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| #1 | keep | | accounts | fix | Med | Sm | | v0.2.0 Accounts live | | | | roadmap | |
| #2 | keep | | accounts | planned | Lo | Sm | | v0.1.0 Prototype | | | | | |
| #8 | later | | ops | infrastructure | Hi | Md | deploy | - | #1 | | | roadmap | |
| #4 | merge | | | | | | | | | | #1 | | Same outcome as #1 |
| #5 | not-planned | | | | | | | | | | | | Obsolete: replaced by #1 |
| #3 | completed | | accounts | maintenance | Lo | Sm | | v0.1.0 Prototype | | SHA | | | |
| #6 | flag | | | | | | | | | | | | Closed with no PR or commit: keep or not planned? |
"""

OLD_ROADMAP = """# Roadmap

| ID | Title | Expected/Seen Risk | Expected/Seen Size | Status | Acceptance |
| --- | --- | --- | --- | --- | --- |
| P1-01 | Signup | Med/- | Sm/- | Planned | Users sign up by email |
| P1-02 | Reset password | Lo/Lo | Sm/Sm | Delivered | Reset by email |
| P1-06 | Unclear | Lo/- | Sm/- | Delivered | — |
| P1-08 | Deploy pipeline | Hi/- | Md/- | Planned | Deploys on merge |
"""


class EpicsParsing(unittest.TestCase):
    def test_new_and_legacy_ids(self):
        for token, want in (("PLT-57", "PLT-57"), ("hub-12345", "HUB-12345"), ("ACO-1", "ACO-1"), ("P1-03", "P1-03"),
                            ("7.2", "7.2"), ("ADR-001", None), ("plt-", None)):
            self.assertEqual(cl.norm_issue(token), want, token)
        self.assertEqual(cl.issue_of("feat: cache decks", "feat/plt-57-cache-decks"), "PLT-57")
        self.assertEqual(cl.issue_of("fix(ODP-1234): grain", None), "ODP-1234")
        for branch in ("fix/node-18-upgrade", "feat/http-2-support", "feat/iso-8601-dates", "feat/utf-8-names"):
            self.assertIsNone(cl.issue_of("chore: x", branch), branch)

    def test_block_lines_and_the_none_default(self):
        b = cl.parse_block(EPICS_AGENTS + "- **Release notes:** src/data/changelog.js, pt-BR\n")
        self.assertEqual((b["framework"], b["prefix"], b["hi_areas"], b["release_notes"], b["extra_labels"]),
                         ("epics", "DEM", ["deploy", "agent-ci"], ("src/data/changelog.js", "pt-BR"), ["dependencies"]))
        self.assertEqual(cl.parse_block("- **Profile:** solo\n")["framework"], "none")
        self.assertEqual(cl.parse_block("- **Framework:** `phases`\n")["framework"], "phases")
        self.assertEqual(cl.parse_block("- **Framework:** kanban\n")["framework"], "none")
        self.assertTrue(cl.parse_block("- **Framework:** phase\n")["framework_invalid"])
        self.assertIsNone(cl.parse_block("- **ID prefix:** WEB\n")["prefix"])  # a word never read as an ID
        self.assertTrue(any("WEB is a word" in e for e in cl.parse_plan(PLAN.replace("**Prefix:** DEM", "**Prefix:** WEB"))[1]))
        self.assertFalse(cl.parse_block("")["framework_invalid"])
        self.assertEqual(cl.parse_block("- **Hi areas:** Bad Area, ok-one\n")["hi_areas"], ["ok-one"])
        self.assertEqual(cl.parse_block("")["release_notes"], ("CHANGELOG.md", "English"))

    def test_parse_plan_tables_and_errors(self):
        plan, errors = cl.parse_plan(PLAN)
        self.assertEqual(errors, [])
        self.assertEqual(plan["header"]["prefix"], "DEM")
        self.assertEqual([r["Issue"] for r in plan["issues"]][:3], ["#1", "#2", "#8"])
        self.assertEqual(plan["epics"][0]["Definition"], "Who can sign in | and how")  # \| unescaped
        broken = PLAN.replace("| Action | Label | New name | Issues |", "| Action | Label | Issues |")
        broken = broken.replace("- **Prefix:** DEM", "- **Prefix:** demo").replace("## 5. Epics", "## 5. Areas")
        _, errors = cl.parse_plan(broken)
        self.assertTrue(any(e.startswith("V1") and "Prefix" in e for e in errors), errors)
        self.assertTrue(any(e.startswith("V2") and "labels columns" in e for e in errors), errors)
        self.assertTrue(any(e.startswith("V2") and "Epics" in e for e in errors), errors)

    def test_desired_title_replaces_legacy_ids(self):
        def mk(title):
            return {"number": 4, "title": title}
        self.assertEqual(cl.desired_title(mk("P1-03: Signup"), "", "DEM"), "DEM-4: Signup")
        self.assertEqual(cl.desired_title(mk("7.2 Export"), "", "DEM", {"7.2"}), "DEM-4: Export")  # known legacy ID
        self.assertEqual(cl.desired_title(mk("7.2 Export"), "", "DEM"), "DEM-4: 7.2 Export")  # unknown: text
        self.assertEqual(cl.desired_title(mk("Node-18 upgrade"), "", "DEM"), "DEM-4: Node-18 upgrade")  # not an ID
        self.assertEqual(cl.desired_title(mk("Fix typo"), "", "DEM"), "DEM-4: Fix typo")
        self.assertEqual(cl.desired_title(mk("DEM-4: Done"), "", "DEM"), "DEM-4: Done")
        self.assertEqual(cl.desired_title(mk("P1-03: Signup"), "Email signup", "DEM"), "DEM-4: Email signup")
        self.assertEqual(cl.former_id({"comments": ["Formerly P1-03: the ID before\n\n<!-- epics-migrate:formerly -->"]}),
                         "P1-03")
        self.assertIsNone(cl.former_id({"comments": ["Formerly P1-03: typed by a person"]}))  # no marker


def clean_state():
    """A repo with zero drift: one epic (#1), one milestone, work issues open, later and closed."""
    gh = EpicsGh()
    for name in cl.scheme_labels(["accounts"], ["deploy", "agent-ci"]):
        gh.label(name)
    m = gh.milestone("v0.2.0 Accounts live")
    gh.add(1, "DEM-1: Accounts", labels=["epic", "epic:accounts"], body="see docs/epics/accounts.md")
    gh.add(2, "DEM-2: Signup", labels=["epic:accounts", "type:planned", "risk:Med", "size:Sm"], milestone=m, parent=1,
           body="## Scope\n\nx\n\n## Acceptance\n\n- y")
    gh.add(3, "DEM-3: Deploy", labels=["epic:accounts", "type:infrastructure", "risk:Hi", "size:Md", "hi:deploy"],
           parent=1, body="## Scope\n\nx\n\n## Acceptance\n\n- y")
    gh.add(4, "DEM-4: Old", state="CLOSED", labels=["epic:accounts", "type:fix", "risk:Lo", "size:Sm"],
           milestone=m, parent=1, linked_pr=True)
    gh.add(5, "DEM-5: Dupe", state="CLOSED", reason="NOT_PLANNED")
    roadmap = ("# Roadmap\n\n## Epics\n\n| Epic | Issue | Doc |\n| --- | --- | --- |\n"
               "| accounts | [DEM-1](https://github.com/acme/demo/issues/1) | x |\n\n"
               "| ID | Title | Epic | Type | Milestone | Expected/Seen Risk | Expected/Seen Size | Status |\n"
               "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
               "| DEM-2 | Signup | accounts | planned | v0.2.0 Accounts live | Med/- | Sm/- | Planned |\n"
               "| DEM-3 | Deploy | accounts | infrastructure | - | Hi/- | Md/- | Planned |\n"
               "| DEM-4 | Old | accounts | fix | v0.2.0 Accounts live | Lo/Lo | Sm/Sm | Delivered |\n")
    return gh, roadmap


def state_of(gh):
    real, cl.gh = cl.gh, gh
    try:
        return cl.fetch_repo_state("acme/demo")
    finally:
        cl.gh = real


class EpicsDrift(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.top = Path(self.tmp.name)
        (self.top / "docs" / "epics").mkdir(parents=True)
        (self.top / "docs" / "epics" / "accounts.md").write_text("# Accounts\n")
        self.block = cl.parse_block(EPICS_AGENTS)

    def tearDown(self):
        self.tmp.cleanup()

    def drift(self, gh, roadmap):
        return {k: v for k, v in cl.epics_drift(self.block, state_of(gh), roadmap, self.top).items() if v}

    def test_clean_repo_has_zero_drift(self):
        gh, roadmap = clean_state()
        self.assertEqual(self.drift(gh, roadmap), {})

    def test_each_check_fires(self):
        gh, roadmap = clean_state()
        for title in ("Two", "Three", "Four"):
            gh.milestone(title)  # D1: four open
        gh.gi[2]["labels"] = ["epic:accounts", "epic:other", "type:planned", "type:fix", "risk:Med"]  # D3 D5 D6
        gh.gi[3]["labels"] = ["epic:accounts", "type:infrastructure", "risk:Hi", "size:Md", "hi:cloud"]  # D7
        gh.gi[3]["parent"] = None  # D4
        gh.gi[3]["body"] = "no headings"  # D15
        gh.add(6, "DEM-6: Closed quietly", state="CLOSED", labels=["epic:accounts", "type:fix", "risk:Lo", "size:Sm"],
               parent=1)  # D2 (closed, no milestone), D8, D10 (no row)
        gh.add(7, "Untitled thing", labels=["epic:accounts", "type:fix", "risk:Lo", "size:Sm"], parent=1,
               milestone=1, body="## Scope\n\n## Acceptance\n")  # D9
        gh.add(8, "DEM-2: Second with the same ID", labels=["epic:accounts", "type:fix", "risk:Lo", "size:Sm"],
               parent=1, milestone=1, body="## Scope\n\n## Acceptance\n")  # D14
        gh.label("wontfix")  # D11
        gh.gi[1]["body"] = ""  # D12
        roadmap += "| DEM-99 | Gone | accounts | fix | - | Lo/- | Sm/- | Planned |\n\n## Suggested order\n\n1. DEM-2\n"
        gh.gi[4]["title"] = "P1-04: Old"  # D9: a legacy ID left after the migration
        found = self.drift(gh, roadmap)
        self.assertIn(["#4", "title starts with P1-04, not DEM-4"], found["D9"])
        for key in ("D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10", "D11", "D12", "D13", "D14", "D15"):
            self.assertIn(key, found, key)
        self.assertIn(["DEM-99", "roadmap row with no GitHub issue"], found["D9"])

    def test_closing_commit_or_migration_comment_is_not_d8(self):
        gh, roadmap = clean_state()
        gh.gi[4]["linked_pr"] = False
        self.assertIn("D8", self.drift(gh, roadmap))
        gh.gi[4]["comments"] = ["Completed in 1a2b3c4\n\n<!-- epics-migrate:completed -->"]
        self.assertNotIn("D8", self.drift(gh, roadmap))
        gh.gi[4]["comments"], gh.gi[4]["closer"] = [], "Commit"
        self.assertNotIn("D8", self.drift(gh, roadmap))


class EpicsFlow(FlowBase):
    def setUp(self):
        super().setUp()
        self.fake = EpicsGh()
        cl.gh = self.fake
        (self.repo / "AGENTS.md").write_text(EPICS_AGENTS)
        self.sha = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"], capture_output=True,
                                  text=True, check=True).stdout.strip()[:10]

    def run_failing(self, *argv):
        err, out = io.StringIO(), io.StringIO()
        with mock.patch("sys.stderr", err), redirect_stdout(out), self.assertRaises(SystemExit):
            cl.main(list(argv))
        return err.getvalue() + out.getvalue()

    def seed_migration(self):
        g = self.fake
        for name in ("bug", "enhancement", "phase:P1", "dependencies"):
            g.label(name)
        g.label("risk:Lo", "000000")  # wrong colour: migrate sets the scheme's
        g.label("type:fix", "d73a4a", "Something does not work as intended")
        g.milestone("Phase 1")
        g.add(1, "P1-01: Signup", labels=["phase:P1", "bug"], body="Old notes")
        g.add(2, "P1-02: Reset password", state="CLOSED", labels=["phase:P1"], linked_pr=True)
        g.add(3, "Fix typo", state="CLOSED")
        g.add(4, "P1-04: Signup again", labels=["enhancement"])
        g.add(5, "P1-05: Old idea")
        g.add(6, "P1-06: Unclear", state="CLOSED")
        g.add(7, "Tracking: Accounts", labels=["phase:P1"])
        g.add(8, "P1-08: Deploy pipeline")
        g.add(9, "P1-09: Dropped", state="CLOSED", reason="NOT_PLANNED")
        (self.repo / "docs" / "history").mkdir(parents=True)
        (self.repo / "docs" / "history" / "ROADMAP-phases.md").write_text(OLD_ROADMAP)
        plan = self.repo / "docs" / "history" / "epics-migration.md"
        plan.write_text(PLAN.replace("SHA", self.sha))
        return plan

    def test_migrate_dry_run_then_apply_then_nothing_to_do(self):
        self.seed_migration()
        out = self.run_cli("migrate", "--plan", "docs/history/epics-migration.md")
        self.assertEqual(self.fake.rest_writes(), [])  # the dry run writes nothing
        self.assertIn("create epic issue \"DEM-<n>: Ops\"", out)
        self.assertIn("gh issue close 4 -R acme/demo --reason \"not planned\"", out)
        self.assertIn("gh issue close 5 -R acme/demo --reason \"not planned\"", out)
        self.assertIn("0 errors; run again with --yes", out)
        out = self.run_cli("migrate", "--plan", "docs/history/epics-migration.md", "--yes")
        g = self.fake.gi
        ops = max(g)  # the new epic
        self.assertEqual(g[ops]["title"], f"DEM-{ops}: Ops")
        self.assertEqual(sorted(g[ops]["labels"]), ["epic", "epic:ops"])
        self.assertEqual(g[7]["title"], "DEM-7: Accounts")
        self.assertIn("docs/epics/accounts.md", g[7]["body"])
        self.assertEqual(sorted(g[7]["labels"]), ["epic", "epic:accounts"])
        self.assertEqual(sorted(g[1]["labels"]), ["epic:accounts", "risk:Med", "size:Sm", "type:fix"])  # bug -> type:fix
        self.assertEqual((g[1]["parent"], self.fake.ms[g[1]["milestone"]]["title"]), (7, "v0.2.0 Accounts live"))
        self.assertTrue(g[1]["body"].startswith("## Scope\n\nSignup\n\n## Acceptance\n\nUsers sign up by email"))
        self.assertIn("## Notes\n\nOld notes", g[1]["body"])
        self.assertEqual((g[8]["milestone"], g[8]["parent"], g[8]["blocked"]), (None, ops, [1]))
        self.assertIn("hi:deploy", g[8]["labels"])
        self.assertEqual(g[3]["title"], "DEM-3: Fix typo")
        self.assertEqual((g[1]["title"], g[8]["title"]), ("DEM-1: Signup", "DEM-8: Deploy pipeline"))  # new IDs
        self.assertTrue(any(c.startswith("Formerly P1-01: ") for c in g[1]["comments"]))
        self.assertFalse(any(c.startswith("Formerly") for c in g[3]["comments"]))  # had no ID
        self.assertEqual(g[4]["title"], "P1-04: Signup again")  # a merge row is closed by Filipe, not retitled
        self.assertTrue(any(c.startswith(f"Completed in {self.sha}") for c in g[3]["comments"]))
        self.assertTrue(any(c.startswith("Merged into #1: Same outcome") for c in g[4]["comments"]))
        self.assertTrue(any(c.startswith("Absorbs #4.") for c in g[1]["comments"]))
        self.assertIn("needs:filipe", g[6]["labels"])
        self.assertEqual((g[4]["state"], g[5]["state"]), ("OPEN", "OPEN"))  # migrate closes nothing
        for gone in ("bug", "enhancement", "phase:P1"):
            self.assertNotIn(gone, self.fake.gl)
        self.assertEqual(self.fake.gl["risk:Lo"]["color"], "c2e0c6")
        titles = {m["title"]: m["state"] for m in self.fake.ms.values()}
        self.assertEqual(titles, {"v0.2.0 Accounts live": "OPEN", "v0.1.0 Prototype": "CLOSED"})
        self.assertIn("for Filipe to run", out)
        before = len(self.fake.rest_writes())
        self.assertIn("nothing to do", self.run_cli("migrate", "--plan", "docs/history/epics-migration.md"))
        self.run_cli("migrate", "--plan", "docs/history/epics-migration.md", "--yes")
        self.assertEqual(len(self.fake.rest_writes()), before)  # a re-run writes nothing
        # a change started under its legacy ID before the migration still finds its issue
        self.assertIn("GitHub issue: #1 (open)", self.run_cli("start", "--issue", "P1-01", "--title", "Signup"))

    def test_migrate_validation_stops_before_any_write(self):
        plan = self.seed_migration()
        text = plan.read_text()
        text = text.replace("| #2 | keep |", "| #2 | later |")  # V4: later on a closed issue
        text = text.replace("| Hi | Md | deploy |", "| Hi | Md | |")  # V6: Hi without an area
        text = text.replace("| #5 | not-planned | | | | | | | | | | | | Obsolete: replaced by #1 |\n", "")  # V3
        text = text.replace("| #4 | merge | | | | | | | | | | #1 |", "| #4 | merge | | | | | | | | | | #5 |")  # V12
        self.fake.label("question")  # V10: on GitHub, not in the scheme, not in the Labels table
        text = text.replace("| keep | dependencies | | 0 |", "| keep | dependencies | | 0 |\n| delete | needs:filipe | | 0 |")
        text = text.replace("| #1 | keep | | accounts | fix | Med | Sm | | v0.2.0 Accounts live | | | | roadmap | |",
                            "| #1 | keep | | accounts | fix | Med | Sm | | v0.2.0 Accounts live | | | | ../../secret.md | |")  # V15
        for title in ("Two", "Three", "Four"):  # V9
            text = text.replace("| create | v0.1.0 Prototype |", f"| create | {title} | | open | | x |\n| create | v0.1.0 Prototype |", 1)
        plan.write_text(text)
        self.fake.gi[8]["title"] = "P1-01: Deploy pipeline"  # V14: a legacy ID on two issues
        self.fake.gi[2]["title"] = "Fix-12: Reset password"  # W4: ID-shaped, not in the old roadmap
        old = self.repo / "docs" / "history" / "ROADMAP-phases.md"
        old.write_text(old.read_text() + "| DEM-3 | Clash | Lo/- | Sm/- | Planned | x |\n")  # V14: prefix-shaped
        report = self.run_failing("migrate", "--plan", str(plan))
        for rule in ("V14 IDs: legacy ID P1-01 is on #1, #8", "V14 IDs: docs/history/ROADMAP-phases.md has DEM-3",
                     "W4 #2 title starts with 'FIX-12'"):
            self.assertIn(rule, report)
        for rule in ("V3 coverage: #5 has no row", "V4 action: #2", "V6 values: #8", "V9 horizon",
                     "V10 labels: 'question' is neither", "V12 links: #4 merges into #5",
                     "V10 labels: 'needs:filipe' is a scheme label", "V15 bodies: #1 Body file must be docs/history/issue-bodies/1.md, not '../../secret.md'"):
            self.assertIn(rule, report)
        self.assertEqual(self.fake.rest_writes(), [])

    def test_dependency_fallback_and_sub_issue_failure(self):
        self.seed_migration()
        self.fake.fail_deps = True
        self.run_cli("migrate", "--plan", "docs/history/epics-migration.md", "--yes")
        self.assertIn("Depends on: #1", self.fake.gi[8]["body"])
        self.assertEqual(self.fake.gi[8]["blocked"], [])
        self.fake.gi[1]["parent"] = None
        self.fake.fail_subs = True
        self.assertIn("failed: #1: parent", self.run_failing("migrate", "--plan", "docs/history/epics-migration.md", "--yes"))

    def epic_repo(self):
        g = self.fake
        for name in cl.scheme_labels(["accounts"], ["deploy", "agent-ci"]):
            g.label(name)
        m = g.milestone("v0.2.0 Accounts live")
        g.add(1, "DEM-1: Accounts", labels=["epic", "epic:accounts"], body="docs/epics/accounts.md")
        g.add(2, "DEM-2: Signup", labels=["epic:accounts", "type:planned", "risk:Med", "size:Sm"], milestone=m, parent=1)
        g.add(3, "DEM-3: Reset", labels=["epic:accounts", "type:planned", "risk:Lo", "size:Sm"], milestone=m, parent=1)
        return m

    def test_start_and_finish_under_epics(self):
        self.epic_repo()
        out = self.run_cli("start", "--issue", "dem-2", "--title", "Signup", "--kind", "feat", "--risk", "Med",
                           "--size", "Sm")
        self.assertIn("Framework: epics", out)
        self.assertIn("GitHub issue: #2 (open) · epic #1 accounts · milestone v0.2.0 Accounts live", out)
        self.assertIn('PR body: "Closes #2" / "Part of #1"', out)
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        notes.write_text("## Summary\n\nSignup.\n\nCloses #2\n\n## Questions and decisions\n\n- plan approved: as proposed\n")
        self.assertIn("has no \"Part of #1\"", self.run_failing("finish"))
        notes.write_text(notes.read_text().replace("Closes #2", "Closes #2\nPart of #1"))
        self.run_cli("finish")
        # the epic's last open sub-issue: its PR closes the epic too
        self.fake.gi[3]["state"] = "CLOSED"
        out = self.run_cli("start", "--issue", "DEM-2", "--title", "Signup", "--new")
        self.assertIn('"Closes #2" / "Closes #1"', out)
        self.assertIn("Milestone end", out)
        self.assertIn("says \"Closes #1\" as well", self.run_failing("finish", "--id", "2", "--body", str(notes)))

    def test_framework_none_checks_no_links_and_no_drift(self):
        plain = "## Agent workflow\n\n- **Profile:** reviewed\n"
        (self.repo / "AGENTS.md").write_text(plain)
        self.fake.files["AGENTS.md"] = plain
        self.fake.issue(4, "P1-04: Password reset")
        out = self.run_cli("start", "--issue", "P1-04", "--title", "Reset")
        self.assertIn("Framework: none (no Framework line", out)
        self.assertNotIn("GitHub issue:", out)
        notes = Path(re.search(r"PR text: (\S+)", out).group(1))
        notes.write_text("## Summary\n\nReset.\n\n## Questions and decisions\n\n- plan approved: as proposed\n")
        self.run_cli("finish")  # no Closes line needed
        self.assertIn("no roadmap or GitHub-issue rules", self.run_cli("issues"))

    def test_issues_new_move_and_drift_report(self):
        self.epic_repo()
        g = self.fake
        g.add(4, "DEM-4: Ops", labels=["epic", "epic:ops"], state="CLOSED")
        body = self.repo.parent / "body.md"
        body.write_text("## Scope\n\nCache decks.\n\n## Acceptance\n\n- works offline\n")
        args = ("issues", "--new", "Cache decks", "--epic", "accounts", "--type", "planned", "--risk", "Hi",
                "--size", "Md", "--hi", "deploy", "--milestone", "v0.2.0 Accounts live", "--blocked-by", "2",
                "--body-file", str(body))
        self.assertIn("run again with --yes", self.run_cli(*args))
        self.assertEqual(g.rest_writes(), [])
        out = self.run_cli(*args, "--yes")
        new = g.gi[5]
        self.assertEqual((new["title"], new["parent"], new["blocked"], new["milestone"]), ("DEM-5: Cache decks", 1, [2], 1))
        self.assertIn("| [DEM-5](https://github.com/acme/demo/issues/5) | Cache decks | accounts | planned |", out)
        err = self.run_failing("issues", "--new", "X", "--epic", "accounts", "--type", "planned", "--risk", "Hi",
                               "--size", "Sm", "--body-file", str(body))
        self.assertIn("--hi names", err)
        self.run_cli("issues", "--move", "5", "--epic", "ops", "--why", "It is about running the app", "--yes")
        self.assertEqual((g.gi[5]["parent"], g.gi[4]["state"]), (4, "OPEN"))  # re-parented; the closed epic reopened
        self.assertIn("epic:ops", g.gi[5]["labels"])
        self.assertNotIn("epic:accounts", g.gi[5]["labels"])
        self.assertTrue(g.gi[5]["comments"][-1].startswith("Moved to epic ops (#4): It is about"))
        (self.repo / "ROADMAP.md").write_text("# Roadmap\n")
        out = self.run_cli("issues")
        self.assertIn("D10 missing roadmap row", out)

    def test_issues_new_milestone_none_means_later_work(self):
        self.epic_repo()
        body = self.repo.parent / "body.md"
        body.write_text("## Scope\n\nCache decks.\n\n## Acceptance\n\n- works offline\n")
        base = ("issues", "--new", "Cache decks", "--epic", "accounts", "--type", "planned", "--risk", "Lo",
                "--size", "Sm", "--body-file", str(body))
        for n, extra in ((4, ("--milestone", "none")), (5, ("--milestone", "NONE")), (6, ())):
            with self.subTest(extra=extra):
                out = self.run_cli(*base, *extra, "--yes")
                self.assertIn("milestone none (later)", out)
                self.assertIn(f"| [DEM-{n}](https://github.com/acme/demo/issues/{n}) | Cache decks | accounts | planned | - |", out)
                self.assertIsNone(self.fake.gi[n]["milestone"])

    def test_roadmap_fills_seen_halves_from_changes_under_legacy_ids(self):
        url = "https://github.com/acme/demo/issues/"
        roadmap = ("# Roadmap\n\n| ID | Title | Expected/Seen Risk | Expected/Seen Size | Status |\n"
                   "| --- | --- | --- | --- | --- |\n"
                   f"| [DEM-146]({url}146) | Reward | Lo/- | Md/- | Delivered |\n"
                   f"| [DEM-150]({url}150) | Lives | Med/Med | Md/- | Delivered |\n"
                   f"| [DEM-160]({url}160) | Other | Lo/- | Sm/- | Planned |\n")
        (self.repo / "ROADMAP.md").write_text(roadmap)
        self.assertIn("no empty rating half", self.run_cli("roadmap"))  # nothing in the ledger yet
        with closing(cl.connect()) as con:
            cl._CONNECTIONS.remove(con)
            for issue, risk, size in (("P2-17", "Lo", "Sm"), ("DEM-146", "Hi", "Lg"),  # the oldest change wins
                                      ("P2-20", "Hi", "Md"), ("P2-30", "Hi", "Lg")):  # P2-30 has no issue link
                con.execute("INSERT INTO changes(project, issue, title, status, seen_risk, seen_size, created_at, "
                            "updated_at) VALUES ('demo', ?, 'x', 'merged', ?, ?, ?, ?)", (issue, risk, size, ts(-1), ts(-1)))
            con.commit()
        out = self.run_cli("roadmap")  # no old roadmap: only DEM-146's own change counts
        self.assertIn("| DEM-146 | Risk | Lo/- | Lo/Hi |", out)
        self.assertNotIn("DEM-150", out)
        old = self.repo / cl.OLD_ROADMAP
        old.parent.mkdir(parents=True)
        old.write_text("| ID | Title | Expected/Seen Risk | Expected/Seen Size |\n| --- | --- | --- | --- |\n"
                       f"| [P2-17]({url}146) | Reward | Lo/- | Md/- |\n| [P2-20]({url}150) | Lives | Med/- | Md/- |\n"
                       "| P2-30 | Unfiled | Lo/- | Sm/- |\n")
        self.run_cli("roadmap", "--write")
        rows = cl.parse_roadmap((self.repo / "ROADMAP.md").read_text())
        self.assertEqual((rows["DEM-146"]["risk"], rows["DEM-146"]["size"]), (("Lo", "Lo"), ("Md", "Sm")))
        self.assertEqual((rows["DEM-150"]["risk"], rows["DEM-150"]["size"]), (("Med", "Med"), ("Md", "Md")))
        self.assertEqual((rows["DEM-160"]["risk"], rows["DEM-160"]["size"]), (("Lo", None), ("Sm", None)))

    def test_roadmap_takes_seen_halves_only_from_merged_and_current_changes(self):
        (self.repo / "ROADMAP.md").write_text(
            "# Roadmap\n\n| ID | Title | Expected/Seen Risk | Expected/Seen Size | Status |\n| --- | --- | --- | --- | --- |\n"
            "| DEM-1 | Done | Lo/- | Sm/- | Delivered |\n| DEM-2 | In flight | Lo/- | Sm/- | Planned |\n"
            "| DEM-3 | This PR | Lo/- | Sm/- | Planned |\n")
        self.git("checkout", "-q", "-b", "feat/close")
        self.run_cli("roadmap")  # registers the project
        with closing(cl.connect()) as con:
            cl._CONNECTIONS.remove(con)
            for issue, status, branch in (("DEM-1", "merged", "a"), ("DEM-2", "pr_open", "b"),
                                          ("DEM-3", "in_progress", "feat/close")):
                con.execute("INSERT INTO changes(project, issue, title, status, branch, seen_risk, seen_size, "
                            "created_at, updated_at) VALUES ('demo', ?, 'x', ?, ?, 'Med', 'Md', ?, ?)",
                            (issue, status, branch, ts(-1), ts(-1)))
            con.commit()
        self.run_cli("roadmap", "--write")
        rows = cl.parse_roadmap((self.repo / "ROADMAP.md").read_text())
        self.assertEqual(rows["DEM-1"]["risk"], ("Lo", "Med"))
        self.assertEqual(rows["DEM-2"]["risk"], ("Lo", None))  # in flight: its seen half waits for its merge
        self.assertEqual(rows["DEM-3"]["size"], ("Sm", "Md"))

    def test_behind_line_warns_when_origin_is_ahead(self):
        self.assertIsNone(cl.behind_line(self.repo))  # no origin ref fetched
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertIsNone(cl.behind_line(self.repo))
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("reset", "-q", "HEAD~1")
        self.assertIn("behind origin/main by 1 commit(s)", cl.behind_line(self.repo))

    def test_legacy_aliases(self):
        self.assertEqual(cl.legacy_aliases(self.repo, "DEM"), {})  # no old roadmap
        old = self.repo / cl.OLD_ROADMAP
        old.parent.mkdir(parents=True)
        old.write_text("| ID | Title | Expected/Seen Risk | Expected/Seen Size |\n| --- | --- | --- | --- |\n"
                       "| [P2-17](https://github.com/acme/demo/issues/146) | Reward | Lo/- | Md/- |\n"
                       "| P2-30 | Unfiled | Lo/- | Sm/- |\n")
        self.assertEqual(cl.legacy_aliases(self.repo, "DEM"), {"P2-17": "DEM-146"})
        self.assertEqual(cl.legacy_aliases(self.repo, None), {})

    def test_milestone_prints_notes_draft_and_checklist(self):
        self.epic_repo()
        self.fake.gi[3]["state"] = "CLOSED"
        out = self.run_cli("milestone", "v0.2.0 Accounts live")
        self.assertIn("v0.2.0 Accounts live (open): 1 closed issue, 1 open: #2", out)
        self.assertIn("### planned\n\n- Reset (#3)", out)
        self.assertIn("Release notes draft for CHANGELOG.md (English)", out)
        self.assertIn("## Milestone close: v0.2.0 Accounts live", out)


PEDSLETTER_BODY = """Roadmap issue **F3-04** (phase 5). Source of scope and acceptance: [`ROADMAP.md`](https://x/ROADMAP.md); if the two differ, the roadmap wins.

| Field | Detail |
| --- | --- |
| Expected Risk | Med |
| Expected Size | Sm |
| Depends on | F5-02 |

## Acceptance

- [ ] Merge blocked with a score below 95, except for the SEO category.
- [ ] Keeps its ID."""

ACONTA_BODY = """Roadmap issue **P2-12** — [Phase 2](https://x/ROADMAP.md#phase-2). `ROADMAP.md` is the source of truth; this issue mirrors it.

| Attribute | Detail |
| --- | --- |
| Category | Operations |
| Depends on | P1-07 (#68) |
| Expected/Seen Risk | Hi/- |
| Expected/Seen Size | Sm/- |
| Roadmap status | `proposed` |

## Comment

MVP cut; Enhancements no longer block it (2026-11-26)"""

ODP_BODY = """Roadmap issue **P10-03** — Phase 10 — Table contracts.

| Roadmap column | P10-03 |
| --- | --- |
| Depends on | P10-01, P10-02 |
| Status | Not started |

## Acceptance

The BCB SGS source contract is [ODCS v3.2.0](https://abs.example/odcs) and an adapter reads it.

Source of truth: [`ROADMAP.md`](https://x/ROADMAP.md). Follow `AGENTS.md` and the `issue-cycle` skill."""

HUB_BODY = """Roadmap item **I-28** (phase 5) from [`ROADMAP.md`](../blob/main/ROADMAP.md).

| Rating | Expected |
| --- | --- |
| Risk | Med |
| Size | Sm |

**Depends on:** I-18

## Acceptance

After the release: unpublish the GitHub Pages site and archive the repository.

_`ROADMAP.md` is the source of truth; this issue tracks the work and holds Filipe's answers._"""

PLANTAO_BODY = """Every shift should have 5 patients.

| Rating | Expected |
| --- | --- |
| Risk | Hi |
| Size | Lg |

**Depends on:** none

Backlog row: not yet in `docs/ROADMAP.md` (P3-21); add it with the next roadmap update.

| Specialty | Cases |
| --- | --- |
| PICU | 7 |

```
| Risk | Hi |
Depends on: kept inside code
```"""


class Round2(unittest.TestCase):
    """Round 2 of the epics framework (decisions-2.md): pure helpers."""

    def test_report_labels_and_the_optional_labels_column(self):
        self.assertEqual(cl.parse_block(EPICS_AGENTS + "- **Report labels:** gate-drop, release\n")["report_labels"],
                         ["gate-drop", "release"])
        self.assertEqual(cl.parse_block(EPICS_AGENTS)["report_labels"], [])
        plan, errors = cl.parse_plan(PLAN)
        self.assertEqual((errors, plan["issues"][0]["Labels"], plan["header"]["report_labels"]), ([], "", []))
        wide = re.sub(r"(\| Comment \|)\n(\| --- .*\|)\n", r"\1 Labels |\n\2 --- |\n", PLAN)
        wide = wide.replace("| Closed with no PR or commit: keep or not planned? |", "| Closed with no PR or commit: keep or not planned? | needs:filipe |")
        plan, errors = cl.parse_plan(wide.replace("- **Extra labels:**", "- **Report labels:** gate-drop\n- **Extra labels:**"))
        self.assertEqual(errors, [])
        self.assertEqual(plan["issues"][-1]["Labels"], "needs:filipe")
        self.assertEqual(plan["header"]["report_labels"], ["gate-drop"])
        _, errors = cl.parse_plan(wide.replace("| Comment | Labels |", "| Comment | Extra |"))
        self.assertTrue(any("optionally | Labels last" in e for e in errors), errors)

    def test_roadmap_keeps_scope_and_acceptance_apart(self):
        scope_only = ("| ID | Issue | Scope | Expected/Seen Risk | Expected/Seen Size |\n| --- | --- | --- | --- | --- |\n"
                      "| P1-14 | #9 | Ten cases<br>with references | Hi/- | Md/- |\n")
        rec = cl.parse_roadmap(scope_only)["P1-14"]
        self.assertEqual((rec["scope"], rec.get("criteria"), rec["acceptance"]),
                         ("Ten cases<br>with references", None, "Ten cases<br>with references"))  # phases fallback kept
        self.assertEqual(cl.cell_text(rec["scope"]), "Ten cases\nwith references")
        self.assertEqual(cl.parse_roadmap(ROADMAP)["P1-03"]["criteria"], "Users sign up")
        self.assertEqual((cl.cell_text("—"), cl.cell_text(" - "), cl.cell_text(None)), ("", "", ""))

    def test_kept_notes_strip_what_went_stale(self):
        ped = cl.kept_notes(PEDSLETTER_BODY, "## Scope\n\nX\n\n## Acceptance\n\nMerge blocked with a score below 95, "
                            "except for the SEO category.<br>Keeps its ID.".replace("<br>", "\n"))
        self.assertEqual(ped, "")  # pointer line, attribute table and duplicated checklist all gone
        aco = cl.kept_notes(ACONTA_BODY, "## Scope\n\nY\n\n## Acceptance\n\nZ")
        self.assertEqual(aco, "### Comment\n\nMVP cut; Enhancements no longer block it (2026-11-26)")
        odp = cl.kept_notes(ODP_BODY, "## Scope\n\nT\n\n## Acceptance\n\nThe BCB SGS source contract is "
                            "[ODCS v3.2.0](docs/odcs.md) and an adapter reads it.")
        self.assertEqual(odp, "")  # the same acceptance with another link target counts as the same
        hub = cl.kept_notes(HUB_BODY, "## Scope\n\nRetire the old site\n\n## Acceptance\n\nSomething new")
        self.assertEqual(hub, "### Acceptance\n\nAfter the release: unpublish the GitHub Pages site and archive the repository.")
        pla = cl.kept_notes(PLANTAO_BODY, "## Scope\n\nS\n\n## Acceptance\n\nA")
        self.assertNotIn("Backlog row", pla)
        self.assertNotIn("| Risk | Hi |\n| Size", pla)
        self.assertNotIn("**Depends on:** none", pla)
        self.assertIn("| PICU | 7 |", pla)  # a table of other facts stays
        self.assertIn("```\n| Risk | Hi |\nDepends on: kept inside code\n```", pla)  # code is never touched
        self.assertIn("Every shift should have 5 patients.", pla)
        topics = ("Roadmap parser tests: each roadmap row must have an ID; cover the blank-row case.\n\n"
                  "The cache mirrors the upstream feed; keep it in sync. See roadmap page.\n\n"
                  "The roadmap page wins over the old one in search results.")
        self.assertEqual(cl.kept_notes(topics, "## Scope\n\nS"), topics)  # notes about a roadmap stay
        self.assertEqual(cl.kept_notes("## Details\n\n### A\n\n### B\n\n## Kept\n\ntext", "## Scope\n\nS"),
                         "### Kept\n\ntext")  # a heading with only empty subheadings goes too
        self.assertEqual(cl.dropped_depends(HUB_BODY + "\n**Depends on:** none\n**Depends on:** none (new cases declare it)\n- Depends on the design review"),
                         ["I-18", "the design review"])
        self.assertEqual(cl.dropped_depends(PEDSLETTER_BODY + "\n```\nDepends on: code\n```"), ["F5-02"])
        self.assertEqual(cl.kept_notes("## Scope\n\nold\n\n# Title\n\n#### Deep\n\nx\n\n## Empty\n", "## Scope\n\nnew"),
                         "### Scope\n\nold\n\n## Title\n\n##### Deep\n\nx")

    def test_release_targets(self):
        self.assertEqual(cl.release_targets(cl.parse_block(EPICS_AGENTS)), [("CHANGELOG.md", "English")])
        self.assertEqual(cl.release_targets(cl.parse_block(EPICS_AGENTS + "- **Release notes:** src/data/changelog.js, pt-BR\n")),
                         [("CHANGELOG.md", "English"), ("src/data/changelog.js", "pt-BR")])
        self.assertEqual(cl.release_targets(cl.parse_block(EPICS_AGENTS + "- **Release notes:** CHANGELOG.md, English\n")),
                         [("CHANGELOG.md", "English")])

    def test_start_says_when_acceptance_is_still_to_be_written(self):
        issue = {"number": 9, "parent": 1, "parent_subs": [(9, "OPEN"), (10, "OPEN")], "labels": ["epic:a"],
                 "state": "OPEN", "milestone": None, "parent_state": "OPEN",
                 "body": f"## Scope\n\nx\n\n## Acceptance\n\n{cl.ACCEPTANCE_TODO}"}
        self.assertTrue(any(x.startswith("Acceptance: \"To be written") for x in cl.epic_lines(issue)[0]))
        issue["body"] = "## Scope\n\nx\n\n## Acceptance\n\n- done"
        self.assertFalse(any(x.startswith("Acceptance:") for x in cl.epic_lines(issue)[0]))


class Round2Drift(EpicsDrift):
    def test_report_labels_milestone_names_and_shared_areas(self):
        gh, roadmap = clean_state()
        gh.add(6, "Gate drop 2026-12-01", labels=["gate-drop"])  # automation's issue: no epic, type, row
        self.block = cl.parse_block(EPICS_AGENTS + "- **Report labels:** gate-drop\n")
        self.assertEqual(self.drift(gh, roadmap), {})
        self.block = cl.parse_block(EPICS_AGENTS)
        found = self.drift(gh, roadmap)
        for key in ("D2", "D3", "D4", "D5", "D6", "D9", "D11", "D15"):
            self.assertIn(key, found, key)
        gh, roadmap = clean_state()
        old = gh.milestone("v0.1", state="CLOSED")  # emptied old milestone: keeps its title
        self.assertEqual(self.drift(gh, roadmap), {})
        gh.gi[4]["milestone"] = old  # now it holds a closed issue
        roadmap = roadmap.replace("| fix | v0.2.0 Accounts live |", "| fix | v0.1 |")
        self.assertEqual(self.drift(gh, roadmap)["D16"], [["v0.1", "not named vX.Y.Z <value delivered>"]])
        gh.milestone("Next thing")  # open, empty, unversioned
        self.assertIn(["Next thing", "not named vX.Y.Z <value delivered>"], self.drift(gh, roadmap)["D16"])
        self.block = cl.parse_block(EPICS_AGENTS.replace("deploy, agent-ci", "deploy-release, deploy"))
        gh, roadmap = clean_state()
        self.assertEqual(self.drift(gh, roadmap)["D7"], [["block", "Hi areas lack agent-ci (every project has it)"],
                                                         ["block", "Hi area deploy-release has the shared name deploy"]])


ROUND2_WIDE = re.compile(r"(\| Comment \|)\n(\| --- .*\|)\n")


class Round2Migrate(EpicsFlow):
    def widen(self, plan):
        text = ROUND2_WIDE.sub(r"\1 Labels |\n\2 --- |\n", plan.read_text())
        return text

    def test_labels_column_sets_needs_filipe_and_blocked(self):
        plan = self.seed_migration()
        self.fake.gi[8]["labels"].append("needs:filipe")  # an answered flag: its row is later now
        self.fake.gi[1]["labels"].append("needs:filipe")
        text = self.widen(plan)
        text = text.replace("| #8 | later | | ops | infrastructure | Hi | Md | deploy | - | #1 | | | roadmap | |",
                            "| #8 | later | | ops | infrastructure | Hi | Md | deploy | - | #1 | | | roadmap | | - |")
        text = text.replace("| #1 | keep | | accounts | fix | Med | Sm | | v0.2.0 Accounts live | | | | roadmap | |",
                            "| #1 | keep | | accounts | fix | Med | Sm | | v0.2.0 Accounts live | | | | roadmap | Waits on the bank's API key | blocked |")
        text = text.replace("| Closed with no PR or commit: keep or not planned? |",
                            "| Closed with no PR or commit: keep or not planned? | needs:filipe |")
        plan.write_text(text)
        self.run_cli("migrate", "--plan", str(plan), "--yes")
        g = self.fake.gi
        self.assertNotIn("needs:filipe", g[8]["labels"])
        self.assertEqual(("blocked" in g[1]["labels"], "needs:filipe" in g[1]["labels"]), (True, False))
        self.assertTrue(any(c.startswith("Waits on the bank's API key") for c in g[1]["comments"]))
        self.assertEqual(g[6]["labels"].count("needs:filipe"), 1)
        self.assertIn("nothing to do", self.run_cli("migrate", "--plan", str(plan)))
        g[3]["labels"].append("blocked")  # blank cell: left alone
        self.assertIn("nothing to do", self.run_cli("migrate", "--plan", str(plan)))

    def test_round2_validation(self):
        plan = self.seed_migration()
        text = self.widen(plan).replace("- **Hi areas:** deploy, agent-ci", "- **Hi areas:** deploy, legal-text, data-exposure")
        text = text.replace("| Closed with no PR or commit: keep or not planned? |", "| Closed with no PR or commit: keep or not planned? | - |")
        text = text.replace("| #5 | not-planned | | | | | | | | | | | | Obsolete: replaced by #1 |",
                            "| #5 | not-planned | | | | | | | | | | | | Obsolete: replaced by #1 | wontfix |")
        text = text.replace("| #8 | later | | ops | infrastructure | Hi | Md | deploy | - | #1 | | | roadmap | |",
                            "| #8 | later | | ops | infrastructure | Hi | Md | deploy | - | #1 | | | roadmap | | blocked |")
        text = text.replace("| rename | Phase 1 | v0.2.0 Accounts live |", "| rename | Phase 1 | Accounts live |")
        text = text.replace("| create | v0.1.0 Prototype | | closed | | First build |",
                            "| create | v0.1.0 Prototype | | closed | | First build |\n| create | v0.0.9 Nothing | | closed | | x |")
        text = text.replace("| #3 | completed |", "| #9 | flag | | | | | | | | | | | | gone |\n| #3 | completed |")
        plan.write_text(text)
        self.fake.add(10, "Release 0.2.0", labels=["release"])  # automation's issue, no row
        self.fake.label("release")
        report = self.run_failing("migrate", "--plan", str(plan))
        for rule in ("V1 header: Hi areas must include agent-ci", "V1 header: Hi area legal-text has the shared name legal",
                     "W5 Hi area data-exposure", "V6 values: #6 is a flag; its Labels keep needs:filipe",
                     "V6 values: #5 Labels takes needs:filipe, blocked or -, not wontfix",
                     "V13 comments: #8 adds blocked", "V8 milestone: 'Accounts live' must be named vX.Y.Z",
                     "V8 milestone: closed 'v0.0.9 Nothing' holds no issue", "V3 coverage: #10 has no row",
                     "V10 labels: 'release' is neither"):
            self.assertIn(rule, report)
        plan.write_text(plan.read_text().replace("- **Extra labels:**", "- **Report labels:** release\n- **Extra labels:**"))
        report = self.run_failing("migrate", "--plan", str(plan))
        self.assertNotIn("#10", report)
        self.assertNotIn("'release'", report)

    def test_bodies_placeholder_title_scope_and_show_body(self):
        plan = self.seed_migration()
        old = self.repo / "docs" / "history" / "ROADMAP-phases.md"
        old.write_text(old.read_text().replace("| P1-08 | Deploy pipeline | Hi/- | Md/- | Planned | Deploys on merge |",
                                               "| P1-08 | Deploy pipeline | Hi/- | Md/- | Planned | — |"))
        self.fake.gi[1]["body"] = ("Roadmap issue **P1-01**: the roadmap wins.\n\n| Field | Detail |\n| --- | --- |\n"
                                   "| Expected Risk | Med |\n\nOld notes\n\n## Acceptance\n\n- [ ] Users sign up by email")
        self.fake.gi[8]["body"] = "**Depends on:** the bank's sandbox"
        out = self.run_cli("migrate", "--plan", str(plan))
        self.assertIn("W6 #8 has no Acceptance", out)
        self.assertNotIn("W7 #8", out)  # its row has Blocked by #1
        plan.write_text(plan.read_text().replace("| - | #1 | | | roadmap | |", "| - | | | | roadmap | |"))
        self.assertIn("W7 #8: its old body says Depends on the bank's sandbox", self.run_cli("migrate", "--plan", str(plan)))
        plan.write_text(plan.read_text().replace("| - | | | | roadmap | |", "| - | #1 | | | roadmap | |"))
        self.fake.gi[8]["body"] = ""
        self.assertIn("0 errors", out)
        body = self.run_cli("migrate", "--plan", str(plan), "--show-body", "8")
        self.assertEqual(body.strip(), f"## Scope\n\nDeploy pipeline\n\n## Acceptance\n\n{cl.ACCEPTANCE_TODO}\n\n## Notes\n\n"
                                       "Scope moved from `docs/history/ROADMAP-phases.md` at the epics migration.")
        body = self.run_cli("migrate", "--plan", str(plan), "--show-body", "1")
        self.assertEqual(body.strip(), "## Scope\n\nSignup\n\n## Acceptance\n\nUsers sign up by email\n\n## Notes\n\nOld notes")
        self.assertIn("keeps its body", self.run_cli("migrate", "--plan", str(plan), "--show-body", "4"))
        self.assertEqual(self.fake.rest_writes(), [])
        self.assertIn("read-only", self.run_failing("migrate", "--plan", str(plan), "--show-body", "1", "--yes"))
        bodies = self.repo / "docs" / "history" / "issue-bodies"
        bodies.mkdir()
        (bodies / "8.md").write_text("## Scope\n\nShip on merge\n\n## Acceptance\n\n- a deploy per merge\n")
        plan.write_text(plan.read_text().replace("| - | #1 | | | roadmap | |", "| - | #1 | | | docs/history/issue-bodies/8.md | |"))
        self.assertIn("## Scope\n\nShip on merge", self.run_cli("migrate", "--plan", str(plan), "--show-body", "8"))
        plan.write_text(plan.read_text().replace("docs/history/issue-bodies/8.md", "docs/history/epics-bodies/8.md"))
        self.assertIn("V15 bodies: #8 Body file must be docs/history/issue-bodies/8.md",
                      self.run_failing("migrate", "--plan", str(plan)))


class Dump(FlowBase):
    def test_export_db_and_import(self):
        self.run_cli("start", "--issue", "P1-04", "--title", "Reset", "--no-sync")
        outside = Path(self.tmp.name) / "backups" / "ledger-dump.db"
        err = io.StringIO()
        with mock.patch("sys.stderr", err), self.assertRaises(SystemExit):
            self.run_cli("export", "--format", "db", "--out", str(self.repo / "dump.db"))
        self.assertIn("inside a git work tree", err.getvalue())
        self.assertIn("wrote the whole ledger (1 change", self.run_cli("export", "--format", "db", "--out", str(outside)))
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli("export", "--format", "db", "--out", str(outside))  # exists: needs --force
        self.run_cli("start", "--issue", "P1-05", "--title", "Second", "--no-sync", "--new")
        err = io.StringIO()
        with mock.patch("sys.stderr", err), self.assertRaises(SystemExit):
            self.run_cli("import", str(outside))
        self.assertIn("pass --replace", err.getvalue())
        self.assertIn("imported 1 change", self.run_cli("import", str(outside), "--replace"))
        self.assertEqual([r["issue"] for r in self.query("SELECT issue FROM changes")], ["P1-04"])
        self.assertEqual(len(list(Path(os.environ["CHANGE_LEDGER_DB"]).parent.glob("ledger.db.bak-*"))), 1)
        os.environ["CHANGE_LEDGER_DB"] = str(Path(self.tmp.name) / "fresh" / "ledger.db")
        self.assertIn("imported 1 change", self.run_cli("import", str(outside)))  # an empty ledger needs no --replace
        live = Path(os.environ["CHANGE_LEDGER_DB"])
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli("export", "--format", "db", "--out", str(live), "--force")  # never over the live ledger
        for extra in live.parent.glob("ledger.db-*"):
            extra.unlink()
        live.write_bytes(b"not a database")  # corrupt: the usual reason to restore
        err = io.StringIO()
        with mock.patch("sys.stderr", err), self.assertRaises(SystemExit):
            self.run_cli("import", str(outside))
        self.assertIn("an unreadable database", err.getvalue())
        self.assertIn("imported 1 change", self.run_cli("import", str(outside), "--replace"))
        baks = [b for b in live.parent.glob("ledger.db.bak-*") if not b.name.endswith(("-wal", "-shm"))]
        self.assertEqual([b.read_bytes() for b in baks], [b"not a database"])


if __name__ == "__main__":
    unittest.main()
