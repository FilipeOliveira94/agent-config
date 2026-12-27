# Starting threads, switching effort, new model versions

Read this before handing out an issue, starting a thread, switching a thread's effort or moving to a new model version. The rules every thread follows are in "T3 threads" and "Model policy" in `~/.agents/claude/workflow.md`.

## Before handing out an issue

- Check its rating against the project's "Hi risk here" line: a change that touches anything on it is Hi, whatever the prompt's author estimated.
- Check its scope against merged PRs: `gh pr list --state merged --search "<ID or keywords>"`.

## Start a thread

- Title: `ISSUEID-short description`, for example `P1-03-account signup`.
- The prompt names the issue and its rating when the roadmap has one, and says to follow the repo's `AGENTS.md` and the `issue-cycle` skill.
- From WSL, with the prompt as an argument, not on stdin:

  ```bash
  t3 thread start --title '<title>' --provider claudeAgent --model claude-opus-5-6 --option effort=<medium|high> \
    --worktree origin/main --branch <type>/<slug> -- <project> "$(cat prompt.md)"
  ```

- Use `effort=high` for a Hi or Lg issue. `--option` needs `--provider` and `--model`; without it the thread takes the project's default effort in T3.
- `t3 project list` finds the project; `t3 thread show <id>` reads the result.
- The MCP tool `mcp__t3-code__t3_thread_launch` (load it with ToolSearch) does the same: `modelSelection` as below, with the rating's effort, and a `workspaceStrategy` of type `worktree` from `origin/main`.

## Switch a thread's effort

Only on Filipe's yes. Load `mcp__t3-code__t3_thread_configure` with ToolSearch, call it with no `threadId` and `modelSelection: {instanceId: "claudeAgent", model: "claude-opus-5-6", options: [{id: "effort", value: "<the effort Filipe chose>"}]}`, then end the turn: the next one runs on it. Outside T3, ask Filipe to run `/effort`.

## A new model version

Change the version line in "Model policy", the IDs in this file, the reviewers' frontmatter, `claude/settings.fragment.json` and the ID examples in `change-ledger`'s help. Then edit `~/.claude/settings.json` by hand, since `install.sh` never overwrites a value.
