---
name: issue-cycle
description: "Takes an issue (or phase) from plan to an open PR for Filipe to review and merge. Use when someone cites an issue, an acceptance criterion or a feature to build, or asks to plan, implement, verify or open the PR for an issue."
---

# Issue cycle

One issue or phase at a time. The acceptance text is the definition of done: do not pull in future issues and do not change the acceptance while building. The general rules (language, roles, size and risk, review gates and model policy) are in `~/.agents/claude/workflow.md`; the repository's `AGENTS.md` prevails on anything project-specific, including its "Agent workflow" section.

Cycle: start → rate size and risk → plan → (when the plan stops: `po-reviewer` on the plan in a `reviewed` project, and Filipe's approval) → implementation on a new branch from an up-to-date `main` → checks and tests → review gates → commit, push of the branch, PR with a summary and `finish` → CI and conflict check. The merge is Filipe's (in batch mode, the coordinator's for Lo and Med PRs), and GitHub deletes the merged head branch (`delete_branch_on_merge`). The issue thread never merges and never deletes a branch.

**Batch mode.** When the project's "Agent workflow" block has a `Batch mode` line, "Batch mode" in `workflow.md` and the project's batch-mode file change this cycle: the thread holds one batch of issues with one PR that closes each; the coordinator stands in for Filipe on Lo and Med plan approvals (`- plan approved: coordinator, …`) and on the merge handoff (one line: PR, checks, verdicts); step 4 is one `code-reviewer` round, one fix round and a re-check of the fixes only, with `po-reviewer` only on Hi work. Where this file and those rules differ, those rules win.

One thread holds one issue. Do not take a second issue into the thread, even a dependent one: that is how PRs end up stacked ("Stacked PRs" in `workflow.md`).

The change ledger ("Change ledger" in `workflow.md`) is written twice, each time inside a command you are running anyway: `change-ledger start` when the work begins and `change-ledger finish` when the PR opens. Run both from the repo's checkout. They find the change from the git branch or the T3 thread; on `main` outside T3, pass `--id <change id>` from `start`.

Between the two, keep the PR text in the file `start` printed. Under its "Questions and decisions" heading, add one line when one of these happens, inside a tool call you are making anyway (usually the first one after Filipe answers):
- Every stop for Filipe outside the plan-approval gate: `- <reason>: <question> Answer: <his answer, and the file that should have held it>`. The reasons:
  - `decision`: a choice that is Filipe's (scope, product, trade-off) and the issue did not settle;
  - `context`: information that should have been in the repo or the issue;
  - `access`: a permission, credential, setting or tool the agent could not use;
  - `correction`: Filipe corrected a result or a misunderstanding;
  - `blocked`: an environment failure, such as a usage limit, a broken tool or CI infrastructure.
- His answer to a plan: `- plan approved: <his adjustments, or "as proposed">` or `- plan rejected: <why>`.
- Each reviewer round: `- <reviewer>: <verdict>, <the findings that held>`, for example `- code-reviewer: BLOCK, no rate limit on /signup`.
  - Copy the reviewer's verdict word; `change-ledger` reads only these. `code-reviewer`: PASS, BLOCK or NEEDS INPUT. `po-reviewer`: APPROVED, CHANGES NEEDED, NEEDS FILIPE or NEEDS INPUT. A project reviewer with no verdict list: BLOCK when it reports a critical or high-severity finding or a failed must-check item (the rule `code-reviewer` uses), PASS otherwise.
  - BLOCK and CHANGES NEEDED count as blocking rounds. A reviewer that answers in other words, such as ACCEPT WITH NOTES or REJECT, is still read (as APPROVED or CHANGES NEEDED), but write the defined word.
- Each change he asks for after the PR opened, in review or in the thread: `- feedback: <what he asked>`.
- Each commit you push after the PR opened that he did not ask for (a missed step, a fix you found, a late review round): a `- lesson for …` line on what would have caught it before the PR opened. A merge of `main` into the branch needs no line.
- Each bug or issue found during the work that got a roadmap row and a GitHub issue (as the project's framework says, "Framework" in `workflow.md`): `- new issue: <ID> #<N>: <how it was found>`.
- When a question, a feedback round or a second review round could have been avoided: `- lesson for <AGENTS.md, workflow.md, the issue, a test, CI>: <what would have prevented it>`.

The section is published with the PR, so Filipe sees it in review. Never put secrets or personal data in it.

## Size and risk

Every issue carries a Size (Sm, Md, Lg) and a Risk (Lo, Med, Hi) on the scale in `workflow.md`. Use the expected half of the roadmap's "Expected/Seen Risk" and "Expected/Seen Size" columns; if there is none, estimate it in the plan with one line of reasoning; the ledger keeps it until the phase ends ("Size and risk" in `workflow.md`). The rating decides:

- **Sm + Lo:** plan and implement straight through to the PR.
- **Anything else:** plan and **stop**, unless the project's `Plan stops` line ("What the rating decides" in `workflow.md`) leaves this rating out; then go on to the PR and keep the other review gates. Present the plan in the thread and wait for Filipe's approval before touching code. Apply the adjustments that come with the approval.
- **Hi risk or Lg size:** the thread runs at Opus high, set when it starts. If `change-ledger start` warns that the effort is below high, say so at the top of the plan; without that warning, never ask Filipe to confirm your effort. Never switch your model or effort by yourself; a switch happens only when Filipe decides it ("Model policy" in `workflow.md`). For Hi, the plan names the hard rules at stake and the tests written first; for Lg, the plan says whether to split it.
- If planning shows the issue is bigger or riskier, raise the rating, say why and follow the new mode. Never lower a rating without Filipe.

## 0. Start

With your first reads of the issue, run `change-ledger start --issue <ID> --title "<issue title>" --kind <feat|fix|docs|chore|…> --model <your model id>`. Add `--risk <Lo|Med|Hi> --size <Sm|Md|Lg>` when the roadmap has no rating and you already have one. It records the change with the T3 thread and effort, creates the PR text file, prints a `Dev:` line with your model, effort and rating (plus a warning when a Hi or Lg change runs below high), prints the issue's GitHub issue number (or how to create a missing one), and prints the brief: open PRs with their CI, conflicts, merge order and the files they edit, work in progress, and the project's open lessons. Use the brief in the plan:
- An open PR that edits the same files (often `ROADMAP.md` or `PROJECT_STATUS.md`) will conflict with this branch: name it in the plan and keep your edits to those files small.
- Check the plan against each open lesson.

## 1. Plan

Read the issue, the acceptance, the rating, the project status (`PROJECT_STATUS.md`/`ROADMAP.md`) and the "Agent workflow" section of `AGENTS.md`, without changing files. If the project has no such section, stop and ask Filipe to define it ("Profiles" in `workflow.md`). Define scope, out of scope, approach, risks and what a person can do once it is done.

Answer, one line each in the plan, every item that applies; leave the others out without listing them:
- Delivered vs verified: what the PR delivers, and what waits on a deploy, a setting or a post-merge check, and where that check is recorded.
- Untrusted or edge inputs (parsers, guards, URL fetchers, rendered Markdown): the fixtures written first, including wrappers, odd schemes and escapes.
- Failure paths: the test asserts that the path fired (rows read, retry logged, process killed), not only that the run ended.
- Secrets: where a new secret lives and whether startup refuses without it.
- Access and exposure: who reaches the service from where, and which test hooks or debug switches must stay local-only.
- Questions for Filipe: a product trade-off or a rule he holds (what users hear or see, when something ships) is a plan question, not a note. Each question names the concrete case it decides. New art (icons, figures) is shown rendered with the plan.
- Size: count the units (screens, routes, migrations, tables, triggers) and the test fixtures each acceptance item needs, and estimate the hand-written lines from them. A Hi issue heavy on DB tests or privacy tests (a positive control per check) is rated Lg at planning. Then check `git diff --numstat` in the same command as the first full test run, and raise the rating if the change is past its size.

When the roadmap has no rating, the plan gives one, and `finish` records it with `--risk` and `--size`. A rating raised along the way also gets `--rating-note "<why>"`.

The roadmap rules depend on the project's framework, which `start` prints ("Framework" in `workflow.md`):
- **`phases`** (`claude/frameworks/phases.md`): the roadmap changes only at a phase's start and end.
  - The first issue of a phase: the plan rates every issue of the phase that has no rating, and the PR writes those expected halves into the roadmap.
  - The phase's last open issue: before the PR, record its seen rating with `change-ledger set --seen-risk <…> --seen-size <…>`, then run `change-ledger roadmap --write` and set the Status of the phase's issues; the plan says so.
  - Any other issue: the PR leaves the roadmap alone, unless Filipe changes the issue's scope in feedback; then update its row in the same commit.
  - A project whose "Agent workflow" block has `**Roadmap rows:** per issue`: every issue PR also sets its own row's Status, and nothing else in the roadmap; the phase-end PR sets Status only on rows that lack it.
- **`epics`** (`claude/frameworks/epics.md`): the same rules at milestone start and end. The scope and acceptance are in the GitHub issue body, not the roadmap. When the body's Acceptance is `To be written when the issue is planned` (`start` says so), the plan writes the acceptance; on approval, put it in the issue body with `gh issue edit <N> --body-file <file>` in the same command as the first implementation step. `start` prints `Milestone start` or `Milestone end` when this issue is one; at milestone end the plan also covers the release notes and the milestone-close checklist (`change-ledger milestone` prints both). A rating the plan raises also updates the issue's `risk:` or `size:` label.
- **`none`**: no roadmap rules; the plan and the PR state the rating.

When the plan stops in a `reviewed` project, run `po-reviewer` (mode `plan`) with the issue ID, the rating and the plan, fix what it points out and show its verdict with the plan. When the plan stops, it is what goes for approval: write the handoff file ("Compaction points" below) and end the turn here. When Filipe replies, add `- plan approved: …` or `- plan rejected: …` to the PR text. An answer in his own words is restated there as concrete behaviour (a sketch for UI) before it is mapped to an option; stop to confirm only when two readings lead to different behaviour. On a thread running Fable, ask with the plan whether to implement on Fable or switch to Opus 5.5 ("Model policy" in `workflow.md`).

## 2. Implement

Work in your own worktree ("T3 threads" in `workflow.md`). Before the first edit, and again when you resume an issue, check the checkout with `git rev-parse --path-format=absolute --git-dir --git-common-dir && git branch --show-current`:
- The two paths differ in a worktree; when they are equal, you are in the main checkout.
- The branch is not `main`, and it is not the branch of another change in the `start` brief.

In a main checkout, do not edit and do not switch its branch:
1. Still in the main checkout, fetch and keep the worktree folder out of its status, in one command: `git fetch origin && f=$(git rev-parse --git-path info/exclude) && for p in '.claude/worktrees/' 'change-ledger-*.md'; do grep -qxF "$p" "$f" || echo "$p" >> "$f"; done`. Do it before the move: inside the worktree, the session refuses git commands it cannot confirm stay there.
2. Load `EnterWorktree` with ToolSearch and call it with a short name. It creates `.claude/worktrees/<name>` from `origin/main` and moves the session there, so every later command, test and commit runs in the worktree.
3. Rename the branch it made and re-read the "Agent workflow" block of `AGENTS.md`, which may be newer than the main checkout's: `git branch -m <type>/<slug> && awk '/^## Agent workflow/{f=1;print;next} /^## /{f=0} f' AGENTS.md`. Keep git commands plain in the worktree; the session refuses ones it cannot confirm stay inside it, such as `git -C <path>` or a `$(…)` path. It also refuses edits outside the worktree, including the PR text file that `start` made at the main checkout's top. Keep the PR text in the worktree root under the name `start` gave it (`change-ledger-<N>.md`, git-ignored), not in the scratchpad under `/tmp`, which a WSL restart wipes. Copy it there in step 1 if it already has lines; `change-ledger finish` run in the worktree reads it from there.

Outside Claude Code, after step 1, run `git worktree add -b <type>/<slug> .claude/worktrees/<slug> origin/main` and give every later command that path. `change-ledger finish` still finds the change through the T3 thread; outside T3, pass `--id`.

Branch from an up-to-date `origin/main`. A thread started with `--worktree origin/main --branch …` is already on its branch; run `git fetch origin && git rebase origin/main` before the first edit, since T3 branched from whatever `origin/main` was then, and re-read the "Agent workflow" block of `AGENTS.md` in the same command. Prefer not to branch from another open PR's branch: if the issue depends on an open PR, wait for it to merge. If stacking cannot be avoided, follow "Stacked PRs" in `workflow.md`: the PR body says "stacked on #N; retarget to `main` once #N merges", never "merge #N first".

Keep calls few and their output small ("Context size" in `workflow.md`). Make the smallest change that makes the accepted behavior true. Do not add confirmations, restrictions or steps the issue did not ask for. When you copy a file in, check in the same command that it is not empty (`wc -c`, or `diff` against its source). When extracting repeated logic or choosing module boundaries, consult the `module-boundaries` skill; the project's existing architecture prevails.

A bug or issue found along the way that is not this issue's acceptance: record it as the framework says, then add its `- new issue:` line. Do not fix it in this PR unless the acceptance needs it.
- `phases`: add its row to the roadmap and create its GitHub issue in the same change: `git commit … && change-ledger issues --create <ID> --yes`.
- `epics`: create it with its epic, type, rating and body in the same command as the commit (`change-ledger issues --new "<title>" --epic <slug> --type <type> --risk <…> --size <…> --body-file <file> --yes`), and add the roadmap row it prints.
- `none`: say it in the PR text; create an issue only if Filipe asks.

## 3. Verify

- Run the project's checks and tests, each target on its own or with `make -k`, so one failure does not stop the rest. A check that was not run is not a pass; record the command and the output.
- A check command or settings step handed to Filipe (in the PR, the docs or `--owner-actions`) runs once first, or is checked through the API (that the account and plan allow it).
- Exercise each behavior of the issue the way the user would. A behavior that was not exercised is not done; say which one was left out and why.
- A green internal check is not enough if the user sees another surface. Look at that surface.
- When the issue changes something a person sees or does in a browser, follow the `browser-proof` skill and put its statement table in the PR. Its browser work runs in a subagent that returns text and file paths; do not `Read` the screenshots ("Who runs what" in `browser-proof`).

## 4. Review (profile `reviewed`)

With the branch ready and the checks run:

- `code-reviewer` on every code or config change, with the base branch and the goal of the change. A docs-only or text-only change skips this gate.
- The extra reviewers that the "Agent workflow" section lists, when their trigger matches. They live in the project's `.claude/agents/`.
- Above Sm + Lo, after `code-reviewer`, `po-reviewer` (mode `acceptance`) with the issue ID, the rating, the base branch and the checks run with their output.

After each reviewer round, add its line to the PR text: `- <reviewer>: <verdict>, <the findings that held, or none>`.

Check each finding against the code before acting on it: reproduce it, or trace the path it describes. Fix the ones that hold. Do not change code to satisfy a finding that does not hold; give the reviewer the evidence in the next round and note it in the PR.

Fix the critical findings and the NOT MET criteria, run every check again in the same command as the fix commit (not only the one that failed), and run the reviewer again. If the same finding is still open after 2 rounds, stop and report to Filipe; he decides whether to raise the effort, switch to Fable or change the plan ("Model policy" in `workflow.md`). Stop and report too when `code-reviewer` returned BLOCK in 3 rounds of one change (counted across all its rounds, consecutive or not, even when the findings differ), and ask for Fable by naming that trigger. Profile `solo`: skip this step.

## 5. Deliver

Conventional commits, push of the branch and a PR. End each commit command with `git diff --stat origin/main...HEAD`, and push only when it lists the issue's files alone. Before pushing more work to a branch that already has a PR, check in that command that `gh pr view <N> --json state` says OPEN; if it says MERGED, start a follow-up branch from `origin/main`. Write the PR text in the file `start` created, above its "Questions and decisions" section:
- `## Summary`: what was done and how it meets the acceptance. Its first paragraph becomes the ledger's summary, so make it one or two sentences on what changed and why;
- the rating (Size and Risk), expected and seen, and whether it changed along the way. `finish --seen-risk --seen-size` records the seen half; the roadmap gets it at the end of the phase (or milestone);
- checks and tests run, with the relevant output;
- each reviewer's final verdict, or which gates were skipped and why;
- what stays open or was left out;
- `Closes #<N>` for each GitHub issue the PR completes (the number `start` printed), and `Refs #<N>` for one it only advances. Filipe's merge closes them; no agent closes an issue. Without one of them, `finish` fails and records nothing; a PR that deliberately links no issue passes `--no-issue-link "<why>"` and says why in a `No issue link: <why>` line of the text (the repo's PR-text check reads it). Under `none` there is no such check.
- under `epics`, also `Part of #<epic>`, or `Closes #<epic>` when this is the epic's last open sub-issue: `start` prints the exact lines, and `finish` fails without them. In a T3 thread, link both the issue (`link_issue`) and the PR (`link_pull_request`).

Once the title and body are written, run the `plain-voice` skill (engineering register) over them.

Open the PR and finish the ledger in one command: `gh pr create --title "<title>" --body-file <PR text file> && change-ledger finish --seen-risk <Lo|Med|Hi> --seen-size <Sm|Md|Lg>`.
- Add `--risk` and `--size` when the roadmap has no rating or the plan changed it (with `--rating-note`). Add `--merge-after <repo#N>` when another PR must merge first, and `--owner-actions "<what Filipe does at merge>"` when the merge needs a step from him (run `install.sh`, a migration, a setting).
- A stacked PR: before you ask Filipe to merge it, confirm its base is `main` (`gh pr view <N> --json baseRefName`).
- Read the PR line `finish` prints, and its `not ready to merge` line when there is one. Never ask Filipe to merge while a check is red, cancelled, timed out or still running, or the PR conflicts with `main`: fix it or wait, then run `finish` again. Right after the PR opens GitHub may not list the checks yet, so run `finish` again before the handoff, which lists each check with its state.
- A check that cannot pass for a reason outside the PR: add `- blocked: <check> fails because <cause>; fixed by <ID> #<N>` under "Questions and decisions" (file that issue first when there is none) and hand back the PR as blocked, not as ready. Whether to merge anyway is Filipe's ("Merge handoff" in `workflow.md`).
- When `finish` warns about a line it cannot read, or a missing plan line, fix the PR text. Then run `gh pr edit --body-file <PR text file> && change-ledger finish` in one command.

Stop there. Do not merge, do not delete the branch (GitHub deletes it on merge), do not run CD. Fixes requested in review go in as new commits on the same branch. Run every check again, and in a `reviewed` project a `code-reviewer` round with the feedback as its goal (unless the commit is docs or text only, or the project's "Skip review" line covers it); its BLOCK counts toward the 3-round trigger in step 4. Add `- feedback: <what Filipe asked>` and the reviewer's line to the PR text, plus a lesson line when the round could have been avoided. Then check the PR is still open, push, update the PR and finish in one command: `gh pr view <N> --json state -q .state | grep -qx OPEN && git push && gh pr edit --body-file <PR text file> && change-ledger finish`.

## Compaction points

Every model call re-reads the whole conversation, so a long thread pays for its early phases on every later call. Two points hold all of an issue's state on disk; only there may the thread be compacted. The model cannot run `/compact`; Filipe types it, and only when the thread is large.

1. **When the plan stops** (step 1), before ending the turn, and **when the PR opens** (step 5), in the turn that hands the PR back, once the PR exists and its checks have a state (the same command as the final `change-ledger finish`): write `change-ledger-<N>-handoff.md` next to the PR text file (the same `<N>`; the `change-ledger-*.md` pattern keeps it out of git). It starts with "Load the `issue-cycle` skill, then continue <issue ID> (rating <Risk>/<Size>) from this file", and holds what the next phase needs and the conversation would otherwise carry:
   - at the plan stop: the plan as presented, the questions put to Filipe, the branch and checkout path, the PR text file path;
   - at the PR: the PR number and URL, the branch and checkout path, the PR text file path, each check with its state, the open review findings and what is still owed (owner actions, a `finish` re-run).
2. Run `change-ledger context` in the same command that writes the file, never in a command of its own. It prints the thread's context size and whether it is over the threshold (150k by default; `$CHANGE_LEDGER_COMPACT_AT` overrides it).
3. Only when it says `suggest /compact`, end the message with this line for Filipe to send before his reply: `/compact Keep only: <issue ID>, the path of change-ledger-<N>-handoff.md, and that the next turn loads the issue-cycle skill and reads that file first.` Otherwise say nothing about compaction.
4. A turn that starts after a compaction first loads the `issue-cycle` skill, reads the handoff file and the PR text file, then re-runs the checkout check from step 2 before any other step.

Never suggest a compaction anywhere else: not during implementation, not between review rounds.
