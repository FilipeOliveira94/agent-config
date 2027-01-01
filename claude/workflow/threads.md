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

Use this path after a confirmed Claude subscription weekly usage limit ([what confirms it](#codex-quota-reviews)), or after Filipe's yes to a coordinator's proposal above 95% of it. A confirmed limit needs no per-switch approval. Use this route only when the project rules or a prior decision by Filipe explicitly permit sending that project's content to OpenAI. If permission is unclear or a policy restricts the transfer, stop.

1. Filipe, the coordinator, or another thread with access to the approved project prepares the handoff from the current worktree and available status. Record the current branch, worktree, accepted plan, state of the edits and checks, and the next required review. Use a short handoff with paths and status. Keep full transcripts, credentials, personal information and production records out of it. Use synthetic fixtures.
2. Select `gpt-6.2-sol` with `reasoningEffort=medium` for a Sonnet thread, or `gpt-6.3-astra` with `reasoningEffort=high` for an Opus thread. Resume the single issue in the existing thread, worktree and branch. Use a fresh provider session for the first Codex turn (`freshContext: true` with `t3_thread_send`) and send only the handoff. If the installed T3 cannot switch with fresh context, stop and report it.
3. Apply the Codex rules below. Record the fallback model and effort in the ledger's Questions and decisions so the original start record is preserved.
4. Resume at the next unchecked step.

## Codex rules

- Have Codex confirm the worktree and branch and read the canonical workflow and project `AGENTS.md`. Check the [Codex protection setup](../../codex/README.md) separately. Claude's hook registration does not carry over. The handoff carries the workflow's approval and review gates, with no authority to merge, push main, delete branches, deploy, or assume a coordinator designation from a quota handoff. Filipe may designate a separate Codex coordinator under Batch mode.
- Follow [Codex quota reviews](#codex-quota-reviews) for formal reviews. If a required gate still cannot be satisfied, report it and wait before pushing the branch or opening or updating the PR. Outside that fallback, a Codex review may help find issues ahead of the required review, as advice only ([Extra Codex review](#extra-codex-review)). Keep credentials and personal or production records out of the prompt and use synthetic fixtures.

## Codex quota reviews

During a confirmed Claude subscription limit (the weekly one), Codex can complete the agent's work in OpenAI-approved projects in both batch and non-batch mode, including formal reviews, fixes, rechecks and PR delivery. Filipe's report of the weekly limit, a usage-limit response that names the weekly limit, or `claude -p "/usage"` with the `Current week (all models)` line at 100% confirms it. When a response does not say which limit was hit, run that command. A 5-hour (session) limit does not count: wait for its reset, also when it stops a required reviewer. Do not request approval for each switch. Keep the existing scope, ratings, review counts, stop rules and project restrictions. Return to Sonnet for new reviews when available. The Claude recheck in [Reviewers](../workflow.md#reviewers) still comes before the merge.

- Start each reviewer in a fresh, independent context with enforced read-only repository access. In T3 use a new Codex review delegate in plan mode with approval-required permissions. Verify the actual read-only runtime. For plan, code and acceptance reviews, put the [complete review packet](../../codex/README.md#reviews-without-command-prompts) directly in the task. Require a tool-free verdict or NEEDS INPUT. Never request a routine file read from the reviewer. Keep runtime protections in place. Stop at the gate if read-only access cannot be enforced, a required tool has no approved equivalent or the reviewer cannot complete the checks. The developer cannot review their own work.
- Read the verdict in the reviewer's own thread (`t3_thread_read` with the delegate's thread ID): T3 can reject the callback of a reviewer with lower permissions than its caller. In its `activity` view, check that no command, tool call or approval request ran; one that did voids the verdict. No verdict is never a pass: start a new reviewer or stop at the gate.
- Give the reviewer the named role's instructions, acceptance, base and exact revision, including any staged or untracked changes. Require the same verdicts and recheck any subsequent fixes. Use Sol medium for plans and routine reviews, Astra high for Hi or Lg code reviews and Level 3 independent checks. For the independent check, send only the branch and issue acceptance as specified in [Level 3](batch-mode.md#level-3).
- Owner-reserved decisions stay with Filipe. Outside batch mode, stop for his required plan approvals and leave merges to him. In batch mode keep the separate coordinator designation, risk limits and verified merge gate. A quota handoff never authorizes direct merges.

## Extra Codex review

Advice from Codex, in an OpenAI-approved project whose Codex account has allowance left.

- **When:** once on a finished Hi branch, started together with the first required reviewer, and once each time Claude is stuck: two failed hypotheses, two substantive plan rejections, or a stop in "Reviewers".
- **How:** GPT-6.2 Sol at medium effort, at any rating, in a fresh read-only review delegate under the packet, data and verdict rules of [Codex quota reviews](#codex-quota-reviews). For a finished branch, send the complete review packet. When stuck, send the problem, each attempt and what it showed.
- **Advice only:** it never replaces a gate, lifts a stop, or delays a required review, a report to Filipe or the PR. The effort proposal in the Model policy still goes out. Check each finding against the code; a fix for one that holds goes through the normal checks and required reviewers, and after the PR opened it gets the same rounds as a feedback commit, with no `- feedback:` line. Do not wait for the advice or retry it.
- **Record:** `change-ledger log note "codex-advisory: <findings, and which held>"`, or `"codex-advisory skipped: <why>"` when one of these moments came in an approved project and no review ran, or none had answered by the time the PR was handed off. Do not write it as a reviewer line in the PR text, which would count as a review round.

## A new model version

Update the IDs in the Model policy, here, relevant subagent frontmatter and the Claude settings fragment. Check the model and effort in the T3 catalog and review the example model IDs in `change-ledger start --help`. Update any overridden user-level model values separately. The installer adds missing settings only.
