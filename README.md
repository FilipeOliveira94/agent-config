# agent-config

Filipe's agent setup: shared skills, Claude Code subagents, and the dev workflow with its model policy. This repo holds the canonical copies; `install.sh` links them into each tool's home. Do not commit secrets.

## Layout

| Path | Content | Where it lands |
| --- | --- | --- |
| `skills/<name>/` | Skills shared by Claude Code and Codex | Linked into `~/.claude/skills/`. Codex reads `~/.agents/skills/` directly |
| `claude/workflow.md` | Dev workflow: language, roles, Size and Risk rating, review gates, model policy and escalation | Imported by `~/.claude/CLAUDE.md`, so every Claude Code session loads it |
| `claude/workflow/` | The parts of the workflow only some sessions need: `batch-mode.md`, `ci.md`, `threads.md` | Read in place from `~/.agents/claude/workflow/` when `workflow.md` says so |
| `claude/agents/` | Sonnet reviewers and the read-only Haiku Explore subagent | Linked into `~/.claude/agents/` |
| `claude/hooks/bash-policy.py` | The PreToolUse hook on Bash, Monitor and the connected tools (Gmail, Calendar, Drive, Sheets, Claude Docs, artifacts): denies, asks or allows by rule, including PR merges (only a batch-mode coordinator, "Batch mode" in `workflow.md`). `bash-policy.py --test` runs its self-test | Linked into `~/.claude/hooks/`; `~/.claude/settings.json` runs it |
| [tools/merge-guard](tools/merge-guard/README.md) | Batch merge broker and client for an isolated coordinator | Disabled. Requires a trusted evidence producer and separate owner-approved deployment |
| `docs/SECURITY.md` | What the guards protect, the realistic threats, what is not defended, and which guard covers what | Read in place |
| `claude/frameworks/` | Project-management frameworks a project opts into with `**Framework:**`: `epics.md` (and `epics-migration.md`, the migration contract) and `phases.md`; `none` has no file ("Framework" in `workflow.md`) | Read in place from `~/.agents/claude/frameworks/` |
| `claude/templates/agent-workflow.md` | The "Agent workflow" block each project keeps in its `AGENTS.md` | Written by `tools/repo-starter/` for a new project; copied by hand into an existing one |
| `claude/templates/epics/` | Epics framework templates: `ROADMAP.md`, `PROJECT_STATUS.md`, epic doc, epic and issue bodies, PR lines, milestone-close checklist, migration proposal | Copied by hand into a project |
| `claude/templates/pr-text.yml` | The PR-text check of the epics framework: a PR names its issue and its epic ("PRs and links" in `claude/frameworks/epics.md`); reads the prefix from `AGENTS.md` | Copied unchanged to `.github/workflows/pr-text.yml` |
| `claude/templates/ci-docs-skip.yml` | The `changes` job that lets a PR workflow skip its heavy jobs on docs-only PRs, the job shape that keeps billed minutes down, and the `ci` aggregate required check (`claude/workflow/ci.md`) | Copied by hand into a project's PR workflow |
| `claude/settings.fragment.json` | Default model and effort (Sonnet at medium) and the `permissions.ask` rules for the GitHub token | Merged into `~/.claude/settings.json` |
| `tools/skill-export/` | `export_claude_ai.py`, which builds the claude.ai copy of a skill ("Skills in the Claude app") | Run by hand, not linked |
| `tools/repo-starter/` | `repo_starter.py`, which creates a new project repo with this workflow in place ([its README](tools/repo-starter/README.md)) | Run by hand, not linked |
| `tools/sandbox-check/` | `sandbox_check.py`, which checks that a project's sandbox settings hold ("Sandbox" below) | Run by hand, not linked |
| `tools/change-ledger/` | `change-ledger`, the local database of changes per project: command, HTML report template, tests | Linked as `~/.local/bin/change-ledger` |

## Install (Linux or WSL)

```bash
git clone https://github.com/FilipeOliveira94/agent-config.git ~/.agents
~/.agents/install.sh
```

The script is safe to re-run; run it again after a pull that adds or removes a skill or an agent. It:

