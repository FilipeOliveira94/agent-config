# Dev workflow and model policy

Filipe's main development flow, in force since 2026-11-24. Every Claude Code session loads this file through `~/.claude/CLAUDE.md`. Each project's `AGENTS.md` has an "Agent workflow" section with its profile, language, Hi-risk areas, extra reviewers and exceptions; where that section is more specific, it wins. The per-issue procedure is the `issue-cycle` skill.

## Language

- Filipe may write in Portuguese or English. Reply in English.
- Code, identifiers, comments, docs, ADRs, issues, commit messages, PR titles and descriptions, and agent files are in English.
- This holds in every project, current and future, unless the project's "Agent workflow" block names another language for a scope (for example "site content: pt-BR").
- Product content (site text, UI strings, published posts) follows the project's own rules. It is content, not documentation.
- A repository that still has Portuguese docs keeps each file in one language: edit a file in its current language until the project's translation issue converts it.

## Roles

| Role | Who | Does |
| --- | --- | --- |
| Owner | Filipe | Picks the issue, approves plans, reviews the PR and merges it (in batch mode, the coordinator approves Lo and Med plans and merges green Lo and Med PRs, and Hi ones in a level 3 project; see "Batch mode" and "Level 3" below). GitHub then deletes the merged head branch (see below). Decides any switch of a thread's model or effort. |
| Dev | Claude Opus in T3 Code, one thread per issue | Rates and plans the issue, implements on a new branch from an up-to-date `main`, runs the checks and the review gates, commits, pushes the branch and opens the PR. |
| PO reviewer | `po-reviewer` subagent (Sonnet) | Checks plans and finished branches against the issue's acceptance criteria, scope and rating. |
| Code reviewer | `code-reviewer` subagent (Sonnet) | Checks the finished branch for bugs, security issues and regressions. |

No agent merges, deletes a branch, pushes `main` or deploys. The one exception is the batch-mode coordinator's merge ("Batch mode" below). `tools/repo-starter/` also pushes the first commit of a repo it has just created, after Filipe's yes to its preview. Agents create and update GitHub issues only as the project's framework file describes ("Framework" below; under `epics`: issues, labels, milestones on Filipe's request, sub-issue parents, dependencies and comments; under `phases`: issue creation; under `none`: nothing is required), and never close an issue or a milestone: the merge closes issues, and Filipe closes milestones. Reopening is allowed: an agent that adds a sub-issue to a closed epic reopens it. There are no PO or Reviewer bots, and no fallback to another provider.

The global `bash-policy.py` hook (`claude/hooks/`) denies every PR merge except the batch-mode coordinator's plain `gh pr merge <n> --merge`, including merges through `gh api`, and also a command that only mentions a PR merge in its text; pass such text in a file (`--body-file`, `git commit -F`).

Every project repo must have GitHub's "Automatically delete head branches" on (`delete_branch_on_merge`; the README has the command), so nobody deletes a merged branch by hand. When that branch was the base of another PR, GitHub retargets that PR to the deleted branch's base.

## Size and risk

Every issue carries two ratings. Size is how much work it is; Risk is how costly a mistake in it would be. They are independent: an Sm change can be Hi risk.

| Size | Meaning |
| --- | --- |
| Sm | About one session; up to ~400 hand-written lines (code and tests, not lockfiles, generated code or docs); one module or area |
| Md | One to two sessions; ~400 to 1,000 lines, or many small files; may add a migration, endpoints, a screen, a pipeline step or a CI workflow |
| Lg | More than two sessions or over ~1,000 lines; several modules, a new engine or pipeline, several screens. The plan says whether to split it |

| Risk | Meaning |
| --- | --- |
| Lo | No money, schema, auth, secrets, personal data, deploy or production data; a mistake is visible and cheap to fix: docs, tooling, UI over an existing API, charts |
| Med | New schema, endpoints, parsers, pipeline logic, CI, local or dev infra; a mistake is caught by the standard tests |
| Hi | A mistake is silent or costly: a project hard rule, money math, authorization, secrets or crypto, personal data or LLM egress, deploy or publishing, production data, compliance or legal text, billing |

- The project's "Agent workflow" block says what counts as Hi there.
- Where the roadmap records ratings and when it changes is the framework's rule ("Framework" below): at phase start and end under `phases`, at milestone start and end under `epics`. Between those, the ledger holds the ratings (`change-ledger finish --risk --size --seen-risk --seen-size`).
- A roadmap row or an issue's acceptance answers the plan checklist in `issue-cycle` step 1 where an item applies, so the plan can answer it from there.
- Until a project records ratings (or under `none`), the plan and the PR state the rating.
- Raise a rating when planning shows more work or risk, and say why. Never lower one without Filipe.
- State the rating, expected and seen, in the PR.

