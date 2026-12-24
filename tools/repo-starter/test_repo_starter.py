"""Tests for repo-starter. Run from the repo root: python3 -m unittest discover -s tools/repo-starter -v

GitHub is a fake that keeps state in memory; nothing here reaches the network.
"""
import contextlib
import copy
import importlib.util
import io
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rs = load("repo_starter", HERE / "repo_starter.py")
check, ledger = rs.check, rs.ledger
pr_text = load("test_pr_text", HERE.parents[0] / "templates" / "test_pr_text.py")


def answers(**changes) -> dict:
    a = tomllib.loads((HERE / "example.toml").read_text(encoding="utf-8"))
    a.update(changes)
    a["risk"]["code"] = rs.risk_code(a)
    return a


def quiet(fn, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn(*args)
    return out.getvalue()


class FakeGitHub:
    """The REST endpoints publish uses. `fail_after` stops it after that many writes, as a lost connection would."""

    def __init__(self, repo="FilipeOliveira94/field-notes", login="FilipeOliveira94"):
        self.repo, self.login = repo, login
        self.info = self.protection = self.commits = None
        self.labels, self.milestones, self.issues, self.writes = [], [], [], []
        self.fail_after = None

    def get(self, path, missing=None):
        if path == "user":
            return {"login": self.login}
        base = f"repos/{self.repo}"
        if path == base:
            return self.info
        if path == f"{base}/branches/main/protection":
            return self.protection
        raise AssertionError(path)

    def pages(self, path):
        path = path.split("?")[0].removeprefix(f"repos/{self.repo}/")
        if path == "commits":
            if self.commits is None:
                raise ledger.GhError("gh: Git Repository is empty. (HTTP 409)")
            return self.commits
        if path in ("labels", "milestones", "issues"):
            return copy.deepcopy(getattr(self, path))
        if m := re.fullmatch(r"issues/(\d+)/sub_issues", path):
            return [{"number": i["number"]} for i in self.issues if i.get("_parent") == int(m[1])]
        if m := re.fullmatch(r"issues/(\d+)/dependencies/blocked_by", path):
            return [{"number": n} for n in self.issues[int(m[1]) - 1].get("_after", [])]
        raise AssertionError(path)

    def write(self, method, path, body=None):
        if self.fail_after is not None and len(self.writes) >= self.fail_after:
            raise ledger.GhError("connection lost")
        self.writes.append((method, path))
        if path == "user/repos":
            self.info = {"private": body["private"], "delete_branch_on_merge": body["delete_branch_on_merge"]}
            self.labels = [{"name": x} for x in rs.GITHUB_DEFAULT_LABELS]
            return None
        path = path.removeprefix(f"repos/{self.repo}/")
        by_db = {i["id"]: i for i in self.issues}
        if path == "labels":
            self.labels.append({"name": body["name"]})
        elif path.startswith("labels/"):
            self.labels = [x for x in self.labels if ledger.qlabel(x["name"]) != path[7:]]
        elif path == "milestones":
            self.milestones.append({"number": len(self.milestones) + 1, "title": body["title"], "state": "open"})
            return self.milestones[-1]
        elif path == "issues":
            n = len(self.issues) + 1
            m = next((x for x in self.milestones if x["number"] == body.get("milestone")), None)
            self.issues.append({"id": 1000 + n, "number": n, "title": body["title"], "body": body["body"],
                                "state": "open", "labels": [{"name": x} for x in body["labels"]], "milestone": m})
            return self.issues[-1]
        elif path == "branches/main/protection":
            self.protection = {"required_status_checks": body["required_status_checks"],
                               "enforce_admins": {"enabled": body["enforce_admins"]}}
        elif m := re.fullmatch(r"issues/(\d+)", path):
            self.issues[int(m[1]) - 1].update(body)
        elif m := re.fullmatch(r"issues/(\d+)/sub_issues", path):
            by_db[body["sub_issue_id"]]["_parent"] = int(m[1])
        elif m := re.fullmatch(r"issues/(\d+)/dependencies/blocked_by", path):
            self.issues[int(m[1]) - 1].setdefault("_after", []).append(by_db[body["issue_id"]]["number"])
        else:
            raise AssertionError((method, path))
        return None


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name, "field-notes")

    def snapshot(self):
        return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.dir.rglob("*")
                if p.is_file() and ".git" not in p.relative_to(self.dir).parts}


