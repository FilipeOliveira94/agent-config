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
| Owner | Filipe | Picks the issue, approves plans, reviews the PR and merges it. GitHub then deletes the merged head branch (see below). Confirms any switch to Fable. |
| Dev | Claude Opus 5.5 in T3 Code, one thread per issue | Rates and plans the issue, implements on a new branch from an up-to-date `main`, runs the checks and the review gates, commits, pushes the branch and opens the PR. |
| PO reviewer | `po-reviewer` subagent (Sonnet 5.5) | Checks plans and finished branches against the issue's acceptance criteria, scope and rating. |
| Code reviewer | `code-reviewer` subagent (Sonnet 5.5) | Checks the finished branch for bugs, security issues and regressions. |

No agent merges, deletes a branch, pushes `main` or deploys. Agents create GitHub issues only as "GitHub issues" below describes, and never close one: the merge does. There are no PO or Reviewer bots, and no fallback to another provider.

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
- Roadmap issue tables carry two rating columns. Each cell is `expected/seen`: the estimate before the work, then what the work turned out to be.
  - **Expected/Seen Risk:** `Lo`, `Med` or `Hi`.
  - **Expected/Seen Size:** `Sm`, `Md` or `Lg`.
  - A new issue has only the expected half (`Med/-`, `Md/-`); the seen half is added at the end of its phase (`Med/Hi`, `Md/Lg`). An issue closed before ratings existed has only the seen half (`-/Lo`, `-/Sm`). A withdrawn issue has `-/-`.
  - Example row: `| P1-03 | Create website | ... | Lo/- | Md/- | ... |`.
- The roadmap changes twice per phase, not in every issue PR: PRs that edit neighbouring roadmap rows conflict with each other. The ledger holds the ratings in between. The two exceptions are in "During the phase".
  - **Phase start:** the first issue of a phase rates every issue of the phase that has no rating yet, and its PR writes those expected halves into the roadmap.
  - **During the phase:** issue PRs do not edit roadmap rows (ratings or Status), unless the project turns on per-issue rows (below). A rating given in a plan, a raised rating and the seen rating go to the ledger through `change-ledger finish` (`--risk`, `--size`, `--seen-risk`, `--seen-size`), and the PR text states them. Two exceptions: when Filipe changes an issue's scope in feedback, its PR updates that issue's row in the same commit; and a bug or issue found during the work gets a new row ("GitHub issues"). Existing rows stay untouched either way.
  - **Phase end:** the PR of the phase's last open issue records its own seen rating first (`change-ledger set --seen-risk … --seen-size …`), then runs `change-ledger roadmap --write`, which fills each empty rating half in the roadmap from the ledger and lists the cells where the two disagree (a raised rating, say) without changing them; that PR also sets the Status of the phase's issues by hand (`roadmap --write` never touches Status). An issue whose PR opens while another issue of the phase is still open is not the last one.
  - **Per-issue rows (project option):** a project whose "Agent workflow" block has `**Roadmap rows:** per issue` has each issue PR set its own row's Status (that cell of that row only; ratings still go to the ledger). The phase-end PR then sets Status only on rows that do not have it yet. `change-ledger roadmap --write` fills only empty rating halves and never touches Status. Without the line, or with `phase`, the rules above hold.
- A roadmap row or an issue's acceptance answers the plan checklist in `issue-cycle` step 1 where an item applies, so the plan can answer it from there.
- Until a roadmap has these columns, the plan and the PR state the rating.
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
- A project whose plans stop on fewer ratings says so in a `**Plan stops:**` line of its "Agent workflow" block, naming each rating with its axis ("Hi risk or Lg size"); text after the first ";" and anything after "not", "except" or "unless" is commentary. `po-reviewer` on the plan runs only when the plan stops; an issue that skips the stop keeps every other gate in its row, including `po-reviewer` on the finished branch. `change-ledger finish` reads that line to decide whether a "plan approved" line is due. Without the line, the Plan column above holds.
- The thread effort is set when the thread starts (Model policy). `change-ledger start` prints the dev's model and effort in a `Dev:` line and warns when a Hi or Lg change runs below high; on that warning the dev says so at the top of the plan. Without the warning, the dev never asks Filipe to confirm its effort.
- Approval arrives in the same thread, sometimes with adjustments. Apply them before implementing.

## Profiles

