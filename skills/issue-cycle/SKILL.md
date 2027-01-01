---
name: issue-cycle
description: "Takes an issue (or phase) from plan to an open PR for Filipe to review and merge. Use when someone cites an issue, an acceptance criterion or a feature to build, or asks to plan, implement, verify or open the PR for an issue."
---

# Issue cycle

One issue or phase per thread, from plan to an open PR. The acceptance text is the definition of done: do not pull in future issues and do not change the acceptance while building. The general rules are in `~/.agents/claude/workflow.md`, cited below by section name; the repository's `AGENTS.md` prevails on anything project-specific.

**Batch mode.** When the project's "Agent workflow" block has a `Batch mode` line, read `~/.agents/claude/workflow/batch-mode.md` and the project's batch-mode file before you plan. They change who approves the plan, the review rounds and the handoff; where they and this file differ, they win. In a level 3 project, send every plan above Sm + Lo to the coordinator, end the turn and wait for its go-ahead before touching code.

## Codex sessions

When Filipe authorizes Codex work under the workflow's model policy, use the same project approval and review gates. Use Sonnet via the T3 cross-provider delegate while available. During a confirmed weekly Claude limit follow [Codex quota reviews](../../claude/workflow/threads.md#codex-quota-reviews) in both batch and non-batch mode. In standalone Codex, stop at any required review that you cannot run. Follow the non-Claude worktree instructions in step 2.

Record the provider and model at start. On a quota handoff or other authorized change of model, effort or provider, run `change-ledger model-use --provider <provider> --model <model> --effort <effort>` from the existing worktree. Keep model history in the local ledger.

## The PR text file

`change-ledger start` creates it and prints its path; `finish` reads it. Under its "Questions and decisions" heading, add one line when one of these happens, inside a tool call you are making anyway. `finish` parses the wording:

| When | Line |
| --- | --- |
| A stop for Filipe outside the plan approval | `- <reason>: <question> Answer: <the answer, and the file that should have held it>` |
| The answer to a plan | `- plan approved: <adjustments, or "as proposed">` or `- plan rejected: <why>` |
| A reviewer round | `- <reviewer>: <verdict>, <the findings that held, or none>` |
| A change Filipe asks for after the PR opened | `- feedback: <what was asked>` |
| A bug or issue found and filed | `- new issue: <ID> #<N>: <how it was found>` |
| A check that cannot pass for an outside reason | `- blocked: <check> fails because <cause>; fixed by <ID> #<N>` |
| At most one per PR, only when a review round blocked | `- lesson for <AGENTS.md, workflow.md, the issue, a test, CI>: <what would have prevented that block>` |

