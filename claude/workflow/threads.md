# Starting threads, switching models and changing versions

Read this before handing out an issue, starting a thread, switching its model or effort, or changing a model version. See the rating table and Model policy in [the workflow](../workflow.md).

## Before handing out an issue

- Check its rating against the project's "Hi risk here" line.
- Check its scope against merged PRs with `gh pr list --state merged --search "<ID or keywords>"`.

## Start a thread

- Title: `ISSUEID-short description`, for example `P1-03-account signup`.
- Name the issue and its rating in the prompt. Include the project's `AGENTS.md` and the `issue-cycle` skill.
- Use the rating and the project exceptions to select the model and effort. For a routine Claude thread, pass the prompt as an argument from WSL:

  ```bash
  t3 thread start --title '<title>' --provider claudeAgent --model claude-sonnet-5-6 --option effort=medium \
    --worktree origin/main --branch <type>/<slug> -- <project> "$(cat prompt.md)"
  ```

- For Hi or Lg, use `--model claude-opus-5-6 --option effort=high`. The T3 launcher also accepts a `modelSelection` and a worktree `workspaceStrategy` from `origin/main`.
- For independent Codex work assigned by Filipe, use the Codex provider and `reasoningEffort`. Check the project's OpenAI access before starting. Give that thread the same Codex rules and data limits as a quota handoff.
- `t3 project list` finds the project. `t3 thread show <id>` reads the result.

## Switch an active thread's model or effort

After Filipe approves, use T3's model selector or `t3_thread_configure` for the existing thread. For Claude, use instance `claudeAgent` and the `effort` option. For Codex, use instance `codex` and `reasoningEffort`. End the turn after the change. Outside T3, use Claude Code's `/model` or `/effort` for a Claude model or effort change.

## Continue in Codex after a Claude usage limit

Use this path after a confirmed Claude subscription usage limit. The handoff needs no per-switch approval. Use this route only when the project rules or a prior decision by Filipe explicitly permit sending that project's content to OpenAI. If permission is unclear or a policy restricts the transfer, stop.

1. Filipe, the coordinator, or another thread with access to the approved project prepares the handoff from the current worktree and available status. Record the current branch, worktree, accepted plan, state of the edits and checks, and the next required review. Use a short handoff with paths and status. Keep full transcripts, credentials, personal information and production records out of it. Use synthetic fixtures.
2. Select `gpt-6.2-sol` with `reasoningEffort=medium` for a Sonnet thread, or `gpt-6.3-astra` with `reasoningEffort=high` for an Opus thread. Resume the single issue in the existing thread, worktree and branch. Use a fresh provider session for the first Codex turn (`freshContext: true` with `t3_thread_send`) and send only the handoff. If the installed T3 cannot switch with fresh context, stop and report it.
3. Apply the Codex rules below. Record the fallback model and effort in the ledger's Questions and decisions so the original start record is preserved.
4. Resume at the next unchecked step.

## Codex rules

- Have Codex confirm the worktree and branch and read the canonical workflow and project `AGENTS.md`. Claude's shell hook does not run in Codex. The handoff carries the workflow's approval and review gates, with no authority to merge, push main, delete branches, deploy, or assume a coordinator designation from a quota handoff. Filipe may designate a separate Codex coordinator under Batch mode.
- Use [the batch-mode quota fallback](batch-mode.md#claude-quota-fallback) for formal reviewer substitution only in OpenAI-approved batch-mode projects. If a required gate still cannot be satisfied, report it and wait before pushing the branch or opening or updating the PR. Outside that fallback, a Codex review may help find issues ahead of the required review. Keep credentials and personal or production records out of the prompt and use synthetic fixtures.

## A new model version

Update the IDs in the Model policy, here, relevant subagent frontmatter and the Claude settings fragment. Check the model and effort in the T3 catalog and review the example model IDs in `change-ledger start --help`. Update any overridden user-level model values separately. The installer adds missing settings only.