- **reviewed:** the review gates apply.
- **solo:** no reviewer subagents. Opus 5.5 only; Fable only when Filipe asks for it.
- **No "Agent workflow" section** (a new project): before the first task, ask Filipe for the profile, language, Hi-risk areas, extra reviewers and any model exceptions, and propose the block from `~/.agents/claude/templates/agent-workflow.md`. Do not start the task until the block is in `AGENTS.md`.

## Change ledger

Every change (a PR, or work meant to become one) has a row in the change ledger: a one-line summary, its Expected/Seen Risk and Size, and what it cost before the merge. It is read after the work is done, to raise the share of PRs that merge without rework and to cut the stops that need Filipe. The data is a SQLite file in WSL (`~/.local/share/change-ledger/ledger.db`), outside every repo; it is never committed or uploaded. The command is `change-ledger`, run inside the repo's checkout; `change-ledger <command> --help` lists the flags. A Windows-side session runs it as `wsl.exe -d Ubuntu --exec bash -lc 'cd ~/<repo> && change-ledger …'`.

- An issue writes to it twice, as `issue-cycle` describes: `change-ledger start` when the work begins and `change-ledger finish` when the PR opens. In between, the agent lists each question to Filipe (with its reason), plan answer, review round, feedback round and lesson under "Questions and decisions" in the PR text, and `finish` records them. GitHub facts (PR, lines, CI, conflicts, merge time) come from `change-ledger sync`: never type them in.
- Never spend a turn on a ledger command or a "Questions and decisions" line alone. Run it in the same shell command as work you are already doing, such as `gh pr create … && change-ledger finish …`, or in the same message as your next tool call. Each extra turn re-reads the whole conversation, about 125k tokens in a typical issue thread.
- `sync` (and so `start` and `finish`) also copies each change's token totals from Claude Code's local transcripts before `cleanupPeriodDays` deletes them; `show` and `stats` report them. Counts only, never transcript text, and nothing leaves the machine.
- Applying a lesson is a separate change that Filipe approves. Then run `change-ledger lesson --applied <N> --in <repo#PR>`.

## GitHub issues

Every roadmap issue that is not done (Status Delivered, Verified or Withdrawn) has one GitHub issue in the project's repo, titled `<ID>: <title>`, so `P1-03: Account signup`. That title prefix is the whole mapping; the roadmap needs no column for it, though a row may link its ID to the issue. The roadmap stays the source of truth for scope, rating and status. The issue tracks the work and holds Filipe's answers. This applies to every repo with a `ROADMAP.md` or `docs/ROADMAP.md`. The command is `change-ledger issues`, run in the repo's checkout; it only touches that checkout's own `origin` repo.

- **Project start:** once the roadmap is on `main`, run `change-ledger issues --create`. It is a dry run: it prints the repo, its visibility and each issue it would make. Show Filipe that list, and pass `--yes` only on his yes. Issues get `phase:<prefix>`, `risk:<expected>` and `size:<expected>` labels when they are created; nobody keeps the labels in step with later ratings.
- **A bug or issue found during the work:** add its row, with the expected rating (`Med/-`, `Sm/-`), to its phase's table in the same PR. Create its issue in the same command as the commit, naming that one ID: `git commit … && change-ledger issues --create <ID> --yes`. Never run `--create --yes` without IDs mid-work: that is the project-start backfill, which waits for Filipe. Then list it under "Questions and decisions" as `- new issue: <ID> #<N>: <how it was found>`. A row like this is not the current issue's scope: the current PR does not fix it unless the acceptance needs it.
- **Closing:** the PR body has `Closes #<N>` for each issue the PR completes, and `Refs #<N>` for one it only advances. GitHub closes the issue when Filipe merges into the default branch. A stacked PR closes nothing until it is retargeted to `main`. `start` prints the issue's number. `finish` fails, and records nothing, when the change's issue has a GitHub issue and the PR text has no `Closes #<N>` or `Refs #<N>` for it (`Fixes` and `Resolves` count as `Closes`). It fails too when it cannot confirm the issue: a failed lookup, or `--no-sync`. A PR that deliberately links no issue (a planning or docs PR filed under the ID) passes `--no-issue-link "<why>"` and says why in the PR text.
- **Drift:** `change-ledger issues` reports rows with no issue, issues still open after their row was done or their change merged, issues with no row, and IDs with two issues. Run it at a phase's start and end, next to `change-ledger roadmap`. Fix what it finds in that phase PR, or report it to Filipe; closing a stale issue is his.
- **Existing repos:** a one-time backfill of the rows not done, one repo at a time, each on Filipe's yes to its dry run. Done rows get no issue.