## What the rating decides

| Rating | Plan | Review gates (profile `reviewed`) | Thread effort |
| --- | --- | --- | --- |
| Sm + Lo | Plan and implement straight through to the PR | `code-reviewer` | Opus medium |
| Sm + Med, Md + Lo, Md + Med | Plan, then stop for Filipe's approval | `po-reviewer` on the plan; `code-reviewer`, then `po-reviewer` on the finished branch | Opus medium |
| Any Hi | Plan, then stop. The plan names the hard rules at stake and the tests written first | As above, plus the extra reviewers whose trigger matches | Opus high |
| Any Lg | Plan, then stop. The plan says whether to split it | As above | Opus high |

- A change that is only docs or text skips `code-reviewer`, in every project. A project's "Skip review" line adds kinds of PR that skip all gates.
- Profile `solo` uses the Plan and effort columns and skips the review gates.
- A project whose plans stop on fewer ratings says so in a `**Plan stops:**` line of its "Agent workflow" block, naming each rating with its axis ("Hi risk or Lg size"); text after the first ";" and anything after "not", "except" or "unless" is commentary. `po-reviewer` on the plan runs only when the plan stops; an issue that skips the stop keeps every other gate in its row, including `po-reviewer` on the finished branch. `change-ledger finish` reads that line to decide whether a "plan approved" line is due. Without the line, the Plan column above holds. `none` counts only in a level 3 project, where the coordinator has every plan above Sm + Lo reviewed instead ("Level 3" below).
- The thread effort is set when the thread starts (Model policy). `change-ledger start` prints the dev's model and effort in a `Dev:` line and warns when a Hi or Lg change runs below high; on that warning the dev says so at the top of the plan. Without the warning, the dev never asks Filipe to confirm its effort.
- Approval arrives in the same thread, sometimes with adjustments. Apply them before implementing.
- In batch mode, the coordinator approves Lo and Med plans, and the review gates are the ones in "Batch mode" below.

## Profiles

- **reviewed:** the review gates apply.
- **solo:** no reviewer subagents. Opus only.
- **No "Agent workflow" section** (a new project): before the first task, ask Filipe for the profile, language, Hi-risk areas, extra reviewers and any model exceptions, and propose the block from `~/.agents/claude/templates/agent-workflow.md`. Do not start the task until the block is in `AGENTS.md`.

## Change ledger

Every change (a PR, or work meant to become one) has a row in the change ledger: a one-line summary, its Expected/Seen Risk and Size, and what it cost before the merge. It is read after the work is done, to raise the share of PRs that merge without rework and to cut the stops that need Filipe. The data is a SQLite file in WSL (`~/.local/share/change-ledger/ledger.db`), outside every repo; it is never committed or uploaded. The command is `change-ledger`, run inside the repo's checkout; `change-ledger <command> --help` lists the flags. A Windows-side session runs it as `wsl.exe -d Ubuntu --exec bash -lc 'cd ~/<repo> && change-ledger …'`.

- An issue writes to it twice, as `issue-cycle` describes: `change-ledger start` when the work begins and `change-ledger finish` when the PR opens. In between, the agent lists each question to Filipe (with its reason), plan answer, review round and feedback round under "Questions and decisions" in the PR text, plus at most one lesson when a review round blocked, and `finish` records them. The PR text opens with a short part for Filipe and folds that record below it (`issue-cycle`, "5. Deliver"). GitHub facts (PR, lines, CI, conflicts, merge time) come from `change-ledger sync`: never type them in.
- Never spend a turn on a ledger command or a "Questions and decisions" line alone. Run it in the same shell command as work you are already doing, such as `gh pr create … && change-ledger finish …`, or in the same message as your next tool call. Each extra turn re-reads the whole conversation, about 125k tokens in a typical issue thread.
- `sync` (and so `start` and `finish`) also copies each change's token totals from Claude Code's local transcripts before `cleanupPeriodDays` deletes them; `show` and `stats` report them. Counts only, never transcript text, and nothing leaves the machine.
- A scheduled agent-config task every 15 days lists the open lessons (`change-ledger lesson --list`) for Filipe to apply or drop. Applying a lesson is a separate change that Filipe approves. Then run `change-ledger lesson --applied <N> --in <repo#PR>`.

