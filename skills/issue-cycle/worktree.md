# Leaving a main checkout

For a thread that finds itself in a project's main checkout (`issue-cycle`, step 2). Do not edit there and do not switch its branch.

1. Still in the main checkout, fetch and keep the worktree folder out of its status, in one command: `git fetch origin && f=$(git rev-parse --git-path info/exclude) && for p in '.claude/worktrees/' 'change-ledger-*.md'; do grep -qxF "$p" "$f" || echo "$p" >> "$f"; done`. Inside the worktree the session refuses git commands it cannot confirm stay there.
2. Load `EnterWorktree` with ToolSearch and call it with a short name. It creates `.claude/worktrees/<name>` from `origin/main` and moves the session there.
3. Rename the branch and re-read the "Agent workflow" block, which may be newer than the main checkout's: `git branch -m <type>/<slug> && awk '/^## Agent workflow/{f=1;print;next} /^## /{f=0} f' AGENTS.md`.

In the worktree:

- Keep git commands plain. The session refuses ones it cannot confirm stay inside, such as `git -C <path>` or a `$(…)` path, and edits outside the worktree.
- Keep the PR text at the worktree's root under the name `start` gave it (`change-ledger-<N>.md`, git-ignored), not in `/tmp`, which a WSL restart wipes. If `start` made it in the main checkout and it already has lines, copy it over in step 1. `finish`, run in the worktree, reads it from there.

Outside Claude Code, after step 1, run `git worktree add -b <type>/<slug> .claude/worktrees/<slug> origin/main` and give every later command that path. `finish` still finds the change through the T3 thread; outside T3, pass `--id`.
