"""Keep the shared quota rule reachable from each entry point."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = "claude/workflow.md"
BATCH = "claude/workflow/batch-mode.md"
THREADS = "claude/workflow/threads.md"
CYCLE = "skills/issue-cycle/SKILL.md"
CODEX = "codex/README.md"
GUARD = "tools/merge-guard/README.md"
EDITED = (WORKFLOW, BATCH, THREADS, CYCLE, CODEX, GUARD)


def read(name):
    return (ROOT / name).read_text()


def section(name, heading):
    """The text under a `## heading`, up to the next one."""
    return read(name).split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


def anchors(text):
    """GitHub's anchors for the headings of a Markdown text."""
    heads = re.findall(r"^#+ (.+)$", text, re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}


class WorkflowTests(unittest.TestCase):
    def assert_phrases(self, text, *phrases):
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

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

    def test_only_the_weekly_limit_switches_to_codex(self):
        found = 0
        for name in EDITED:
            for rule in re.findall(r"confirmed [^.,;]*?\blimit\b(?: \([^)]*\))?", read(name)):
                if rule == "confirmed limit":  # refers back to one already named
                    continue
                found += 1
                with self.subTest(name=name, rule=rule):
                    self.assertIn("weekly", rule)
        self.assertGreaterEqual(found, 7)
        self.assert_phrases(section(WORKFLOW, "Roles"), "A Claude weekly usage limit can trigger a Codex handoff")
        self.assert_phrases(section(WORKFLOW, "Model policy"), "A 5-hour limit never switches to Codex")
        self.assert_phrases(section(THREADS, "Codex quota reviews"),
                            "names the weekly limit", "A 5-hour (session) limit does not count")
        self.assert_phrases(read(CODEX), "when Claude reaches its weekly limit")

    def test_claude_rechecks_codex_work(self):
        self.assert_phrases(section(WORKFLOW, "Reviewers"),
                            "during a usage limit or not", "have passed its latest commit",
                            "the independent check when Codex ran it",
                            "starts the independent check, never the issue thread", "Any later commit reopens it", "`Pending: Claude recheck of <short SHA>`",
                            "An advisory Codex review does not trigger it")
        self.assert_phrases(section(WORKFLOW, "Merge handoff"), "A pending Claude recheck")
        self.assert_phrases(section(BATCH, "Handoff"), "a pending Claude recheck")
        self.assert_phrases(section(BATCH, "Codex merge gate"), "refuse a head with a pending Claude recheck")
        self.assert_phrases(section(CYCLE, "4. Review (profile `reviewed`)"), '"Claude recheck"')

    def test_extra_codex_review_is_advice(self):
        self.assert_phrases(section(THREADS, "Extra Codex review"),
                            "OpenAI-approved project", "once on a finished Hi branch",
                            "two failed hypotheses, two substantive plan rejections, or a stop",
                            "GPT-6.2 Sol at medium effort",
                            "never replaces a gate, lifts a stop, or delays",
                            "normal checks and required reviewers", "Do not wait for the advice or retry it",
                            'log note "codex-advisory: ', '"codex-advisory skipped: <why>"')
        for text in (section(WORKFLOW, "Reviewers"), section(CYCLE, "4. Review (profile `reviewed`)")):
            self.assertIn("threads.md#extra-codex-review", text)

    def test_verdicts_are_read_in_the_reviewer_thread(self):
        self.assert_phrases(section(THREADS, "Codex quota reviews"),
                            "in the reviewer's own thread", "no command, tool call or approval request ran",
                            "No verdict is never a pass")

    def test_coordinator_checks_usage_before_each_launch(self):
        self.assert_phrases(section(BATCH, "Claude quota fallback"),
                            "Before launching each thread", '`claude -p "/usage"`', "above 95%",
                            "proposes the Codex fallback to Filipe", "never leads to Codex",
                            "required reviews stay on Sonnet while Claude is available")

    def test_anchor_links_resolve(self):
        for name in EDITED:
            for path, anchor in re.findall(r"\]\(([^)#\s]*)#([^)\s]+)\)", read(name)):
                if "://" in path:
                    continue
                target = (ROOT / name).parent / path if path else ROOT / name
                with self.subTest(name=name, link=f"{path}#{anchor}"):
                    self.assertIn(anchor, anchors(target.read_text()))
