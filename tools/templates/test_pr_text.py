"""Runs the script of claude/templates/pr-text.yml against sample pull requests.

Run from the repo root: python3 -m unittest discover -s tools/templates -v
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[2] / "claude" / "templates" / "pr-text.yml"
EPICS = "## Agent workflow\n\n- **Profile:** reviewed\n- **Framework:** epics\n- **ID prefix:** `ACO`\n"
PHASES = "## Agent workflow\n\n- **Profile:** reviewed\n- **Framework:** phases\n"


def script() -> str:
    """The `run: |` block of the workflow, unindented."""
    lines = TEMPLATE.read_text(encoding="utf-8").splitlines()
    start = next(n for n, x in enumerate(lines) if x.strip() == "run: |")
    indent = len(lines[start]) - len(lines[start].lstrip())
    body = []
    for line in lines[start + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    cut = min(len(x) - len(x.lstrip()) for x in body if x.strip())
    return "\n".join(x[cut:] for x in body) + "\n"


class PrText(unittest.TestCase):
    def run_check(self, title, body, agents=EPICS, author="FilipeOliveira94"):
        with tempfile.TemporaryDirectory() as tmp:
            if agents is not None:
                Path(tmp, "AGENTS.md").write_text(agents)
            env = {"PATH": os.environ["PATH"], "TITLE": title, "BODY": body, "AUTHOR": author}
            done = subprocess.run(["bash", "-e", "-c", script()], cwd=tmp, env=env, capture_output=True, text=True,
                                  timeout=20)
        return done.returncode, done.stdout + done.stderr

    def passes(self, *args, **kw):
        code, out = self.run_check(*args, **kw)
        self.assertEqual(code, 0, out)
        return out

    def fails(self, *args, **kw):
        code, out = self.run_check(*args, **kw)
        self.assertEqual(code, 1, out)
        return out

    def test_issue_and_epic_links(self):
        self.passes("ACO-57: cache decks", "## Summary\r\n\r\nCloses #57\r\nPart of #12\r\n")
        self.passes("feat(ACO-57): cache decks", "Refs #57\n\nPart of: #12")
        self.passes("feat: cache decks", "fixes #57\npart of #12")  # no ID in the title: any closing line
        self.passes("ACO-57: last piece", "Closes #57\nCloses #12")  # the epic's last open sub-issue
        out = self.fails("ACO-57: cache decks", "Closes #5\nPart of #12")
        self.assertIn("names ACO-57, but the body has no 'Closes #57'", out)
        self.assertIn("names ACO-57", self.fails("ACO-57: x", "Closes #570\nPart of #12"))
        self.assertIn("no 'Part of #<epic>'", self.fails("ACO-57: x", "Closes #57"))
        self.assertIn("no 'Part of #<epic>'", self.fails("ACO-57: x", "Closes #57\nCloses #57"))
        out = self.fails("docs: tidy", "Nothing linked")
        self.assertIn("names no issue", out)
        self.assertIn("no 'Part of", out)  # every problem is reported at once
        self.assertIn("names no issue", self.fails("XACO-57: x", "Part of #1"))  # not the prefix

    def test_exceptions(self):
        self.assertIn("No issue link:  docs only", self.passes("docs: tidy", "Summary\n\nNo issue link: docs only\n"))
        self.fails("docs: tidy", "No issue link:\n")  # the reason is required
        self.assertIn("bot", self.passes("Bump x", "", author="dependabot[bot]"))
        self.passes("chore: x", "Closes #3\nPart of #1", agents=EPICS.replace("`ACO`", "ACO"))

    def test_before_the_migration(self):
        self.passes("P1-41: CI check", "Closes #204", agents=PHASES)  # no Part of needed yet
        self.passes("F2-19: drop report", "Refs #95", agents=PHASES)
        self.assertIn("neither 'Closes #N' nor 'Refs #N'", self.fails("P1-41: CI check", "No link", agents=PHASES))
        self.assertIn("nothing to check", self.passes("chore: bump", "", agents=PHASES))
        self.assertIn("nothing to check", self.passes("chore: bump", "", agents=None))  # no AGENTS.md at all
        self.assertIn("no ID prefix", self.fails("x", "Closes #1\nPart of #2",
                                                 agents=EPICS.replace("- **ID prefix:** `ACO`\n", "")))


if __name__ == "__main__":
    unittest.main()
