import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from export_claude_ai import build  # noqa: E402

REPO = HERE.parent.parent


class BuildTest(unittest.TestCase):
    def skill(self, files):
        d = Path(tempfile.mkdtemp())
        for name, text in files.items():
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            (d / name).write_text(text)
        return d

    def test_swap_and_include(self):
        d = self.skill({
            "SKILL.md": "---\nname: x\n---\n\n<!-- claude-ai: begin -->\nrepo line\n<!-- claude-ai: else\napp line\n-->\n<!-- claude-ai: end -->\n\n<!-- claude-ai: include v/a.md -->\n<!-- claude-ai: include L as \"License\" -->\n",
            "v/a.md": "# Samples\n\n<!-- template\n## <x>\n-->\n\n## One\n\n```\n# not a heading\n```\n",
            "L": "MIT text\n",
        })
        out = build(d)
        self.assertIn("app line", out)
        self.assertNotIn("repo line", out)
        self.assertIn("## Samples\n\n### One", out)
        self.assertIn("# not a heading", out)
        self.assertNotIn("<x>", out)
        self.assertIn("## License\n\nMIT text", out)
        self.assertNotIn("claude-ai:", out)

    def test_include_outside_skill_fails(self):
        d = self.skill({"SKILL.md": "<!-- claude-ai: include ../etc as \"X\" -->\n"})
        with self.assertRaises(SystemExit):
            build(d)

    def test_begin_without_else_fails(self):
        d = self.skill({"SKILL.md": "<!-- claude-ai: begin -->\na\n<!-- claude-ai: end -->\nkeep\n<!-- claude-ai: begin -->\nb\n<!-- claude-ai: else\nc\n-->\n<!-- claude-ai: end -->\n"})
        with self.assertRaises(SystemExit):
            build(d)

    def test_repo_skills_build(self):
        for skill in ("plain-voice", "linkedin-platform-post"):
            out = build(REPO / "skills" / skill)
            self.assertNotIn("claude-ai:", out)
            self.assertTrue(out.startswith("---\nname: "))
        self.assertIn("## Voice samples", build(REPO / "skills" / "plain-voice"))
        self.assertIn("no bundled files", build(REPO / "skills" / "linkedin-platform-post"))


if __name__ == "__main__":
    unittest.main()
