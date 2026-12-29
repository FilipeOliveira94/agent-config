# Batch mode and level 3: how they run

Read this in a project whose "Agent workflow" block has a `- **Batch mode …**` line, together with the project's batch-mode file. Who may approve and merge what is in "Batch mode" and "Level 3" in `~/.agents/claude/workflow.md`; nothing here widens it. The project's file or block may change only defaults before “Claude quota fallback”. From that heading onward it may only narrow permissions or add requirements, including at Level 3.

## The coordinator

Filipe can designate a Codex coordinator while Claude is available. It runs the batch and uses the usual Claude workers and Sonnet reviewers, subject to the project's model exceptions. For a confirmed Claude subscription limit affecting the needed worker or reviewer, it switches that stage to the fallback below without asking Filipe to approve each switch. A developer handoff does not confer a coordinator designation.

- One thread, in the project's main checkout. It groups the open work into batches and runs 3 or 4 issue threads at once.
- It reads only the one-line handoff of each PR, and at level 3 also the `## Hi evidence` section of a Hi PR.
- The cost target is about 15M tokens per PR. Every 5 merges it runs `change-ledger stats --since <batch-mode start date>` and flags to Filipe each PR over 20M.

## A batch

- A thread holds a batch of issues on one screen or area. Its one PR closes each of them (a `Closes #<N>` line per issue).
- The batch takes the highest risk of its issues, and the size of the whole batch.
- Lo and Med batches below Lg run on Sonnet medium by default. Hi or Lg batches run on Opus high. Follow the project's `Model exceptions` line. An issue worker or reviewer using the Codex fallback never takes coordinator or merge authority.

## Plans

A plan that stops ("What the rating decides" and the project's `Plan stops` line) goes to the coordinator when the batch is Lo or Med risk, and to Filipe when it is Hi. The thread records the coordinator's yes as `- plan approved: coordinator, <adjustments or "as proposed">`.

## Reviews

- One `code-reviewer` round, one fix round, then a re-check of the fixes only.
- Each of the project's extra reviewers whose trigger matches runs once on the finished branch, after `code-reviewer`, on a docs-only or text-only change too. The same limits hold: when it blocks, one fix round, then it re-checks the fixes only. A "Skip review" PR gets none.
- After the PR opened, a commit the coordinator asked for gets the same rounds as one made for Filipe's feedback ("Reviewers" in `workflow.md`). On both, the limits above hold: when `code-reviewer` or an extra reviewer blocks, one fix round, then it re-checks the fixes only.
- A finding that is not a bug, a security issue or a hard-rule break is listed in the PR as a follow-up, not fixed. A finding still open after the re-check goes to Filipe.
- `po-reviewer` runs only on Hi work, on the plan and on the finished branch. At level 3 it also reviews every plan above Sm + Lo.
- For UI work, the `browser-proof` table is the acceptance evidence.

## Handoff

The issue thread sends the coordinator one line: the PR, its risk as seen at the end, each check with its state, and each reviewer's verdict. Outside level 3, the coordinator hands Hi PRs to Filipe.

## Ending it

Batch mode ends when a merged PR removes the line and the project's main checkout fetches it. Until that fetch, the hook still allows the coordinator's merge.

## Claude quota fallback

Formal reviewer substitution applies only in batch-mode projects with OpenAI project access approved on the default branch.

- Use a provider-reported subscription usage limit as the trigger. Keep project OpenAI authorization, the existing worktree and the approved scope. Use fresh provider context for any continuing issue thread.
- Dispatch routine implementation to GPT-6.2 Sol at medium effort and Hi or Lg implementation to GPT-6.3 Astra at high effort, unless a project exception sets a different permitted route.
- When a required Sonnet reviewer is blocked by that limit, start a fresh Codex reviewer with its own context and read-only repository permissions. Stop if the runtime cannot enforce those permissions. Give it the same reviewer instructions, acceptance criteria, base and exact head, and keep the same verdicts and stop rules. Use Sol medium for plan and routine reviews. Use Astra high for Hi or Lg code review and the Level 3 independent check. The worker cannot satisfy its own review gate. If a project's extra reviewer has provider-specific tools or restrictions with no approved Codex equivalent, stop at that gate.
- Codex review verdicts satisfy their corresponding gates during the quota limit. Use Sonnet again for new reviews when it is available. Keep project-specific review and approval requirements, and route owner-reserved decisions to Filipe.

## Codex merge gate

Codex merge authority is available only after a separately verified, provider-independent gate is enabled for the project. The gate must verify the owner-designated coordinator from a trusted identity source, and verify eligibility, risk, approvals, required reviews and checks against the current PR head. Bind the merge request to that exact head SHA, and refuse it if the head changes. It must refuse requests from workers and reviewers, a missing or expired designation, a wrong project or checkout, a changed head, and blocked or owner-reserved decisions. Keep merge authority outside the agent's editable workspace. Apply the restriction to the shell and direct T3 merge path, and verify that a worker or reviewer using the same account cannot merge outside the gate.

The [merge guard](../../tools/merge-guard/README.md) requires an isolated coordinator and a trusted review record. A shared user account cannot establish that identity. Before enabling this route, verify an eligible merge and each denial in a fixture, including an exhausted Claude account or simulated quota failure. Until then a Codex coordinator can prepare a merge-ready handoff. If Claude is unavailable, send it to Filipe or wait at the merge gate.

## Level 3

- **Plan.** `Plan stops` is `none`, so no plan waits for Filipe. The coordinator runs `po-reviewer` on each plan above Sm + Lo.
- **Lg work.** The plan that `po-reviewer` approves says which part of the issue's acceptance each PR meets.
- **Independent check, for every Hi PR.**
  - The new subagent gets only the branch and the acceptance, copied from the issue (for a split PR, its part in the approved plan) and never from the PR text.
  - It writes down the results it expects before it reads the code or its tests, then runs the branch and compares.
  - The coordinator tells the issue thread only which results were wrong. It merges only when all of them match.
- **`## Hi evidence`, for every Hi PR.** Five lines in the PR text, above `## Tests`. A missing line, or a rule at stake under `Not verified`, means no merge.
  - `Effect`: what changes for a user;
  - `Rules at stake`: each with the test that fails if it breaks;
  - `Verdicts`: each reviewer;
  - `Not verified`: or "nothing";
  - `Undo`.
- **The PR's files** come from `gh pr diff <n> --name-only`.

Everything else in "Batch mode" and "Merge handoff" holds at level 3.