- links each skill into `~/.claude/skills/`, and removes links there that point at skills this repo no longer has;
- links each subagent into `~/.claude/agents/`;
- links each hook into `~/.claude/hooks/`, skipping one that is a real file there (see "Hooks" below);
- links `change-ledger` into `~/.local/bin/`;
- adds `@~/.agents/claude/workflow.md` to `~/.claude/CLAUDE.md`;
- adds the keys of `claude/settings.fragment.json` that `~/.claude/settings.json` does not have yet, after a timestamped backup. It never overwrites a value, so a model or effort set with `/model` or `/effort` stays. It does not add to a list either: when `permissions.ask` already exists, add the token rules there by hand ("Hooks" below). The file is merged, not linked, because Claude Code rewrites it.

Keep the clone at `~/.agents`, on `main`; the links point into its working tree, so switching its branch changes every session's setup. Work on agent-config in a worktree, as in any other repo ("T3 threads" in `claude/workflow.md`).

### Hooks

`~/.claude/settings.json` registers the hook as a `PreToolUse` command (`/home/<you>/.claude/hooks/bash-policy.py`, `"timeout": 60`, `"onFailure": "block"`) with the matcher below. Only a coordinator's merge needs that long: the merge check reads GitHub, and the hook refuses by itself after 50 seconds. The `^(…)$` matters: without it Claude Code matches the pattern anywhere in a tool's name.

```text
^(Bash|Monitor|Artifact.*|mcp__claude_ai_.*|mcp__claude-artifacts__.*)$
```

`"onFailure": "block"` (Claude Code 2.1.295 or later) refuses the call when the hook cannot decide: it passes its time limit, crashes or is missing. Without it, Claude Code runs the call. It covers everything the matcher names, connected tools included.

If every Bash, Monitor, artifact or connected-tool call is refused with `blocking because onFailure is "block"`, the hook file is missing or broken, and no agent can repair it with Bash. In a terminal, check that `~/.agents` is on an up-to-date `main`, run `~/.agents/install.sh`, then `~/.claude/hooks/bash-policy.py --test`. If only one very long command is refused with `timed out`, the hook is fine: put the long text in a file or split the command.

`install.sh` does not add that entry, and the only permissions it can add are the token rules in `permissions.ask` (below). The other steps are by hand.

In Claude Code sessions, PR merges are decided by the hook alone, so `settings.json` must not deny `Bash(gh pr merge*)`: a settings deny wins over the hook's allow and would block a batch-mode coordinator. It does deny the T3 MCP merge tool, which the Bash hook never sees. The hook allows one merge form, `gh pr merge <n> --merge --match-head-commit <commit>` typed alone by a batch-mode coordinator ("Batch mode" in `workflow.md`), and denies every other, including the reshaped and hidden ones (`gh api` merges, merge-queue, merges in quotes or heredocs) and any command whose text only mentions a merge.

After its own checks the hook asks Andon's installed merge check (`~/.local/share/andon/hours/andon.py may-merge --hook <n> <commit>`) about that PR and commit. Only exit 0 with exactly the line `allowed <owner>/<repo> <n> <commit>` is a yes. A refusal, an error, no answer, any other answer or a PC without Andon means no merge, and the hook shows the reason when there is one. Filipe's own merges do not pass through the hook.

One-time setup, on a machine where the hook was a plain file:

1. Pull `main` into `~/.agents`.
2. `mv ~/.claude/hooks/bash-policy.py ~/.claude/hooks/bash-policy.py.bak-$(date +%Y%m%d)`, then `~/.agents/install.sh`; it prints `linked …/hooks/bash-policy.py`.
3. In `~/.claude/settings.json` under `permissions.deny`, remove `"Bash(gh pr merge*)"` and make sure `"mcp__t3-code__pull_request_merge"` is listed.
4. Check: `~/.claude/hooks/bash-policy.py --test` ends with `N/N passed`, and `readlink ~/.claude/hooks/bash-policy.py` points into `~/.agents/claude/hooks/`.

The hook runs on every matching call, so open sessions use the new file at once. Restart a session (the batch-mode coordinator in particular) to load the changed `settings.json`.

