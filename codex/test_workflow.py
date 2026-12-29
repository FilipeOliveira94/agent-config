"""Keep the shared quota rule reachable from each entry point."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class WorkflowTests(unittest.TestCase):
    def test_review_scope(self):
        rule = (ROOT / "claude/workflow/threads.md").read_text().split(
            "## Codex quota reviews\n", 1)[1].split("\n## ", 1)[0]
        for phrase in ("confirmed Claude subscription limit", "OpenAI-approved projects",
                       "both batch and non-batch mode", "Stop at the gate if read-only",
                       "Owner-reserved decisions stay with Filipe", "leave merges to him"):
            self.assertIn(phrase, rule)
        for name in ("claude/workflow.md", "claude/workflow/batch-mode.md",
                     "skills/issue-cycle/SKILL.md"):
            text = (ROOT / name).read_text()
            self.assertIn("threads.md#codex-quota-reviews", text)
            self.assertNotIn("only in OpenAI-approved batch-mode projects", text)