- Reasons: `decision` (a choice that is Filipe's and the issue did not settle), `context` (information the repo or issue should have held), `access` (a permission, credential, setting or tool the agent could not use), `correction` (Filipe corrected a result or a misunderstanding), `blocked` (an environment failure).
- Verdicts: `code-reviewer` gives PASS, BLOCK or NEEDS INPUT; `po-reviewer` gives APPROVED, CHANGES NEEDED, NEEDS FILIPE or NEEDS INPUT. Write one of these words. For a project reviewer with no verdict list, write BLOCK on a critical or high-severity finding or a failed must-check item, PASS otherwise. BLOCK and CHANGES NEEDED count as blocking.
- The section is published with the PR: never put secrets or personal data in it.

## 0. Start

With your first reads of the issue, run `change-ledger start --issue <ID> --title "<issue title>" --kind <feat|fix|docs|chore|…> --model <your model id>`, with `--risk` and `--size` when you already have a rating the roadmap lacks. It prints your effort, the framework, the GitHub issue and the brief of open PRs, work in progress and lessons. In the plan:

- Name any open PR that edits the same files, and keep your edits to those files small.
- Check the plan against each open lesson.

`start` and `finish` find the change from the git branch or the T3 thread; on `main` outside T3, pass `--id <change id>`.

## 1. Plan

Read the issue, its acceptance and rating, the project status and the "Agent workflow" block, without changing files. Define scope, out of scope, approach, risks and what a person can do once it is done. Without a rating in the roadmap, give one with a line of reasoning.

Answer, one line each, every item that applies (the acceptance may already answer it); leave the others out without listing them:

- **Delivered vs verified:** what the PR delivers, what waits on a deploy, a setting or a post-merge check, and where that check is recorded.
- **Untrusted or edge inputs** (parsers, guards, URL fetchers, rendered Markdown): the fixtures written first, including wrappers, odd schemes and escapes.
- **Failure paths:** the test asserts that the path fired (rows read, retry logged, process killed), not only that the run ended.
- **Secrets:** where a new one lives and whether startup refuses without it.
- **Access and exposure:** who reaches the service from where, and which test hooks or debug switches stay local-only.
- **Questions for Filipe:** a product trade-off or a rule Filipe holds is a plan question, not a note. Name the concrete case it decides, say first what the user would see, and give what each option gains and costs. Never ask what the issue or a decision record settles. Show new art (icons, figures) rendered with the plan.
- **Premises:** each fact the plan rests on is checked against the model, live data, the docs or a throwaway run before approval, not assumed.
- **Dependencies:** in a plan with several issues, whatever an issue's acceptance needs from another issue is produced by an earlier one; another repo's issues and milestones that the plan depends on are checked again when the plan is approved, not only when it is written.
- **Size:** count the units (screens, routes, migrations, tables, triggers) and the test fixtures each acceptance item needs, and estimate hand-written lines from them. Starting estimates, for a project with no history of its own: ~200 lines each for a form's edit, remove and drill-down flows, Hi tests at about the code's size, plus any migration SQL and live-evidence script. A project that has measured its own figures uses those (aconta: about 300 lines per screen). A Hi issue heavy on DB or privacy tests (a positive control per check) is Lg.

**Roadmap.** Follow the framework file ("Framework"): issue PRs leave roadmap rows alone, except as it says at the start and end of a phase or milestone, for a new issue, for a scope Filipe changed, and under `**Roadmap rows:** per issue`. When this issue is the first or the last open one of its phase or milestone, the plan covers that work too (`start` says so only under `epics`). Under `epics`, an acceptance that reads `To be written when the issue is planned` is written in the plan and, on approval, put in the issue body (`gh issue edit <N> --body-file <file>`, never from an empty file).

**Stop or go on**, as "What the rating decides" and the project's `Plan stops` line say. When the plan stops, present it, end the turn and wait for the approval before touching code. In a `reviewed` project, first run `po-reviewer` (mode `plan`) with the issue ID, the rating and the plan, fix what it points out and show its verdict with the plan. When Filipe replies, restate an answer in Filipe's own words in the PR text as concrete behaviour (a sketch for UI) before mapping it to an option; stop to confirm only when two readings lead to different behaviour. Apply the adjustments before implementing.

## 2. Implement

Before the first edit, and when you resume an issue, check where you are: `git rev-parse --path-format=absolute --git-dir --git-common-dir && git branch --show-current`. When the two paths are equal you are in a main checkout: do not edit or switch its branch, and follow [`worktree.md`](worktree.md). The branch must not be `main` or another change's.

- Start from an up-to-date `main`: `git fetch origin && git rebase origin/main` before the first edit, and re-read the "Agent workflow" block, which may have changed. For an issue that depends on an open PR, see "Stacked PRs".
- Make the smallest change that makes the accepted behaviour true. Do not add confirmations, restrictions or steps the issue did not ask for.
- When you copy a file in, check that it is not empty.
- When extracting repeated logic or choosing module boundaries, consult the `module-boundaries` skill; the project's architecture prevails.
- With the first full test run, check `git diff --numstat` and raise the rating if the change is past its size.
- A bug or issue outside this acceptance is recorded, not fixed here, unless the acceptance needs it. Under `phases` (`change-ledger issues --create <ID> --yes`) and `epics` (`change-ledger issues --new … --yes`), create its GitHub issue and add its roadmap row as the framework file says. Under `none`, say it in the PR text and create an issue only if Filipe asks.

## 3. Verify

- Run the project's checks and tests so that one failure does not stop the rest (`make -k`, or one target at a time). Record each command and its output. A check that was not run is not a pass.
- When the repo has a `verify` skill (`.claude/skills/verify/`), run it before the review gates and put its result in the PR. `browser-proof` stays the method for the browser part.
- Exercise each behaviour of the issue the way the user would, on the surface the user sees; a green internal check is not enough. A behaviour that was not exercised is not done: say which one and why.
- When the issue changes something a person sees or does in a browser, follow the `browser-proof` skill and put its statement table in the PR. Its subagent looks at the screenshots; you do not `Read` them.
- A check command or settings step handed to Filipe (in the PR, the docs or `--owner-actions`) runs once first, or is checked through the API (that the account and plan allow it).
- When Filipe does a step by hand, ask in the same message for every fact the acceptance needs from it.

## 4. Review (profile `reviewed`)

Merge `origin/main`, then run lint and the full local CI, not only the touched suites, and read the exit status, not a grep of the output. Start the reviewers only after that run ends.

1. `code-reviewer`, with the base branch and the goal of the change, unless the change is docs-only or text-only.
2. Each of the project's extra reviewers whose trigger matches, at any rating and on a docs-only or text-only change too.
3. Above Sm + Lo, `po-reviewer` (mode `acceptance`), with the issue ID, the rating, the base branch and the checks run with their output.

When Codex wrote part of the change or gave a required review, the "Claude recheck" in "Reviewers" comes before the merge; for advice on a Hi branch or when stuck, see [Extra Codex review](../../claude/workflow/threads.md#extra-codex-review).

Check each finding against the code. Fix the ones that hold. For one that does not, change no code: give the reviewer the evidence in the next round and note it in the PR. After a fix, run every check again, not only the one that failed, then run that reviewer again. "Reviewers" says what must be fixed and when to stop and report to Filipe; name the trigger when you stop.

## 5. Deliver

**PR text.** Write it in the file `start` created. The issue links come first, then a short part for Filipe in this order, leaving out any section with nothing to say:

- `## What changed`: one or two sentences on what and why (the first paragraph becomes the ledger's summary), then at most five bullets.
- `## Look at`: the core files to review, each with a few words on why.
- `## Risks and limits accepted`: risks, limitations and what was not verified, each with its reason.
- `## Owner actions`: what Filipe runs or sets before or after the merge.
- `## Decisions for later`: decisions that bind future work (a schema, a contract, an ADR, a convention).
- `## New issues`: each issue filed during the work, and why.
- `## Hi evidence`: only on a Hi PR in a level 3 project (`batch-mode.md`).
- `## Tests`: one or two rows, `| Test | Asserts |`, on what the key tests prove.

Then the folded record: `<details><summary>Ledger record: rating, checks, reviews, questions</summary>`, a blank line, and

- `## Rating`: Size and Risk, expected and seen, and any change along the way;
- `## Checks`: the checks and tests run with the relevant output, and the `browser-proof` table;
- the "Questions and decisions" section, with each reviewer's final verdict as its last reviewer line, or which gates were skipped and why;
- `</details>` as the last line of the file.

**Issue links.** `Closes #<N>` for each GitHub issue the PR completes, `Refs #<N>` for one it only advances; under `epics` also the `Part of #<epic>` or `Closes #<epic>` line that `start` prints, and in a T3 thread link both the issue and the PR (`link_issue`, `link_pull_request`). Without its `Closes` or `Refs` line, and under `epics` the epic's, `finish` fails and records nothing. A PR that deliberately links no issue passes `--no-issue-link "<why>"` and has a `No issue link: <why>` line. Under `none` there is no such check.

**Every push.** Use conventional commits. Push the branch only when `git diff --stat origin/main...HEAD` lists the issue's files alone. Once the PR exists, check first that it is still open (`gh pr view <N> --json state -q .state | grep -qx OPEN && git push`); if it has merged, start a follow-up branch from `origin/main`.

**Open it.** Run the `plain-voice` skill (engineering register) over the title and body. Run `git fetch origin`; if `origin/main` moved, merge it and run the checks again. Push the branch, then, in one command: `gh pr create --title "<title>" --body-file <PR text file> && change-ledger finish --seen-risk <Lo|Med|Hi> --seen-size <Sm|Md|Lg>`. Add:

- `--risk` and `--size` when the roadmap has no rating or the plan or the work changed it, with `--rating-note "<why>"` for a raised one;
- `--merge-after <repo#N>` when another PR must merge first;
- `--owner-actions "<what Filipe does at merge>"` when the merge needs a step from Filipe.

**Hand off.** Run `finish` again once GitHub lists the checks, and fix or wait while it prints `not ready to merge`. "Merge handoff" and "Stacked PRs" say when the PR is ready and what to do with a check that cannot pass. When `finish` warns about a line, fix the PR text and run `gh pr edit --body-file <PR text file> && change-ledger finish`. Then stop: do not merge, delete the branch or run CD.

**Feedback.** Fixes go in as new commits on the same branch. Run every check again. In a `reviewed` project, unless "Skip review" covers the commit, also run, with the feedback as the goal: one `code-reviewer` round, unless the commit is docs-only or text-only (its BLOCK counts toward the 3-round stop); and one round of each extra reviewer whose trigger the new commit itself matches, on a docs-only or text-only commit too. Add the `- feedback:` and reviewer lines above the closing `</details>`. Then push as above and, in the same command, `gh pr edit --body-file <PR text file> && change-ledger finish`.