Batch mode is on in a project while `AGENTS.md` on its main checkout's `origin/main` (or `origin/master`) ref has a `- **Batch mode` line in its "Agent workflow" section. The hook reads that local ref and the merge check reads `main` on GitHub. Both must have the line, so the allowance ends when the PR that removes it merges.

`permissions.ask` in `~/.claude/settings.json` is a backstop for when the hook is not registered, and it beats the hook's allow. Keep there the connected tools that always send, share or delete, and the seven `gh` and `git credential` rules in `claude/settings.fragment.json`, which ask before the usual commands that print the GitHub token. The hook allows those commands, so these rules are the only thing that asks. They do not catch every way to read the token (`docs/SECURITY.md`). `install.sh` adds them only when `permissions.ask` does not exist yet; otherwise add them by hand. `install.sh` never writes `permissions.deny`: on a new install, add by hand a `Read(...)` rule for each secret location: `~/.ssh/**`, `~/.aws/**`, `~/.config/gh/**`, `~/.claude/.credentials.json`, T3's own keys (`~/.t3/userdata/secrets/*.bin`), Codex's sign-in file (`~/.codex/auth.json`) and the `.env` files. Leave out `Bash(crontab*)`, `Bash(docker volume rm*)` and `Bash(dd *)`: they would ask again about calls the hook allows.

The merge rule is a guard rail against mistakes, not a security boundary. What it closes and what it does not:

- **Closed for a typed merge, by the merge check:** a PR whose risk, as the merge check rates it, is above what the project's level allows, a commit that is not the PR's last one, and a hand-moved `origin/main` ref (`git update-ref`), because the merge check reads GitHub.
- **Closed by the thread's start folder:** a thread that `cd`s into the batch-mode main checkout or into a clone. The merge check refuses a thread that started in a clone.
- **Not closed:** the hook checks where the thread started, not which thread it is. It does not see `gh` aliases, scripts or `make` targets that merge, a GraphQL query read from a file, or a command assembled entirely from variables or encoded strings. Any agent that can edit `~/.claude` can also remove the hook.

