# agent-config

Filipe's agent setup: the dev workflow, reviewer subagents and skills that every project uses. `install.sh` links them from the live copy, `~/.agents`, into `~/.claude`. The README covers the layout and the install.

What the guards protect, against what, and what is accepted: `docs/SECURITY.md`. Read it before changing a guard or judging a risk.

## Agent workflow

Language, size and risk, review gates and model policy: `~/.agents/claude/workflow.md` (repo `FilipeOliveira94/agent-config`).

- **Profile:** reviewed
- **Framework:** none (no roadmap; changes are tracked in the ledger and PRs)
- **Language:** English for everything
- **Hi risk here:** what agents are allowed to do (the "No agent merges…" rule, the review gates and the model policy in `claude/workflow.md`, everything in `claude/workflow/`, `tools/merge-guard/` and `skills/issue-cycle/`, and each reviewer's tools in `claude/agents/`); the default model and effort in `claude/settings.fragment.json`; `install.sh` steps that delete or overwrite files outside the repo (the link prune, the `settings.json` merge); anything that sends local files or data off the machine
- **Extra reviewers:** none
- **Skip review:** none. Changes under `skills/` and `claude/` change how agents work, so they get `code-reviewer` like code, not the docs-only skip. README.md, AGENTS.md and LICENSE are docs.
- **Model exceptions:** none
- **OpenAI project access:** approved
- **Actions minutes:** public (free)
- **Guards:** a change to a `bash-policy.py` allow or deny regex adds `--test` cases for bypass forms (substitution, heredoc to a shell, line continuation, quoted tokens, a newline, a non-ASCII space or digit inside the command). After a PASS on a guard, the reviewer's remaining warnings go to Filipe or a follow-up issue, not into another matcher change.
- **Rules files:** a PR that shortens one (this file, or one under `claude/` or `skills/`) gets a sentence-by-sentence comparison of the old and new text before the first review.