class New(Base):
    def test_a_second_run_changes_nothing(self):
        quiet(rs.cmd_new, answers(), self.dir)
        before = self.snapshot()
        self.assertIn("nothing to do", quiet(rs.cmd_new, answers(), self.dir))
        self.assertEqual(self.snapshot(), before)

    def test_a_folder_with_other_files_is_refused_and_left_alone(self):
        self.dir.mkdir()
        (self.dir / "README.md").write_text("mine")
        with self.assertRaisesRegex(rs.Stop, "not empty"):
            rs.cmd_new(answers(), self.dir)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["README.md"])
        self.assertEqual((self.dir / "README.md").read_text(), "mine")

    def test_it_stops_without_an_approved_hi_list(self):
        a = answers()
        del a["risk"]["approved"]
        with self.assertRaisesRegex(rs.Stop, "not approved"):
            rs.cmd_new(a, self.dir)
        self.assertFalse(self.dir.exists())

    def test_an_approval_does_not_cover_a_list_edited_later(self):
        a = answers()
        a["risk"]["areas"][1]["paths"] = ["nothing/*"]
        level_3 = answers()
        level_3["batch"]["safe"] = "trust me"
        for x in (a, level_3):
            for run in (lambda: rs.cmd_new(x, self.dir), rs.Publisher(x, self.dir, FakeGitHub(), True).run):
                with self.assertRaisesRegex(rs.Stop, "changed after"):
                    run()

    def test_a_secret_in_a_file_or_an_issue_stops_it_and_is_not_printed(self):
        token = "ghp_" + "a1" * 18
        in_issue = answers()
        in_issue["issues"][0]["scope"] = f"use {token}"
        for a in (answers(about=f"see {token}"), in_issue):
            with self.assertRaisesRegex(rs.Stop, "looks like a secret") as caught:
                rs.cmd_new(a, self.dir)
            self.assertNotIn(token, str(caught.exception))
            self.assertFalse(self.dir.exists())

    def test_the_block_reads_back_as_the_answers(self):
        quiet(rs.cmd_new, answers(), self.dir)
        block = ledger.read_block(self.dir)
        self.assertEqual((block["framework"], block["prefix"], block["hi_areas"]),
                         ("epics", "FLD", ["agent-ci", "secrets", "database"]))
        self.assertEqual(ledger.read_profile(self.dir), "reviewed")

    def test_batch_mode_only_when_asked(self):
        hook = load("bash_policy", rs.ROOT / "claude" / "hooks" / "bash-policy.py")
        on, off = rs.render(answers()), answers()
        del off["batch"]
        off = rs.render(off)
        self.assertTrue(hook.batch_mode_line(on["AGENTS.md"]))
        self.assertIn("Plan stops:** none", on["AGENTS.md"])
        self.assertRegex(on["AGENTS.md"], r"(?m)^- \*\*Batch mode, level 3 \(")
        self.assertIn("## Hi evidence", on[".github/pull_request_template.md"])
        self.assertFalse(hook.batch_mode_line(off["AGENTS.md"]))
        self.assertNotIn("Plan stops", off["AGENTS.md"])
        self.assertNotIn("docs/batch-mode.md", off)

    def test_no_template_text_is_left(self):
        for name, text in rs.render(answers()).items():
            if name.startswith("docs/epics/") or name in ("ROADMAP.md", "docs/batch-mode.md"):
                self.assertNotRegex(text, r"OWNER/REPO|<ID>|<slug>|\$\w+", name)

    def test_the_pr_text_check_works_on_the_new_repo(self):
        files = rs.render(answers())
        self.assertEqual(files[".github/workflows/pr-text.yml"], pr_text.TEMPLATE.read_text(encoding="utf-8"))
        run = pr_text.PrText().run_check
        self.assertEqual(run("feat: x (FLD-3)", "Closes #3\nPart of #1", files["AGENTS.md"])[0], 0)
        self.assertEqual(run("feat: x (FLD-3)", "no link", files["AGENTS.md"])[0], 1)

    def test_the_new_repos_own_check_passes(self):
        quiet(rs.cmd_new, answers(), self.dir)
        for args in (["git", "init", "-q"], ["git", "add", "-A"]):
            subprocess.run(args, cwd=self.dir, check=True)
        done = subprocess.run([sys.executable, "tools/check_repo.py"], cwd=self.dir, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_required_checks_are_the_job_names(self):
        files = rs.render(answers())
        for name, job in ((".github/workflows/ci.yml", "ci"), (".github/workflows/pr-text.yml", "pr-text")):
            self.assertIn(f"    name: {job}\n", files[name])
            self.assertIn(job, rs.REQUIRED_CHECKS)
            self.assertIn("vars.CI_RUNS_ON || 'ubuntu-24.04'", files[name])


class Answers(unittest.TestCase):
    def refuses(self, a, text):
        self.assertTrue(any(text in p for p in rs.validate(a)), rs.validate(a))

    def test_the_example_is_valid(self):
        self.assertEqual(rs.validate(answers()), [])

    def test_refusals(self):
        self.refuses(answers(private=False), "license")
        self.refuses(answers(milestones=[{"title": "v0.1.0", "value": "x"}]), "milestone")
        self.refuses(answers(prefix="WEB"), "prefix")
        self.refuses(answers(typo=1), "unknown key typo")
        self.refuses(answers(epics=[]), "epics")
        a = answers()
        a["issues"][0]["hi"] = []
        self.refuses(a, "Hi areas exactly when")
        a = answers()
        a["issues"][1]["after"] = ["nowhere"]
        self.refuses(a, "not listed")
        a = answers()
        a["risk"]["areas"][0]["paths"] = ["AGENTS.md"]
        self.refuses(a, "must be Hi")
        a = answers()
        a["issues"][0]["title"] = "Capture"
        self.refuses(a, "share one title")
        a = answers()
        a["issues"][0]["acceptance"] = "Saved"
        self.refuses(a, "acceptance, as a list")
        self.refuses(answers(decisions=[{"text": "no date"}]), "needs date")

    def test_a_public_repo_gets_its_license(self):
        self.assertIn("MIT License", rs.render(answers(private=False, license="MIT"))["LICENSE"])
        self.assertNotIn("LICENSE", rs.render(answers()))


class Risk(unittest.TestCase):
    def setUp(self):
        self.rules = check.parse_risk(rs.risk_yml(answers()))

    def test_ratings(self):
        for files, want in ((["src/app.py"], "Med"), (["docs/a/b.md"], "Lo"), (["docs/a.md", "src/app.py"], "Med"),
                            (["docs/a.md", "migrations/001.sql"], "Hi"), ([".github/workflows/x.yml"], "Hi"),
                            (["docs/batch-mode.md"], "Hi"), ([], "Med")):
            self.assertEqual(check.rate(files, *self.rules), want, files)

    def test_a_file_it_cannot_read_is_an_error_not_a_skipped_rule(self):
        good = rs.risk_yml(answers())
        for bad in (good.replace('risk: "Hi"', "risk: Hi", 1), good.replace("    why", "    wy", 1),
                    good.replace('default: "Med"', 'default: "None"'), good.replace("version: 1\n", ""),
                    good + '  - risk: "Hi"\n', good.replace('    area: "agent-ci"\n', "")):
            with self.assertRaises(ValueError):
                check.parse_risk(bad)


class Schedules(unittest.TestCase):
    def test_working_hours(self):
        for cron, bad in (("0 12 * * 1", True), ("59 20 * * 1-5", True), ("0 21 * * 1", False), ("30 11 * * 1", False),
                          ("0 15 * * 6", False), ("0 15 * * SAT,SUN", False), ("0 15 * * 0,7", False),
                          ("0 */6 * * *", True), ("0 12 1 * *", True), ("0 15 1 * 6", True), ("0 9-13 * * FRI", True),
                          ("0 23 1 * *", False)):
            self.assertEqual(check.in_working_hours(cron), bad, cron)

    def test_a_workflow_with_one_is_reported(self):
        files = {".github/risk.yml": rs.risk_yml(answers())}
        text = "on:\n  schedule:\n    - cron: '{}'\n"
        files[".github/workflows/a.yml"] = text.format("0 13 * * 1")
        self.assertEqual(len(check.check_files(files)), 1)
        files[".github/workflows/a.yml"] = text.format("0 13 * * 6")
        self.assertEqual(check.check_files(files), [])
        files[".github/workflows/a.yml"] = text.format("@daily")
        self.assertIn("not a five-field cron", check.check_files(files)[0])

    def test_a_schedule_it_cannot_read_is_reported(self):
        for text in ('schedule: [{cron: "0 13 * * 1-5"}]', '    - {cron: "0 13 * * 1-5"}', '    - "cron": "0 13 * * 1-5"',
                     "    - cron:\n        '0 13 * * 1-5'", "    - cron: 0 13 * * 1-5",
                     "    - cron: '0 10 * * 1-5'\n      timezone: 'America/Sao_Paulo'"):
            self.assertTrue(check.bad_schedules("w.yml", text), text)
        self.assertEqual(check.bad_schedules("w.yml", "# cron: weekly\non:\n  schedule:\n    - cron: '0 13 * * 6' # Sat"), [])


class Publish(Base):
    def setUp(self):
        super().setUp()
        self.a, self.gh = answers(), FakeGitHub()
        quiet(rs.cmd_new, self.a, self.dir)
        self.pushed = 0

    def run_it(self, yes=True):
        p = rs.Publisher(self.a, self.dir, self.gh, yes)
        real = p.git

        def git(*args, ok=False):
            if args[0] == "push":
                self.pushed += 1
                self.gh.commits = [{"sha": "a", "commit": {"message": real("log", "-1", "--format=%s")}}]
                return ""
            if args[0] == "commit":
                args = ("-c", "user.name=t", "-c", "user.email=t@example.com", *args)
            return real(*args, ok=ok)
        p.git = git
        return quiet(p.run)

    def test_the_preview_writes_nothing_and_lists_every_write(self):
        before = self.snapshot()
        preview = self.run_it(yes=False)
        self.assertEqual((self.gh.writes, self.gh.info, self.pushed), ([], None, 0))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.dir / ".git").exists())
        self.assertIn("Nothing was written", preview)
        done = self.run_it()
        for line in preview.splitlines():
            if line.startswith("  would ") and "title it" not in line:
                self.assertIn("  " + line.removeprefix("  would "), done)
        count = lambda text: re.search(r"^(\d+) changes", text, re.M)[1]
        self.assertEqual(count(preview), count(done))
        self.assertIn("at every risk): ON", preview)

    def test_the_client_refuses_a_write_without_yes(self):
        with self.assertRaisesRegex(RuntimeError, "without --yes"):
            rs.GitHub("a/b").write("POST", "user/repos", {})

    def test_the_new_repo_has_no_drift(self):
        self.assertIn("zero drift", self.run_it())
        self.assertFalse({x["name"] for x in self.gh.labels} & set(rs.GITHUB_DEFAULT_LABELS))
        self.assertEqual([i["title"] for i in self.gh.issues],
                         ["FLD-1: Capture", "FLD-2: Keep sightings on the device", "FLD-3: Sighting form"])
        self.assertEqual((self.gh.issues[2]["_parent"], self.gh.issues[2]["_after"]), (1, [2]))
        roadmap = (self.dir / "ROADMAP.md").read_text()
        self.assertIn("[FLD-3](https://github.com/FilipeOliveira94/field-notes/issues/3)", roadmap)
        self.assertNotIn("-?", roadmap)
        self.assertTrue(self.gh.protection["required_status_checks"]["strict"])

    def test_a_second_run_changes_nothing(self):
        self.run_it()
        writes, before = list(self.gh.writes), self.snapshot()
        self.assertIn("nothing to do", self.run_it())
        self.assertEqual((self.gh.writes, self.snapshot(), self.pushed), (writes, before, 1))

    def test_a_run_stopped_at_any_write_can_be_repeated(self):
        self.run_it()
        want, total = copy.deepcopy(self.gh.issues), len(self.gh.writes)
        for stop in range(total):
            with self.subTest(stop=stop), tempfile.TemporaryDirectory() as tmp:
                self.gh, self.dir, self.pushed = FakeGitHub(), Path(tmp, "x"), 0
                quiet(rs.cmd_new, self.a, self.dir)
                self.gh.fail_after = stop
                with self.assertRaises(ledger.GhError):
                    self.run_it()
                self.gh.fail_after = None
                self.assertIn("zero drift", self.run_it())
                self.assertEqual((self.gh.issues, self.pushed), (want, 1))
                self.assertIsNotNone(self.gh.protection)

    def test_later_work_is_never_touched_by_a_rerun(self):
        self.run_it()
        self.gh.protection = {"required_status_checks": {"strict": False, "contexts": ["e2e"]}, "reviews": 1}
        self.gh.info["delete_branch_on_merge"] = False
        self.gh.issues[2]["title"] = "FLD-3: Renamed since"
        self.gh.labels.append({"name": "bug"})
        writes = list(self.gh.writes)
        self.run_it()
        self.assertEqual(self.gh.writes, writes)

    def test_repos_it_did_not_make_are_refused(self):
        self.gh.info = {"private": True, "delete_branch_on_merge": True}
        self.gh.commits = [{"sha": "b", "commit": {"message": "other work"}}]
        with self.assertRaisesRegex(rs.Stop, "did not start"):
            self.run_it()
        self.gh.info["private"] = False
        with self.assertRaisesRegex(rs.Stop, "other visibility"):
            self.run_it()
        self.gh.info, self.gh.login = None, "someone"
        with self.assertRaisesRegex(rs.Stop, "signed in as someone"):
            self.run_it()
        self.assertEqual(self.gh.writes, [])

    def test_an_edited_folder_is_refused(self):
        (self.dir / "AGENTS.md").write_text("changed")
        with self.assertRaisesRegex(rs.Stop, "not what `new` writes"):
            self.run_it()
        self.assertEqual(self.gh.writes, [])


if __name__ == "__main__":
    unittest.main()