## Framework

Each project's "Agent workflow" block names the project-management framework that its roadmap and GitHub issues follow:

| Framework | Rules |
| --- | --- |
| `epics` | `claude/frameworks/epics.md`: epics as GitHub issues with sub-issues, `<PREFIX>-<number>` IDs, the label scheme, value-named milestones (at most 3 open), milestone start and end. A project moves to it with `claude/frameworks/epics-migration.md`. |
| `phases` | `claude/frameworks/phases.md`: the phase roadmap, phase start and end, one GitHub issue per roadmap row. |
| `none` | No roadmap or GitHub-issue rules. Ratings still go to the ledger and the PR; `change-ledger finish` asks for no issue link. |

- The line is `**Framework:** epics`, `phases` or `none`. A block without it is `none`.
- Where this file or `issue-cycle` says "the framework", it means the file of the project's framework. `change-ledger start` prints the framework it read.
- A bug or issue found during the work is recorded as the framework says (a roadmap row and a GitHub issue under `phases` and `epics`), with a `- new issue: <ID> #<N>: <how it was found>` line under "Questions and decisions". It is not the current PR's scope unless the acceptance needs it.

## Reviewers

- Global reviewers live in agent-config's `claude/agents/` and are linked into `~/.claude/agents/`.
- A project's extra reviewers are subagent files in its own `.claude/agents/`, committed with the repo. The "Agent workflow" block names each one and when it runs. Every project uses the global `code-reviewer`; a project's own must-check items (aconta's hard-rule checklist, for example) go in `.claude/review-checklist.md`, which `code-reviewer` reports on item by item. Do not add a project copy of a global reviewer.
- Review the finished branch, not each edit. A code commit made for Filipe's feedback after the PR opened gets one `code-reviewer` round before its push. Fix every critical issue and every NOT MET criterion, then run that reviewer again. If the same finding is still open after 2 rounds, stop and report to Filipe; he decides whether to raise the effort or change the plan. Stop and report too when `code-reviewer` returned BLOCK in 3 rounds of one change (counted across all its rounds, consecutive or not, even when the findings differ). Both are "Opus is stuck" triggers ("Model policy" below).
- When `po-reviewer` returns NEEDS FILIPE, put the question in the plan or the PR. Do not decide it yourself.
- Show `po-reviewer`'s verdict with the plan. Put each reviewer's final verdict in the PR description.
- Reviewers always run on Sonnet. A project's own reviewers say `model: sonnet` in their frontmatter, not a versioned ID. Never override their model with the Agent tool's `model` parameter.
- Batch mode has fewer review rounds ("Batch mode" below).

## Model policy

Current versions: **Opus** means Opus 5.6 (`claude-opus-5-6`) and **Sonnet** means Sonnet 5.6 (`claude-sonnet-5-6`), here and in every project.

| Model | When | Who decides |
| --- | --- | --- |
| Opus, medium effort | Default for plans and implementation | Set when the thread starts |
| Opus, high effort | Issues rated Hi risk or Lg size | Set when the thread starts, from the rating |
| Opus, one effort step up (medium to high, high to `xhigh`) | Opus is stuck: the same blocking finding after 2 fix rounds, `code-reviewer` returned BLOCK in 3 rounds of one change (counted across all its rounds, consecutive or not, even when the findings differ), Filipe rejected a plan twice on substance, or two failed hypotheses | Filipe, after the dev stops and names the trigger; he may change the plan instead |
| Sonnet | Reviewer subagents | Fixed in their frontmatter |

- Model versions are named only in agent-config. A project's files say "Opus" or "Sonnet", so a new version needs no change there. The exception is a model the project's product or evals call: that is the project's own config. In agent-config, a new version changes the line above, the IDs in "T3 threads", the reviewers' frontmatter, `claude/settings.fragment.json` and the ID examples in `change-ledger`'s help; then `~/.claude/settings.json` by hand, since `install.sh` never overwrites a value.
- Fable is paused (Filipe, 2026-12-22): Opus 5.6 beats it on coding tasks. Do not use or propose it, even where a project's `Model exceptions` line allows it. Filipe ends the pause by changing this file.
- The dev never switches its model or effort by itself. Every switch makes the next request re-read the whole conversation without the prompt cache, and the dev cannot tell in advance whether a cheaper setting would win that back. When a switch looks useful (the rating rose to Hi or Lg on a medium thread, or an "Opus is stuck" trigger fired), the dev says so. A switch happens only when Filipe decides it; the dev may then carry it out.
- Filipe may set an effort above the rating's (high, `xhigh` or max) by hand, for example to spend end-of-week credits. That is allowed, not drift, and the dev does not flag it.
- On Filipe's yes to a higher effort, switch the thread and end the turn; the next turn runs on it. In a T3 thread, load `mcp__t3-code__t3_thread_configure` with ToolSearch and call it with no `threadId` and `modelSelection: {instanceId: "claudeAgent", model: "claude-opus-5-6", options: [{id: "effort", value: "<the effort he chose>"}]}`. Outside T3, ask Filipe to run `/effort`.
- Follow any other model exceptions in the project's "Agent workflow" block. In batch mode, one may run Lo batches on Sonnet ("Batch mode" below).

## T3 threads

- One thread per issue, titled `ISSUEID-short description` (for example `P1-03-account signup`). Never take a second issue into a thread: two issues in one thread is how PRs end up stacked.
- Every issue thread works in its own git worktree, on its own branch, never in a project's main checkout. Two threads in one checkout commit into each other's branches. The one exception is the batch-mode coordinator, which edits nothing ("Batch mode" below). Start the thread in a worktree (the `--worktree` flag below, or "New worktree" in the T3 thread settings). A thread that finds itself in a main checkout moves itself into a worktree before its first edit (`issue-cycle`, step 2).
- Never switch the branch of a checkout you did not create. `~/.agents` is the live copy that `install.sh` links into `~/.claude`, so it always stays on `main`; agent-config work happens in a worktree like any other repo's.
- Parallel threads in one repo must not share a dev database, a fixed port or another stateful resource either. The project's "Shared resources" line says how each worktree keeps its own.
- Start one from WSL: `t3 thread start --title '<title>' --provider claudeAgent --model claude-opus-5-6 --worktree origin/main --branch <type>/<slug> -- <project> "$(cat prompt.md)"`. Pass the prompt as an argument, not on stdin. `t3 project list` finds the project; `t3 thread show <id>` reads the result.
- The `t3` CLI has no effort flag: a new thread takes the project's default model and effort in T3 (Opus, medium). Start a Hi or Lg thread with the T3 MCP tool `mcp__t3-code__t3_thread_launch` (load it with ToolSearch) and `modelSelection: {instanceId: "claudeAgent", model: "claude-opus-5-6", options: [{id: "effort", value: "high"}]}`, or pick high effort in the thread settings when starting it.
- The prompt names the issue and its rating when the roadmap has one, and says to follow the repo's `AGENTS.md` and the `issue-cycle` skill. Check that rating against the project's "Hi risk here" line first: a change that touches anything on it is Hi, whatever the prompt's author estimated. Before handing out an issue, check its scope against merged PRs (`gh pr list --state merged --search "<ID or keywords>"`).

## Stacked PRs

- Prefer no stacking. An issue that depends on another starts its own thread, from an up-to-date `main`, after its dependency merges.
- When stacking cannot be avoided, the PR body says "stacked on #N; retarget to `main` once #N merges". GitHub retargets it when it deletes #N's branch on merge, but not when the branch was deleted by hand or the repo lacks the setting. Never write "merge #N first": a PR merged into its dependency's branch after that branch merged never reaches `main`.
- Before asking Filipe to merge a stacked PR, the dev confirms its base is `main` (`gh pr view <N> --json baseRefName`).
- `change-ledger sync` warns about a merged PR whose merge commit is not on the default branch.

## Merge handoff

- The dev never asks Filipe to merge while a check is red, cancelled, timed out or still running, or while the PR conflicts with `main`. It fixes the check or waits for it. The handoff lists each check with its state.
- `change-ledger finish` prints a `not ready to merge` line while any of these holds.
- A check that cannot pass for a reason outside the PR (a broken runner, an outage, a timeout caused elsewhere) is not the dev's to wave through. The dev adds a `- blocked:` line under "Questions and decisions" naming the check, the cause and the issue that fixes it (filed as "A bug or issue found during the work" when none exists), and hands back the PR as blocked, not as ready. Whether to merge anyway is Filipe's.
- In batch mode, the handoff of a Lo or Med PR goes to the coordinator instead of Filipe, as one line ("Batch mode" below); the coordinator merges only under the same conditions.

## Batch mode

A project runs batch mode while its "Agent workflow" block, on `origin/main` (or `origin/master`), has a `- **Batch mode …**` line naming its batch-mode file (aconta: `docs/batch-mode.md`). One coordinator thread runs batches of issues in parallel, approves Lo and Med plans and merges green Lo and Med PRs; Hi plans and Hi merges stay with Filipe. The rules below are defaults: the project's batch-mode file or "Agent workflow" block may change any of them, but may only narrow the merge rules, never widen them. Only "Level 3" below widens them. In every project, a PR that adds, changes or removes the batch-mode line, the `Plan stops` line or the batch-mode file is Hi, is not a docs-only change, and only Filipe merges it, at level 3 too.

- **Coordinator.** One thread in the project's main checkout on `main`, the exception to "T3 threads". It reads, fetches and merges there; it never edits files, commits or switches that checkout's branch, and it does no issue work itself. It groups the open work into batches and runs 3 or 4 issue threads at once.
- **Batches.** A thread holds a batch of issues on one screen or area, the exception to "one thread per issue". Its one PR closes each of them (a `Closes #<N>` line per issue). The batch takes the highest risk of its issues, and the size of the whole batch.
- **Plans.** A plan that stops ("What the rating decides" and the project's `Plan stops` line) goes to the coordinator when the batch is Lo or Med risk, and to Filipe when it is Hi. The thread records `- plan approved: coordinator, <adjustments or "as proposed">`.
- **Reviews.** One `code-reviewer` round, one fix round, then a re-check of the fixes only. A finding that is not a bug, a security issue or a hard-rule break is listed in the PR as a follow-up, not fixed. A finding still open after the re-check goes to Filipe ("Reviewers"). `po-reviewer` runs only on Hi work, on the plan and the finished branch; at level 3 it also reviews every plan above Sm + Lo. For UI work, the `browser-proof` table is the acceptance evidence.
- **Handoff.** The issue thread sends the coordinator one line: the PR, its risk as seen at the end, each check with its state, and each reviewer's verdict. The coordinator reads only that line, and at level 3 the `## Hi evidence` section of a Hi PR.
- **Merge.** The coordinator merges a PR only when it is Lo or Med risk (any risk at level 3, under that section's gates) and "Merge handoff" holds (every check green, no conflict, a stacked PR's base is `main`), with `gh pr merge <n> --merge` typed alone. Outside level 3 it hands Hi PRs to Filipe. The `bash-policy.py` hook allows that command only from a main checkout on `main` whose `AGENTS.md` on `origin/main` has the line, and denies every other merge, including from a worktree, a subagent or another project, with any other flag, and through `gh api`. The hook cannot see a PR's risk or level: those limits are the coordinator's rule alone.
- **Models.** A project's `Model exceptions` line may run Lo batches on Sonnet. Med batches run on Opus medium, Hi or Lg ones on Opus high ("Model policy").
- **Cost.** The target is about 15M tokens per PR. Every 5 merges, the coordinator runs `change-ledger stats --since <batch-mode start date>` and flags to Filipe each PR over 20M.
- **End.** Batch mode ends when a merged PR removes the line and the project's main checkout fetches it; until that fetch, the hook still allows the coordinator's merge.

### Level 3

At level 3, agents plan, build and merge at every risk and size. Filipe settles the brief, reviews the finished product and approves each release.

**Who is at level 3.** A project whose batch-mode line on `origin/main` starts exactly `- **Batch mode, level 3 (`. No other wording counts. A project whose merges reach production, or change what runs on Filipe's PC, cannot be at level 3, and agent-config never is: agents treat such a line as ordinary batch mode and tell him.

**Where it overrides this file.** Only the points below. Decisions that a project's own rules reserve for Filipe or for someone else (new dependencies, a data model, what goes to an LLM, a physician's review) stay reserved.

What stands in for his approval:

- **Brief.** The issue's acceptance comes from a brief Filipe approved. An issue without one, or a change to the acceptance, goes to him first.
- **Plan.** `Plan stops` is `none`, so no plan waits for Filipe, but every plan above Sm + Lo waits for the coordinator. The issue thread sends it the plan and ends its turn. The coordinator runs `po-reviewer` on it (mode `plan`) and says to go on only when the verdict is APPROVED. NEEDS FILIPE goes to him.
- **Lg work** is split into PRs of Md or smaller. The plan that `po-reviewer` approves says which part of the issue's acceptance each PR meets, and every PR keeps the issue's risk. On the last one, the coordinator runs the independent check below against the whole acceptance, at any risk.
- **Independent check, for every Hi PR.** The coordinator starts it, never the issue thread, as a new subagent that gets only the branch and the acceptance, copied from the issue (for a split PR, its part in the approved plan) and never from the PR text. It writes down the results it expects before it reads the code or its tests, then runs the branch and compares. The coordinator tells the issue thread only which results were wrong. It merges only when all of them match.
- **Evidence, for every Hi PR.** The PR text has a `## Hi evidence` section with five lines: `Effect` (what changes for a user), `Rules at stake` (each with the test that fails if it breaks), `Verdicts` (each reviewer), `Not verified` (or "nothing") and `Undo`. The coordinator reads this section itself before it merges. A missing line, or a rule at stake under `Not verified`, means no merge.
- **Database changes** run first on a copy, with a backup and a tested restore.

What still goes to Filipe:

- a release or install, and any step on a system in use;
- a PR that removes or weakens a check, a limit or a rule for agents, or lets agents do something new;
- one question in product terms after two failed attempts, or when a "Reviewers" stop applies.

Before each merge, the coordinator lists the PR's files (`gh pr diff <n> --name-only`) and treats it as Hi when one of them is Hi in the project, whatever the handoff says.

Everything else in "Batch mode" and "Merge handoff" holds.

## CI

- Each project's PR workflow starts with a `changes` job that lists the PR's files against its base. The other jobs (tests, build, the short checks) have `needs: changes` and run only when a file outside the docs list changed. The template is `claude/templates/ci-docs-skip.yml`.
- The docs list: `**/*.md`, `docs/**`, `.claude/**`, `AGENTS.md`, `CLAUDE.md`, `LICENSE`. Everything else runs the full CI on a PR, including workflow files, lockfiles and config. What runs on pushes to `main` is in "Minute budget" below.
- Skip required checks at job level, never with a workflow `paths-ignore` or `paths`: a skipped job still reports a check, while a filtered workflow reports none, and a required check that never reports stays pending. A workflow that is not a required check, such as a dependency audit, may filter by path.
- A skipped check counts as green under "Merge handoff". The required check is an aggregate job (`ci` in the template) that needs `changes` and every heavy job, runs with `if: always()`, and fails when any of them failed or was cancelled; so a failed `changes` keeps the PR not ready. The aggregate also covers matrix jobs, whose skipped legs report one check without the matrix suffix.
- A project's "Agent workflow" block may narrow, extend or opt out of the docs list in a `CI docs list:` line, for example when its `.md` files are built site content, prompts or test fixtures.

### Minute budget

Actions runs in private repos spend the account's included minutes (GitHub Pro: 3,000 Linux minutes a month); public repos run free. Each project's "Agent workflow" block says which in an `Actions minutes:` line, and for a private repo whether branch protection requires branches to be up to date before merging. The rules marked "private" apply only to private repos.

- **Push habits (private).** Run the project's local CI target before the first push. Push once per round of fixes, not once per fix. Make no throwaway commits that only exist to try something on the runner, unless the acceptance needs one. Take job timings (for a `timeout-minutes`, say) from the existing run history (`gh run list`, `gh run view <id> --json jobs`) before making new runs to measure.
- **Job shape.** GitHub bills each job rounded up to a whole minute, so a 10-second job costs a minute. Short checks (lint, format, secret scan, rule checks) are steps of one job, each with its own step name and failure message, not jobs of their own. A separate job is for heavy work that runs in parallel, a different runner or permissions, or a check that must report on its own. The template shows the shape.
- **Pushes to `main`.** Public repos, and private repos without "require branches to be up to date", run everything on `main`: nothing guarantees the PR tested the merged tree. A private repo whose branch protection requires up-to-date branches, with the aggregate `ci` as a required check, runs on `main` only what a merge can change by itself, such as release, image and deploy jobs, and does not re-run the tests the PR already passed. `schedule` and `workflow_dispatch` still run everything.
- **Dependency audits** run when a lockfile or dependency manifest changes, plus a weekly `schedule` and `workflow_dispatch`, not on every PR and push. They are not a required check, so their workflow may use `paths:` (example in the template).
- **Self-hosted runners** are for private repos only. Each runner is ephemeral (one job, then gone), never runs fork PRs, and is isolated from production: no production network, hosts or credentials. aconta's ACO-257 is the reference setup.

## Code search

Use Grep and Read, and the Explore subagent only for a broad "where is X" search across the repo, not for files you are about to edit. No code index or context tool is installed; the README's "Code index and context tools" section says why. Do not propose one again without new evidence.