The open gaps are not accepted. A separate GitHub account for agents could close them, and Filipe has not decided on it (#58; "Not stopped yet" in `docs/SECURITY.md`).

## Sandbox

On trial in badgefier since 2026-12-31: Claude Code's own sandbox limits what shell commands can reach. `docs/SECURITY.md` says what it covers and what it leaves open. `install.sh` does not set it up. It has two parts, and does nothing in a project without the second one:

- **`~/.claude/settings.json`:** `sandbox.network.strictAllowlist` and `sandbox.network.allowedDomains`. The hosts have to be here, because Claude Code ignores a project's own host list while the strict list is on.
- **The project's `.claude/settings.local.json`, in its main checkout:** `sandbox.enabled`, `failIfUnavailable`, `allowUnsandboxedCommands: false` (without it a command can ask to run outside), the folders to hide and to write to, `permissions.blockWritesOutsideWorkingDirectories`, and the `Read(...)` and tool rules in `permissions.deny`. Worktrees use the same file, and it is not committed. Remove it and restart the thread to turn the sandbox off.

Check it with `python3 tools/sandbox-check/sandbox_check.py <a worktree of the project>`, after a change to either file and after an update of Claude Code, T3 or Ubuntu. It makes marker files in the private folders and removes them. First it proves that each way out of the shell is open without the sandbox, then that a session refuses it, and Read, Write and Edit calls too. It is a sample: one private project stands for all of them and writes are tried in a few places, so a missing rule for another project, or a folder opened by mistake, goes unnoticed. It does not try the rules for T3's preview tools and Google Sheets.

- Ubuntu's AppArmor profile for `bwrap` stops the sandbox's socket filter, so the project's file sets `allowAllUnixSockets` and hides the folders where sockets live. A socket in another place can be reached: the check lists the ones that answer.
- In `permissions.deny`, end a rule that has a `*` inside the path at the folder (`Read(~/x/name-*)`), without `/**`. With it, Claude Code expands the rule file by file and follows links, and one link in a virtualenv blocked the system's Python.
- The sandbox leaves empty placeholder files at the top of the checkout. List them in the repo's `.git/info/exclude`, or `git add -A` fails.
- The SSH keys are hidden, so a repo whose remote uses SSH cannot fetch or push. For such a repo, the project's file sets three `GIT_CONFIG_*` variables in `env` that rewrite `git@github.com:` to `https://github.com/`.
- Docker, `systemd` and a `.env` file cannot be used inside, and a server started in one command cannot be reached from the next.

## Codex protection

[Set up the guarded profile and approval hook](codex/README.md) separately in each runtime. The Claude installer leaves Codex permissions and hook trust unchanged. Both providers share the skills below.

## Skills

| Skill | Use |
| --- | --- |
| `issue-cycle` | Takes an issue from plan to an open PR |
| `module-boundaries` | Where shared logic lives when extracting repeated code or choosing a boundary |
| `browser-proof` | Proof that a browser-visible change works: statements, screenshots, passed / failed / untested |
| `plain-voice` | Second pass over prose a person reads: posts (spoken) and PR text (engineering). Adapted from unslop, MIT. Its `voice/` files hold Filipe's samples and corrections |
| `linkedin-platform-post` | Portuguese-first LinkedIn posts about data work, with an optional SVG poster |

### Skills in the Claude app

The Claude app (claude.ai, projects, Cowork) keeps its own copy of a skill, and stores only `SKILL.md`. This repo stays the source: change a skill here first, then update the app's copy. Never edit only the app's copy.

`tools/skill-export/export_claude_ai.py skills/<name>` prints the app's `SKILL.md`. Where the app needs other text (no bundled scripts, templates or `voice/` files), the skill marks it with HTML comments, which Claude Code and Codex read as comments:

- `<!-- claude-ai: begin -->` … `<!-- claude-ai: else` … `-->` `<!-- claude-ai: end -->`: the repo text, then the app's text.
- `<!-- claude-ai: include voice/samples.md -->`: inlines that file as a section, so the app's copy carries it.

Paste the output into the app's skill, or ask Claude in the app to propose the update from it. `plain-voice` and `linkedin-platform-post` use the markers today.

## Change ledger

`change-ledger` keeps one row per change, per project, in a local SQLite database. It shows which PRs merge without rework, and why work stops for Filipe. Agents write twice per issue: `start` when the work begins and `finish` when the PR opens. In between, they list each question, plan answer, review round and feedback round under "Questions and decisions" in the PR text, which `finish` reads. `change-ledger sync` reads everything else from GitHub and from each project's roadmap and `AGENTS.md` on the default branch. The rules for agents are the "Change ledger" section of `claude/workflow.md`.

| Command | What it does |
| --- | --- |
| `start` | Records a change when the work begins, creates its PR text file at the checkout's top (git-ignored through `info/exclude`), prints the dev's model and effort (with a warning when a Hi or Lg change runs below high), and prints the brief |
| `finish` | When the PR opens, and after each feedback round: records what the PR text lists under "Questions and decisions", the summary (the first paragraph of its What changed, or of a Summary in older PRs) and the seen rating, then prints the PR's CI and conflicts, and a `not ready to merge` line while a check is not green or the PR conflicts. It fails, recording nothing, when the change's GitHub issue has no `Closes #N` or `Refs #N` in the PR text, or cannot be confirmed (lookup failure, `--no-sync`); under `epics` it also needs `Part of #<epic>` (`Closes #<epic>` on the epic's last open sub-issue); under `none` it checks no link. `--no-issue-link "<why>"` is the escape for a PR that links no issue. A second run brings the record in line with the section: lines already recorded keep their time, lessons keep their number, and what `log` wrote stays. When the file is gone, it reads the PR text from GitHub |
| `brief` | What `start` prints for the repo in the working directory: open PRs with CI, conflicts, merge order and edited files; work in progress, with changes idle for 3 days flagged; open lessons; last 30 days. Syncs that project first |
| `set`, `log`, `lesson` | Corrections: one field, or one event. An event added with `log` counts on top of the PR text, so never log a line the PR text already lists. `lesson` also lists lessons and marks one applied or dropped |
| `sync` | Reads PRs (state, lines, CI, conflicts, commits after opening, merge time) and roadmap ratings. Finds every clone under `~` owned by the `gh` user, PRs nobody logged included. Warns about a PR merged in the last 30 days whose merge commit is not on the default branch (a stacked PR merged into a branch that had already merged). Also reads Claude Code's transcripts for token counts (`--no-tokens` skips it) |
| `roadmap` | At a phase's (or milestone's) start and end: compares the roadmap in the working tree with the ledger and prints each empty rating half the ledger can fill, and the filled cells the ledger disagrees with (left as is); `--write` saves the filled halves. Between those, issue PRs leave the roadmap alone and the ledger holds the ratings |
| `issues` | The roadmap in the working tree against the repo's GitHub issues, matched by the title prefix `<ID>:`. Without flags, a read-only drift report: rows not done with no issue, issues still open after their row was done or their change merged, issues with no row, IDs with two issues. `--create [ID…]` lists the issues it would make for rows not done (repo visibility, titles, labels; a roadmap with no Status column counts every row as not done); `--yes` creates them and any missing `phase:`, `risk:` and `size:` labels. The rule is `claude/frameworks/phases.md`. Under `epics`: the drift checks D1–D16 of `claude/frameworks/epics.md`; `--new "<title>"` creates an issue with its epic, type, rating, milestone, dependencies and body, and titles it `<PREFIX>-<number>`; `--new-epic <slug>` creates an epic; `--move N --epic <slug> --why` moves an issue to another epic. Each is a dry run until `--yes`. Under `none`: nothing to check |
| `migrate` | Epics: applies a reviewed migration proposal (`--plan docs/history/epics-migration.md`) to the checkout's GitHub repo: labels, milestones, epic issues, titles, bodies, sub-issue parents, dependencies and comments. Checks the file first (V1–V15) and writes nothing on an error; a dry run until `--yes`; `--show-body N` prints the body it would write for issue N; a re-run makes only what is still missing. It closes nothing: it prints the close commands for Filipe |
| `milestone [title]` | Epics: a milestone's open and closed issues, a release-notes draft grouped by type, and the milestone-close checklist |
| `list`, `show <id>` | Recent changes as a table; one change with its event history |
| `stats` | Merge rate, clean merges, time to merge, rework, questions by reason, estimate accuracy, tokens per change (by rating, outcome and review rounds; sessions over 100M; unattributed sessions), data gaps |
| `report` | Writes `~/.local/share/change-ledger/report.html`, a self-contained dashboard with filters by project and period |
| `export` | Changes as CSV, or changes, events, lessons and roadmap issues as JSON. `--format db --out <path>` writes the whole database to a local path outside every git repository (an external disk or a private sync folder) |
| `import <path>` | Restores a `--format db` dump: into an empty ledger, or with `--replace` after keeping the current file as `ledger.db.bak-<time>` beside it |

What a change records:

| Field | Filled by | Why |
| --- | --- | --- |
| Project, issue, title, kind | `start`; sync for PRs it finds | Group by project and by roadmap issue; compare kinds (feat, fix, docs…) |
| Summary | `finish`, from the first paragraph of the PR text's What changed (or Summary) | What changed and why, in one or two sentences |
| Expected/Seen Risk, Expected/Seen Size | `start` and `finish`; otherwise the issue's rating from the roadmap | Same tags and `expected/seen` cells as the roadmaps. During a phase the ledger is the only record of the seen half; `stats` and `report` take each half from the roadmap, and an empty one from the ledger (the issue's oldest change that has it; follow-up PRs and dropped attempts do not override it) |
| Rating note | `start` and `finish` | Why a rating was set or raised |
| Status and outcome | `start` and sync | planning → pr_open → merged or closed. A draft PR stays in_progress until it is marked ready. Outcome: clean merge, merged after rework, open, dropped |
| Code lines, doc lines, measured size | Sync | Lines added outside docs, lockfiles, generated files and binaries, on the Sm/Md/Lg scale, to check the seen size |
| Commits after opening, feedback rounds | Sync; `feedback` lines in the PR text | Rework once the PR was up for review. A commit counts by its author date, so a rebase alone adds none, and a merge commit (catching up with `main`) never counts |
| CI, mergeable, conflicted | Sync | Red checks and conflicts on open PRs. Conflicted stays set once a sync saw a conflict |
| Edited paths | Sync | `brief` shows them for open and draft PRs, so an overlap shows before planning |
| Questions by reason | `finish`, from the PR text | Why work stopped for Filipe: decision, context, access, correction, blocked |
| Plan rounds and rejections, review rounds and blocks | `finish`, from the PR text | Where rework came from before the PR |
| Merge after, owner actions | `finish` | Merge order and the step Filipe takes at merge, shown in `brief` |
| Model, effort, T3 thread, profile | `start`, from the session | The model policy in practice, effort against outcome, the thread to reopen |
| Tokens | Sync, from Claude Code's transcripts under `~/.claude/projects` (subagent transcripts included) | Fresh input, output, cache reads and writes, calls, largest context, subagent share and models per change. A session matches a change by the session id `start` and `finish` record, then by the T3 thread (read-only from T3's state database), then by a feature branch it ran on; sessions that match nothing count as the project's unattributed total. A call written as several entries counts once. Totals stay after Claude Code deletes the transcripts (`cleanupPeriodDays`) |
| Opened, merged, time to merge | Sync | How long PRs wait. Opened is when the PR was up for review: for a draft, when it was marked ready |
| Lessons | One `lesson for …` line per PR, through `finish`, kept only when a review round blocked | What would have prevented the blocking round, where the fix belongs, and the PR that applied it; reviewed every 15 days |

