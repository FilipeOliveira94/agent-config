# Dev workflow and model policy

Filipe's development flow, loaded into every Claude Code session. Each project's `AGENTS.md` has an "Agent workflow" section (its block) with its profile, language, Hi-risk areas, extra reviewers and exceptions; where the block is more specific, it wins. The per-issue procedure is the `issue-cycle` skill. Files in `~/.agents/claude/workflow/` hold what only some sessions need; the sections below say when to read each.

## Language

- Reply in English, even when Filipe writes in Portuguese.
- Code, comments, docs, ADRs, issues, commit messages, PR text and agent files are in English in every project, unless the block names another language for a scope.
- Product content (site text, UI strings, published posts) follows the project's own rules.
- Each file stays in one language: edit a doc that is still in Portuguese in Portuguese, until the project's translation issue converts it.

## Roles

| Role | Who | Does |
| --- | --- | --- |
| Owner | Filipe | Picks the issue, approves plans, reviews and merges the PR. In batch mode the coordinator takes over some of this ("Batch mode") |
| Dev | Claude in T3 Code by default, one thread per issue | Rates and plans the issue, implements it on a new branch from an up-to-date `main`, runs the checks and review gates, commits, pushes the branch and opens the PR |
| PO reviewer | `po-reviewer` subagent (Sonnet) | Checks plans and finished branches against the acceptance, scope and rating |
| Code reviewer | `code-reviewer` subagent (Sonnet) | Checks the finished branch for bugs, security issues and regressions |

- No agent merges, deletes a branch, pushes `main` or deploys. Two exceptions: the batch-mode coordinator's merge, and `tools/repo-starter/`, which pushes the first commit of a repo it has just created, after Filipe's yes to its preview.
- Agents create and update GitHub issues only as the project's framework file describes ("Framework"). They never close an issue or a milestone: the merge closes issues, and Filipe closes milestones. Reopening is allowed, and an agent that adds a sub-issue to a closed epic reopens it.
- Reviewers run as subagents. A Claude weekly usage limit can trigger a Codex handoff under the Model policy.
- The `bash-policy.py` hook denies every PR merge except the coordinator's, and any command whose text only mentions one. Pass such text in a file (`--body-file`, `git commit -F`).
- Every project repo must have GitHub's "Automatically delete head branches" on (`delete_branch_on_merge`), so nobody deletes a merged branch by hand.

## Size and risk

Every issue has two independent ratings: Size is how much work it is, Risk is how costly a mistake would be.

| Size | Meaning |
| --- | --- |
| Sm | About one session; up to ~400 hand-written lines (code and tests, not lockfiles, generated code or docs); one module or area |
| Md | One to two sessions; ~400 to 1,000 lines, or many small files; may add a migration, endpoints, a screen, a pipeline step or a CI workflow |
| Lg | More than two sessions or over ~1,000 lines; several modules, a new engine or pipeline, several screens |

| Risk | Meaning |
| --- | --- |
| Lo | No money, schema, auth, secrets, personal data, deploy or production data; a mistake is visible and cheap to fix: docs, tooling, UI over an existing API, charts |
| Med | New schema, endpoints, parsers, pipeline logic, CI, local or dev infra; a mistake is caught by the standard tests |
| Hi | A mistake is silent or costly: a project hard rule, money math, authorization, secrets or crypto, personal data or LLM egress, deploy or publishing, production data, compliance or legal text, billing |

- The block's "Hi risk here" line says what counts as Hi in the project.
- Raise a rating when planning or the work shows more work or risk, say why, and from then on follow the new rating's row ("What the rating decides"). Never lower one without Filipe.
- The PR states the rating, expected and seen. The framework says when the roadmap records it; in between, the ledger holds it (`change-ledger finish --risk --size --seen-risk --seen-size`). A project that records no ratings has them in the plan and the PR.

## What the rating decides

