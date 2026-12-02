#!/usr/bin/env python3
"""Build the claude.ai copy of a skill from its source in skills/<name>/.

The claude.ai app stores only a skill's SKILL.md, so bundled files are not
there. A SKILL.md marks the parts that differ with HTML comments, which
Claude Code and Codex read as plain comments:

    <!-- claude-ai: begin -->
    text for Claude Code and Codex
    <!-- claude-ai: else
    text for the claude.ai copy
    -->
    <!-- claude-ai: end -->

    <!-- claude-ai: include voice/samples.md -->
    <!-- claude-ai: include LICENSE as "License (unslop)" -->

An include inlines the file as a "##" section: a Markdown file's "# Title"
becomes the section heading and its other headings go one level down; a
file without a heading needs `as "<title>"`. HTML comments that start a line
in an included file (templates) are dropped. The "else" text must not contain
"-->".

Usage: export_claude_ai.py <skill-dir> [<out-file>]
Prints the built SKILL.md, or writes it to <out-file>.
"""
import re
import sys
from pathlib import Path

SWAP = re.compile(
    r"<!-- claude-ai: begin -->\n(?P<src>.*?)\n<!-- claude-ai: else\n(?P<app>.*?)\n-->\n<!-- claude-ai: end -->",
    re.S,
)
INCLUDE = re.compile(r'^<!-- claude-ai: include (?P<path>\S+)(?: as "(?P<title>[^"]+)")? -->$', re.M)
COMMENT = re.compile(r"^<!--.*?-->[ \t]*\n?", re.S | re.M)
FENCE = re.compile(r"^(```|~~~)")


def inline(skill_dir: Path, rel: str, title: str | None) -> str:
    path = (skill_dir / rel).resolve()
    if skill_dir.resolve() not in path.parents:
        sys.exit(f"include outside the skill: {rel}")
    text = COMMENT.sub("", path.read_text()).strip("\n")
    lines, out, in_fence = text.splitlines(), [], False
    if title is None:
        if not lines or not lines[0].startswith("# "):
            sys.exit(f'{rel}: no "# Title" line; use: include {rel} as "<title>"')
        title, lines = lines[0][2:].strip(), lines[1:]
    for line in lines:
        if FENCE.match(line):
            in_fence = not in_fence
        out.append("#" + line if not in_fence and re.match(r"#{1,5} ", line) else line)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")
    return f"## {title}\n\n{body}"


def build(skill_dir: Path) -> str:
    text = (skill_dir / "SKILL.md").read_text()
    blocks = SWAP.findall(text)
    if len(blocks) != text.count("<!-- claude-ai: begin -->") or any(
        "<!-- claude-ai:" in src for src, _ in blocks
    ):
        sys.exit("each claude-ai begin needs its own else and end")
    text = SWAP.sub(lambda m: m["app"], text)
    text = INCLUDE.sub(lambda m: inline(skill_dir, m["path"], m["title"]), text)
    if "claude-ai:" in text:
        sys.exit("unmatched claude-ai marker left in the output")
    return text.rstrip("\n") + "\n"


def main() -> None:
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    out = build(Path(sys.argv[1]))
    if len(sys.argv) == 3:
        Path(sys.argv[2]).write_text(out)
    else:
        sys.stdout.write(out)


if __name__ == "__main__":
    main()