## Reviewers

- Global reviewers live in agent-config's `claude/agents/` and are linked into `~/.claude/agents/`.
- A project's extra reviewers are subagent files in its own `.claude/agents/`, committed with the repo. The "Agent workflow" block names each one and when it runs. Every project uses the global `code-reviewer`; a project's own must-check items (aconta's hard-rule checklist, for example) go in `.claude/review-checklist.md`, which `code-reviewer` reports on item by item. Do not add a project copy of a global reviewer.
- Review the finished branch, not each edit. Fix every critical issue and every NOT MET criterion, then run that reviewer again. If the same finding is still open after 2 rounds, stop and report to Filipe; he decides whether to raise the effort, switch to Fable or change the plan. Stop and report too when `code-reviewer` returned BLOCK in 3 rounds of one change (counted across all its rounds, consecutive or not, even when the findings differ), and ask for Fable by naming that trigger.
- When `po-reviewer` returns NEEDS FILIPE, put the question in the plan or the PR. Do not decide it yourself.
- Show `po-reviewer`'s verdict with the plan. Put each reviewer's final verdict in the PR description.
- Reviewers always run on Sonnet 5.5. Never override their model with the Agent tool's `model` parameter.

## Model policy

| Model | When | Who decides |
| --- | --- | --- |
| Opus 5.5, medium effort | Default for plans and implementation | Set when the thread starts |
| Opus 5.5, high effort | Issues rated Hi risk or Lg size | Set when the thread starts, from the rating |
| Fable 5.2, high effort | Opus is stuck: the same blocking finding after 2 fix rounds, `code-reviewer` returned BLOCK in 3 rounds of one change (counted across all its rounds, consecutive or not, even when the findings differ), Filipe rejected a plan twice on substance, or two failed hypotheses | Filipe, after the dev asks |
| Sonnet 5.5 | Reviewer subagents | Fixed in their frontmatter |

- The dev never switches its model or effort by itself. Every switch makes the next request re-read the whole conversation without the prompt cache, and the dev cannot tell in advance whether a cheaper setting would win that back. When a switch looks useful (the rating rose to Hi or Lg on a medium thread, or a Fable trigger fired), the dev says so. A switch happens only when Filipe decides it; the dev may then carry it out.
- Filipe may set an effort above the rating's (high or max) by hand, for example to spend end-of-week credits. That is allowed, not drift, and the dev does not flag it.
- Ask for Fable by naming the trigger. Never start a Fable thread or subagent without Filipe's yes. Size or importance alone is not a trigger. Aim for Fable on at most 10% of issues.
- On Filipe's yes, switch the thread to Fable 5.2 at high effort and end the turn; the next turn runs on Fable. In a T3 thread, load `mcp__t3-code__t3_thread_configure` with ToolSearch and call it with no `threadId` and `modelSelection: {instanceId: "claudeAgent", model: "claude-fable-5-2", options: [{id: "effort", value: "high"}]}`. Outside T3, ask Filipe to run `/model`.
- When a thread on Fable presents a plan, ask with it: implement on Fable, or switch to Opus 5.5 for the implementation? Filipe decides when he approves the plan. On "Opus", switch the thread the same way with `model: "claude-opus-5-5"` and the issue's effort, and end the turn.
- Otherwise the thread stays on Fable until it ends. If Fable's usage limit is reached, the thread moves to Opus 5.5 high; if the thread stopped on the limit, Filipe switches it.
- Follow any model exceptions in the project's "Agent workflow" block.

## T3 threads

- One thread per issue, titled `ISSUEID-short description` (for example `P1-03-account signup`). Never take a second issue into a thread: two issues in one thread is how PRs end up stacked.
- Every issue thread works in its own git worktree, on its own branch, never in a project's main checkout. Two threads in one checkout commit into each other's branches. Start the thread in a worktree (the `--worktree` flag below, or "New worktree" in the T3 thread settings). A thread that finds itself in a main checkout moves itself into a worktree before its first edit (`issue-cycle`, step 2).
- Never switch the branch of a checkout you did not create. `~/.agents` is the live copy that `install.sh` links into `~/.claude`, so it always stays on `main`; agent-config work happens in a worktree like any other repo's.
- Parallel threads in one repo must not share a dev database, a fixed port or another stateful resource either. The project's "Shared resources" line says how each worktree keeps its own.
- Start one from WSL: `t3 thread start --title '<title>' --provider claudeAgent --model claude-opus-5-5 --worktree origin/main --branch <type>/<slug> -- <project> "$(cat prompt.md)"`. Pass the prompt as an argument, not on stdin. `t3 project list` finds the project; `t3 thread show <id>` reads the result.
- The `t3` CLI has no effort flag: a new thread takes the project's default model and effort in T3 (Opus 5.5, medium). Start a Hi or Lg thread with the T3 MCP tool `mcp__t3-code__t3_thread_launch` (load it with ToolSearch) and `modelSelection: {instanceId: "claudeAgent", model: "claude-opus-5-5", options: [{id: "effort", value: "high"}]}`, or pick high effort in the thread settings when starting it.
- The prompt names the issue and its rating when the roadmap has one, and says to follow the repo's `AGENTS.md` and the `issue-cycle` skill.

## Stacked PRs

- Prefer no stacking. An issue that depends on another starts its own thread, from an up-to-date `main`, after its dependency merges.
- When stacking cannot be avoided, the PR body says "stacked on #N; retarget to `main` once #N merges". GitHub retargets it when it deletes #N's branch on merge, but not when the branch was deleted by hand or the repo lacks the setting. Never write "merge #N first": a PR merged into its dependency's branch after that branch merged never reaches `main`.
- Before asking Filipe to merge a stacked PR, the dev confirms its base is `main` (`gh pr view <N> --json baseRefName`).
- `change-ledger sync` warns about a merged PR whose merge commit is not on the default branch.

## Merge handoff

- The dev never asks Filipe to merge while a check is red, cancelled, timed out or still running, or while the PR conflicts with `main`. It fixes the check or waits for it. The handoff lists each check with its state.
- `change-ledger finish` prints a `not ready to merge` line while any of these holds.
- A check that cannot pass for a reason outside the PR (a broken runner, an outage, a timeout caused elsewhere) is not the dev's to wave through. The dev adds a `- blocked:` line under "Questions and decisions" naming the check, the cause and the issue that fixes it (filed as "A bug or issue found during the work" when none exists), and hands back the PR as blocked, not as ready. Whether to merge anyway is Filipe's.

## CI

- Each project's PR workflow starts with a `changes` job that lists the PR's files against its base. The heavy jobs (tests, build, lint) have `needs: changes` and run only when a file outside the docs list changed. The template is `claude/templates/ci-docs-skip.yml`.
- The docs list: `**/*.md`, `docs/**`, `.claude/**`, `AGENTS.md`, `CLAUDE.md`, `LICENSE`. Everything else runs the full CI, including workflow files, lockfiles and config. Pushes to `main` always run everything.
- Skip at job level, never with a workflow `paths-ignore`: a skipped job still reports a check, while a filtered workflow reports none, and a required check that never reports stays pending.
- A skipped check counts as green under "Merge handoff". `changes` is itself a required check; when it fails it stays red, so the PR is not ready. A skipped matrix job reports one check without its matrix suffix, so a required matrix leg needs an aggregate job, with `if: always()` and failing on a failed leg, as the required check instead (example in the template).
- A project's "Agent workflow" block may narrow, extend or opt out of the docs list in a `CI docs list:` line, for example when its `.md` files are built site content, prompts or test fixtures.

## Code index

CodeGraph keeps a local graph of symbols and calls in `.codegraph/` for open-data-platform, aconta and pedsletter. The static sites (dra-victoria-laufer, filipeoliveira-hub) and the asset repos have none. Setup is in agent-config's README.

- In a checkout with `.codegraph/`, ask `codegraph_explore` first about structure: where something is defined, who calls it, what a change reaches. Call it directly in the main thread; one call usually replaces an Explore subagent. Treat the source it returns as read.
- Use Read and Grep, and the Explore subagent for a large search, for what it does not index (SQL, dbt models, YAML, Markdown, config), for log hunts, and in a checkout without `.codegraph/`, such as an issue worktree.
- A reply with a staleness banner names files that changed since the last sync: Read those files.
- Subagents get no MCP tools. A reviewer runs the CLI through Bash: `codegraph callers <symbol>`, `codegraph impact <symbol>`, `codegraph explore "<question>"`.
- Never read `.codegraph/` itself; a `permissions.deny` rule blocks it.
- Context Mode is not installed (decision of 2026-11-25): its hooks cut tool output inside reviewer subagents, and its sandbox runs commands that `bash-policy.py` never sees. Long output still goes through `tail`, `grep` or a filter.