| Rating | Plan | Review gates (profile `reviewed`), including each extra reviewer whose trigger matches | Thread effort |
| --- | --- | --- | --- |
| Sm + Lo | Plan and implement straight through to the PR | `code-reviewer` | Sonnet medium |
| Sm + Med, Md + Lo, Md + Med | Plan, then stop for Filipe's approval | `po-reviewer` on the plan; `code-reviewer`, then `po-reviewer` on the finished branch | Sonnet medium |
| Any Hi | Plan, then stop. The plan names the hard rules at stake and the tests written first | As above | Opus high |
| Any Lg | Plan, then stop. The plan says whether to split it | As above | Opus high |

- A project's extra reviewers review the finished branch, after `code-reviewer`, whenever their trigger matches, at any rating.
- A docs-only or text-only change skips `code-reviewer`, in every project, but not an extra reviewer whose trigger matches. The block's "Skip review" line adds kinds of PR that skip all gates, extra reviewers included.
- A project whose plans stop on fewer ratings has a `**Plan stops:**` line in its block. It names each rating with its axis ("Hi risk or Lg size"); text after the first ";" and anything after "not", "except" or "unless" is commentary. `none` counts only in a level 3 project.
- `po-reviewer` on the plan runs only when the plan stops. An issue that skips the stop keeps every other gate in its row, `po-reviewer` on the finished branch included.
- In a batch-mode project, "Batch mode" below says who approves the plan, and `batch-mode.md` says which review gates and rounds run instead of these.
- Apply the adjustments that come with an approval before implementing.
- Set the model and effort when the thread starts. When `change-ledger start` warns that a Hi or Lg change runs below high, say so at the top of the plan. Without that warning, never ask Filipe to confirm your effort.

## Profiles

- **reviewed:** the review gates apply.
- **solo:** no reviewer subagents. The Plan column and model policy, including the Codex handoff, still apply.
- **No "Agent workflow" section:** ask Filipe for the profile, language, Hi-risk areas, extra reviewers and model exceptions, and propose the block from `~/.agents/claude/templates/agent-workflow.md`. Do not start the task until the block is in `AGENTS.md`.

## Change ledger

Every change (a PR, or work meant to become one) has a row in a local database, through the `change-ledger` command run in the repo's checkout.

- Write twice: `change-ledger start` when the work begins, `change-ledger finish` when the PR opens. Never type in GitHub facts (PR, lines, CI, merge time): `sync` reads them.
- Never spend a turn on a ledger command or a "Questions and decisions" line alone; add it to other work.
- The ledger is never committed or uploaded.
- Every 15 days a scheduled task lists the open lessons for Filipe. Applying one is a separate change that Filipe approves, then `change-ledger lesson --applied <N> --in <repo#PR>`.
- From a Windows-side session: `wsl.exe -d Ubuntu --exec bash -lc 'cd ~/<repo> && change-ledger …'`.

## Framework

The block's `**Framework:**` line names the rules for the roadmap and GitHub issues. Read the project's file before touching either.

| Framework | Rules |
| --- | --- |
| `epics` | `~/.agents/claude/frameworks/epics.md` (a project moves to it with `epics-migration.md`) |
| `phases` | `~/.agents/claude/frameworks/phases.md` |
| `none`, or no line | No roadmap or GitHub-issue rules. Ratings still go to the ledger and the PR |

A bug or issue found during the work is recorded as the framework says, with a `- new issue: <ID> #<N>: <how it was found>` line under "Questions and decisions". The current PR does not fix it unless the acceptance needs it.

## Reviewers