Definitions:
- **Clean merge:** merged with no commit written after the PR was up for review and no feedback round.
- **Merge rate:** merged PRs out of merged plus closed-without-merging PRs.
- **Questions per change:** counted only on changes agents started with `start`, because PRs found by sync carry no events.
- **Dependabot:** its PRs stay out of the rates.
- **Conflicts:** GitHub reports a conflict only while the PR is open, so conflicts from before the ledger existed are not in it.

The data lives in `~/.local/share/change-ledger/ledger.db` (set `CHANGE_LEDGER_DB` to move it), outside every repo, and stays on this machine.
- **GitHub:** read only, except `issues --create --yes`, `issues --new/--new-epic/--move --yes` and `migrate --yes`. The tool runs GraphQL queries for PRs and issues, `gh api` GETs for `ROADMAP.md` and `AGENTS.md`, and `gh issue list`. Those commands write only to the checkout's own repo, after a dry run: `issues --create` uses the roadmap row's title and Acceptance (or Scope) cell; `issues --new` and `--move` use the text passed to them; `migrate` uses the reviewed proposal file and the old roadmap. Nothing else posts, comments or uploads, and no command closes an issue or a milestone.
- **Dump:** `export --format db` and `import` read and write a local path only, and refuse one inside a git work tree.
- **PR text:** each change's file sits at the checkout's top (`change-ledger-<id>.md`); `start` adds `change-ledger-*.md` to the clone's `info/exclude`, so it is never committed. It is not under `.git/` because Claude Code asks for approval before every write there. A file an older version left in the git folder is still read while it exists. Its "Questions and decisions" section is published with the PR, so it never holds secrets or personal data.
- **Transcripts:** read locally (`CHANGE_LEDGER_TRANSCRIPTS` moves the folder). The ledger stores counts per session, plus the branch names, model ids and timestamps it matches on; never message text, tool input or working directories.
- **Report:** makes no network requests. From Windows, open `\\wsl.localhost\Ubuntu\home\<user>\.local\share\change-ledger\report.html`.
- **Repos:** set `CHANGE_LEDGER_ROOTS` and `CHANGE_LEDGER_OWNERS` to change which clones it scans.
- **Tests:** `python3 -m unittest discover -s tools/change-ledger` and `python3 -m unittest discover -s tools/templates` (the PR-text check's script).
- **Remove:** delete `~/.local/bin/change-ledger` and the `change-ledger` data folder.

Ledger `sync` imports available model metadata for T3 turns, native subagents, standalone Codex sessions, and Claude transcript sessions. It keeps model identifiers, provider, session identifiers, timestamps, and any requested effort that is available. Import runs with the local usage sync, so `--no-tokens` skips it. It keeps records after the source session disappears and never stores titles or message text. Codex session metadata describes the configured model. T3 usage can identify multiple models for one turn.

Use `change-ledger thread-models` to see recent usage, including sessions without a tracked change, and `change-ledger stats` for outcomes linked to a change, including native reviewer and subagent models with a known change link. A reviewer running in a separate T3 thread can appear only in the session list when that thread has no change link. Standalone Codex sessions without a known change link appear only in the session list. `change-ledger model-use --provider openai --model gpt-6.2-sol --effort medium` records a handoff when needed and keeps the original start model.

## Code index and context tools

Neither tool below is installed. Agents search code with Grep, Read and the Explore subagent ("Code search" in `claude/workflow.md`).

- **CodeGraph** (@colbymchenry/codegraph, a symbol and call graph served over MCP) was installed on 2026-11-25 and removed on 2026-12-08. Issue threads run in worktrees, which had no index, and the rules sent them to Grep there. Reviewers never ran its CLI. From 2026-11-25 to 2026-12-08, 23 of about 580 sessions in the indexed repos called it. The repos are small (100 to 260 indexed files) and much of open-data-platform is SQL and YAML, which it does not index, so Grep and Read cost little more. Its `alwaysLoad` MCP server put its instructions into every session's context.
- **Context Mode** (mksglu/context-mode) was evaluated and not installed on 2026-11-25: it needs Node 24.15, its hooks shorten output inside reviewer subagents with no setting to turn that off, and its sandbox runs commands outside `bash-policy.py`.

## Projects

Each project declares its workflow in the "Agent workflow" section of its `AGENTS.md`: profile, language, Hi-risk areas, extra reviewers, review exceptions and model exceptions. A project without that section makes Claude ask for one before its first task. Every issue is rated Size (Sm, Md, Lg) and Risk (Lo, Med, Hi); the rating decides whether Claude stops for plan approval, whether `po-reviewer` runs and the starting effort.

| Profile | Projects | What runs |
| --- | --- | --- |
| reviewed | open-data-platform, aconta, pedsletter, plantao, agent-config | Sonnet for routine work and Opus for Hi or Lg. `code-reviewer` before each code PR and `po-reviewer` above Sm + Lo. |
| solo | dra-victoria-laufer, dra-victoria-laufer-assets, filipeoliveira-hub, filipeoliveira-hub-assets | Same model routing, no reviewers |

Create a new project with `tools/repo-starter/`. A repo made any other way needs GitHub's "Automatically delete head branches" on, so merged branches go away without anyone deleting them: `gh api -X PATCH repos/<owner>/<repo> -F delete_branch_on_merge=true`.

Extra reviewers are subagent files in the project's own `.claude/agents/`; the trigger decides when one runs, not the rating. Every project uses the global `code-reviewer`; a project's own must-check items go in `.claude/review-checklist.md`, which `code-reviewer` reports on item by item (aconta keeps its hard-rule checklist there).

## Claude Max and ChatGPT Plus

Use Claude for the main coding thread and Codex for assigned independent work or a Claude quota handoff in a project approved for OpenAI. See the [model policy](claude/workflow.md#model-policy) and [T3 handoff](claude/workflow/threads.md#continue-in-codex-after-a-claude-usage-limit) for model tiers and review gates. Use ChatGPT Images for image assets.

For an existing Claude setup, run the installer after updating the live checkout to link Explore and add the Sonnet effort entry. Choose Sonnet 5.6 medium as the Claude Code and T3 default and remove the legacy `fallbackModel: ["claude-opus-5-6"]` entry from the user settings if present. The installer adds missing settings and leaves existing values in place.

## Two homes on Windows

`~` is the home of the system that starts the agent. On a Windows PC with WSL that means two homes: the Linux home and `C:\Users\<user>`. A clone in one is invisible to an agent started in the other. Claude Code threads in T3 run these projects from WSL, so install there. `install.sh` does not set up a Windows-native home.

| Agent | Path it reads, under that same home |
| --- | --- |
| Claude Code, and Claude threads in T3 Code | `.claude/skills`, `.claude/agents`, `.claude/CLAUDE.md` |
| Codex | `.agents/skills` |