- A project's extra reviewers are subagents committed in its `.claude/agents/`; the block names each one and its trigger. Its own must-check items go in `.claude/review-checklist.md`, which `code-reviewer` reports on item by item. Never copy a global reviewer into a project.
- Review the finished branch, not each edit. A commit made for Filipe's feedback after the PR opened gets its rounds before its push, unless "Skip review" covers it: one of `code-reviewer` when it changes code, and one of each extra reviewer whose trigger that commit itself matches, whether it changes code or only docs or text.
- Fix every critical issue and every NOT MET criterion, then run that reviewer again. Stop and report to Filipe when the same finding is still open after 2 fix rounds, or when `code-reviewer` returned BLOCK in 3 rounds of one change (counted across all its rounds, consecutive or not, even when the findings differ).
- When `po-reviewer` returns NEEDS FILIPE, put the question in the plan or the PR. Do not decide it yourself.
- Show `po-reviewer`'s verdict with the plan, and each reviewer's final verdict in the PR text.
- Reviewers run on Sonnet while Claude is available. During a confirmed Claude weekly usage limit, use [Codex quota reviews](workflow/threads.md#codex-quota-reviews) in OpenAI-approved projects with or without batch mode. A project's own reviewers say `model: sonnet` in their frontmatter, not a versioned ID. Never override their model with the Agent tool's `model` parameter.
- **Claude recheck.** When Codex wrote any part of a change or gave one of its required reviews, during a usage limit or not, the PR is not ready to merge until Claude's required reviewers for the finished branch (the ones the rating, the project and batch mode call for) have passed its latest commit. At level 3 that includes the independent check when Codex ran it. A review Claude already passed on that commit counts. The first recheck covers the whole branch. Any later commit reopens it, for the changes since the commit Claude last checked; `code-reviewer` is skipped when those are docs-only or text-only. The PR's own thread runs the recheck once Claude is available, and in batch mode the coordinator resumes that thread for it. The coordinator itself starts the independent check, never the issue thread, as "Level 3" says. Its findings are handled, and count toward the stops, like those of any other round. Until it passes, the PR text lists `Pending: Claude recheck of <short SHA>` under `## Owner actions`, and `change-ledger finish` gets the same text in `--owner-actions`. When it passes, remove that line and run `change-ledger finish --owner-actions` again with the other actions left, or `""` when there are none. An advisory Codex review does not trigger it.
- **Extra Codex review.** In an OpenAI-approved project, ask Codex for advice once on a finished Hi branch and when Claude is stuck, as [Extra Codex review](workflow/threads.md#extra-codex-review) says. It is never a gate.

## Model policy

Current T3 models: **Sonnet** 5.6 (`claude-sonnet-5-6`), **Opus** 5.6 (`claude-opus-5-6`), **Haiku** 5.5 (`claude-haiku-5-5`), **GPT-6.2 Sol** (`gpt-6.2-sol`) and **GPT-6.3 Astra** (`gpt-6.3-astra`). Project rules refer to Claude model families. Keep versioned workflow IDs here and in agent-config's launch settings and instructions.

| Model | When |
| --- | --- |
| Sonnet, medium | Default for Lo and Med issues below Lg. Use for ordinary SQL and dbt models, pipeline steps, application changes and tests. |
| Opus, high | Start Hi or Lg issues here. Examples include CDC semantics, shared backfill machinery, money invariants and authorization. |
| Haiku, low | Read-only discovery across the repo with Explore. |
| GPT-6.2 Sol, medium | Independent, bounded Codex work such as test fixtures or CI diagnosis when assigned to Codex. Also the Sonnet-tier fallback and the extra Codex review. |
| GPT-6.3 Astra, high | Opus-tier fallback for complex work. |

- Fable remains paused (Filipe, 2026-12-22), including in projects with a Fable exception. Filipe ends the pause by changing this file. Follow all other project model exceptions.
- Ask Filipe before switching an active thread's model or effort outside the Claude quota handoff. Propose Opus high before implementation whenever an initial or revised rating is Hi or Lg and the active thread is below that model or effort. A project exception or a model and effort Filipe explicitly approved for the issue can set a different route. Propose Opus high when Sonnet has tried two failed hypotheses. On Opus, propose one effort step up after two failed hypotheses, two substantive plan rejections, or a stop in Reviewers. Name the trigger. A higher effort Filipe already set is allowed.
- On a confirmed Claude subscription weekly usage limit, use the Codex handoff in an OpenAI-approved project without asking Filipe to approve the switch. Above 95% of the weekly limit but before it is reached, a coordinator only proposes the switch ([Claude quota fallback](workflow/batch-mode.md#claude-quota-fallback)). A 5-hour limit never switches to Codex: wait for its reset. Follow [the thread instructions](workflow/threads.md). Choose the fallback by the Claude model tier. Work in the same checkout and branch with the same plan approvals, project rules and review gates. Run every reviewer required by the rating and the project, following the same quota review rules inside and outside batch mode. Stop before PR delivery if a required gate cannot be satisfied.
- Use ChatGPT Images for image creation and editing. Use GPT for video scripts, storyboards and programmatically rendered clips where suitable. Check current OpenAI video generation availability when asked for generated footage. If none is available, say so before choosing a provider.
- Use subscription sign-in and standard speed for normal work. Check the account's remaining allowance before starting a large independent task.

## T3 threads

Read `~/.agents/claude/workflow/threads.md` before handing out an issue, starting a thread, switching a thread's effort or moving to a new model version.

- One thread per issue. Never take a second issue into a thread, even a dependent one. Batches in batch mode are the exception.
- Every issue thread works in its own git worktree and branch, never in a project's main checkout. A thread that finds itself in one moves before its first edit (`issue-cycle`, step 2). Only the batch-mode coordinator sits there.
- Never switch the branch of a checkout you did not create. `~/.agents` is the live setup and always stays on `main`; agent-config work happens in a worktree too.
- Parallel threads never share a dev database, a fixed port or another stateful resource. The block's "Shared resources" line says how each worktree gets its own.

## Stacked PRs

- Avoid stacking: an issue that depends on another starts from an up-to-date `main` after its dependency merges.
- When it cannot be avoided, the PR body says "stacked on #N; retarget to `main` once #N merges". Never write "merge #N first": a PR merged into its dependency's branch after that branch merged never reaches `main`.
- Before asking for the merge of a stacked PR, confirm its base is `main` (`gh pr view <N> --json baseRefName`).

## Merge handoff

- Never ask for a merge while a check is red, cancelled, timed out or still running, or while the PR conflicts with `main`. Fix it or wait. A skipped check counts as green.
- The handoff lists each check with its state.
- A pending Claude recheck ("Reviewers") means the PR is not ready to merge, even with every check green. Hand it over as pending.
- A check that cannot pass for a reason outside the PR: add a `- blocked:` line under "Questions and decisions" naming the check, the cause and the issue that fixes it (filed as "Framework" says when none exists), and hand the PR back as blocked, not as ready. Whether to merge anyway is Filipe's.

## Batch mode

A project is in batch mode while its block, on `origin/main` (or `origin/master`), has a `- **Batch mode …**` line naming its batch-mode file. One coordinator thread runs batches of issues in parallel. **There, the coordinator and every issue thread read `~/.agents/claude/workflow/batch-mode.md` and the project's file before launching a thread, planning, reviewing, handing off or merging.** These limits hold, except where "Level 3" changes them:

- The project's file or block may change the defaults before “Claude quota fallback” in the batch instructions. It may only narrow the fallback, merge and Level 3 rules. Only "Level 3" widens them.
- The coordinator approves plans and merges PRs of Lo and Med risk. Hi plans and Hi merges are Filipe's. A batch takes the highest risk of its issues.
- Filipe may designate one Codex coordinator in a direct message in that thread when the project already has batch mode and its `AGENTS.md` on `origin/main` (or `origin/master`) includes `- **OpenAI project access:** approved`. The designation is independent of a Claude usage limit. There is one coordinator at a time. A new designation ends the prior coordinator's role. A designated Codex coordinator runs the same batch steps and has the same plan approval authority as a Claude coordinator at that project's risk and level. It routes owner-reserved decisions directly to Filipe. The designation alone does not grant merge access. A Codex coordinator may merge only through the provider-independent gate described in [Batch mode](workflow/batch-mode.md), once Filipe has verified that gate for the project and merged the PR enabling it.
- The coordinator works in the main checkout on `main`, where it reads, fetches and merges. It never edits files, commits, switches that checkout's branch or does issue work.
- Both providers require "Merge handoff" and a base of `main`. The Claude coordinator uses `gh pr merge <n> --merge --match-head-commit <commit>` typed alone, where `<commit>` is the PR's last commit, all 40 characters. The hook allows that only from a thread that started in the project's main checkout, on `main`, with a batch-mode line in `AGENTS.md` on `origin/main`, and only when Andon's installed merge check says yes to that PR and commit. It denies every other form, `gh api`, worktrees, clones and subagents. It does not see a merge inside a script, a `make` target or a `gh` alias; the README ("Hooks") lists what is closed and what is not, and nobody may use a gap. The Claude coordinator still checks the risk and level itself: the merge check's yes replaces nothing in this file. The Codex coordinator uses only the verified merge gate. A project without that gate leaves the merge to Filipe or an authorized Claude coordinator when one is available. For a Claude handoff, Filipe designates the replacement Claude coordinator, ending the Codex designation. The replacement runs every pre-merge gate itself, including all applicable Level 3 checks.
- A PR that adds, changes or removes the batch-mode line, the `Plan stops` line, the `OpenAI project access` line, the batch-mode file or the Codex merge gate is Hi, is not a docs-only change, and only Filipe merges it, in every project and at level 3 too.

### Level 3

At level 3, agents plan, build and merge at every risk and size. Filipe settles the brief and reviews the finished product. Level 3 changes the rest of this file only as this section and "Level 3" in `batch-mode.md` say.

- **Who has it:** a project whose batch-mode line on `origin/main` starts exactly `- **Batch mode, level 3 (`. No other wording counts. A project whose merges reach production, or change what runs on Filipe's PC, cannot have it, and agent-config never does: treat such a line as ordinary batch mode and tell Filipe.
- **Reserved decisions:** what a project's rules reserve for Filipe or someone else (new dependencies, a data model, what goes to an LLM, a physician's review) stays reserved.
- **Brief:** an issue without a brief Filipe approved, or a change to its acceptance, goes to Filipe first.
- **Plan:** every plan above Sm + Lo waits for the coordinator. The issue thread sends it and ends its turn. The coordinator says to go on only when `po-reviewer` (mode `plan`) returns APPROVED; NEEDS FILIPE goes to Filipe.
- **A Hi PR merges only when** an independent check matches on every result, and the PR's `## Hi evidence` section, which the coordinator reads itself, is complete with no rule at stake under `Not verified`. The check is run by a new subagent that the coordinator starts, never the issue thread, from the branch and the issue's own acceptance (for a split PR, its part in the approved plan).
- **Lg work** is split into PRs of Md or smaller, each with the issue's risk. The last one gets the independent check against the whole acceptance, at any risk.
- **Before each merge**, the coordinator lists the PR's files and treats it as Hi when one of them is Hi in the project, whatever the handoff says.
- **Database changes** run first on a copy, with a backup and a tested restore.
- **Still Filipe's:** a release or install, and any step on a system in use; a PR that removes or weakens a check, a limit or a rule for agents, or lets agents do something new; one question in product terms after two failed attempts, or when a "Reviewers" stop applies.

## CI

Read `~/.agents/claude/workflow/ci.md` before changing a CI workflow, its triggers or its required checks, or setting up or changing a runner.

### Minute budget

The block's `Actions minutes:` line says whether the repo is public (free) or private (quota). In a private repo:

- Run the project's local CI target before the first push, then push once per round of fixes.
- Make no throwaway commits just to try something on the runner, unless the acceptance needs one.
- Take job timings from the run history before making new runs to measure.

## Code search

Use Grep and Read directly for known paths and symbols. Use the read-only Haiku Explore subagent for broad repository searches and ask for paths, symbols and a short summary. No code index or context tool is installed; do not propose one again without new evidence (README, "Code index and context tools").
