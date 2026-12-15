# Epics framework

A project follows this framework when its "Agent workflow" block in `AGENTS.md` has `**Framework:** epics`. The general rules (roles, size and risk scale, review gates, ledger, model policy, threads, merge handoff, CI) stay in `~/.agents/claude/workflow.md`. This file replaces the roadmap and GitHub-issue rules of the `phases` framework (`claude/frameworks/phases.md`). A project moves to it with a migration (`claude/frameworks/epics-migration.md`).

GitHub holds the work: issues (scope and acceptance), epics (sub-issues), milestones (what ships next) and dependencies (order). `ROADMAP.md` is a compact view of their attributes. The ledger holds metrics only.

## Block lines

| Line | Required | Meaning |
| --- | --- | --- |
| `**Framework:** epics` | yes | turns this file on |
| `**ID prefix:** ACO` | yes | 2–4 capital letters, not a word `change-ledger` ignores as an ID (`WEB`, `HTTP`, `ISO`…); new IDs are `<prefix>-<issue number>` |
| `**Hi areas:** medical-content, deploy, agent-ci` | yes | the project's Hi-risk areas, as `hi:` label slugs: the shared names where they fit, always `agent-ci` ("Risk areas"); the "Hi risk here" line describes each |
| `**Release notes:** src/data/changelog.js, pt-BR` | no | a front-end-facing project's notes for its users, in their language, where they see them; `CHANGELOG.md` in English is written either way ("Roadmap and ratings") |
| `**Extra labels:** dependencies` | no | labels outside the scheme that the project keeps (for example Dependabot's); any other label is drift |
| `**Report labels:** gate-drop` | no | labels that automation puts on the issues it opens (run reports, release issues); the label is kept, and an issue carrying one is exempt from the per-issue drift checks |

Prefixes: aconta `ACO`, pedsletter `PDL`, open-data-platform `ODP`, plantao `PLT`, filipeoliveira-hub `HUB`.

## Epics

- An epic is a key area of the problem: a GitHub issue whose GitHub sub-issues are its work, with the labels `epic` and `epic:<slug>` (Q1). Its title is `<ID>: <Title>`.
- Every other issue belongs to exactly one epic: it is a sub-issue of that epic and carries that epic's `epic:<slug>` label. Nothing else is read for membership; the ID never says the epic.
- An epic never mixes two clearly distinct objectives: two such objectives are two epics, even when one of them is small; do not fold it into a neighbour. Prefer several small epics in one milestone over one large epic. An epic holds any type of issue that serves its definition.
- Each epic has a doc, `docs/epics/<slug>.md`, linked from the epic issue: definition, decisions, reports, user feedback, contributing factors, limitations, risks. The doc does not list issues; the sub-issue list on GitHub does.
- An epic has no type, risk, size or milestone of its own (Q1). It spans milestones.
- Moving an issue to another epic: change its `epic:` label, re-parent the sub-issue (`replace_parent`), and comment on the issue why. The ID does not change.
- The epic issue closes with the PR that closes its last open sub-issue: that PR says `Closes #<epic>` as well. This is the one issue that has no PR of its own.
- A new epic is created only on Filipe's request, with its doc in the same PR.
- New work in the area of a closed epic: the agent that adds the sub-issue reopens the epic issue (reopening is allowed; closing is not).

### Sizing an epic

- The definition is one sentence without "and" joining two clearly distinct outcomes. If it needs that "and", it is two epics.
- A project has about 4–10 epics while it is being built; in maintenance it may have more, since maintenance areas can be their own epics. An epic usually has 3–15 open issues; past about 20 open, look for the split its doc already shows (two audiences, two kinds of decision).
- Merge an epic into another when it has had fewer than 2 issues and its definition fits inside the other's: the same objective, not a neighbouring one. An epic with one issue is fine when its objective is its own.
- Name epics by area, never by version, phase or milestone: `medical-content`, `billing`, `ingestion`, not `v1`, `phase-2`, `misc`. The slug is lowercase kebab case, at most 3 words, and never changes.

## IDs and titles

- Every issue's ID is `<prefix>-<GitHub issue number>`, so issue #57 in plantao is `PLT-57`. The title is `<ID>: <title>`. After the migration an ID never changes.
- Legacy IDs (`P1-03`, `P3-21`, `7.2`) are replaced at the migration: `P1-03: Account signup` on issue #12 becomes `PLT-12: Account signup`. Before the retitle, `migrate` comments `Formerly P1-03: …` on the issue, so a search for the old ID still finds it, and `change-ledger start` still finds the issue of a change begun under the old ID. `docs/history/ROADMAP-phases.md` keeps the old IDs.
- An ID is read from the start of a title, before the first colon: `^([A-Z]{2,4}-\d+)\s*:`, and its number is the issue's own.
- An issue is created first and retitled with its number right after (`change-ledger issues --new` does both). Every new issue goes through it, including one filed outside an issue thread, so it gets its parent epic and roadmap row.

## Issues

- Scope and acceptance live in the issue body (`claude/templates/epics/issue.md`): every open issue has `## Scope` and `## Acceptance` headings. The roadmap row holds attributes only.
- Every issue has a milestone, except unscheduled later work (no milestone; it sits in a roadmap section by type).
- An issue body's Acceptance may read `To be written when the issue is planned` (the migration writes it where the old roadmap had none). The issue's plan writes the acceptance, and on approval it goes into the issue body (`issue-cycle` step 1).
- Every issue is opened and closed through the workflow and has at least one linked PR: the PR says `Closes #<issue>`. An issue closed as not planned needs no PR. An issue closed before the migration with no PR links its closing commit (a comment `Completed in <sha>`).
- Duplicates and won't-fix close as "not planned" with a comment saying why (a duplicate names the issue it duplicates). Filipe closes them; agents never close an issue.
- A bug or issue found during the work: create it with `change-ledger issues --new … --yes` in the same command as the commit, add its roadmap row in the same PR, and add `- new issue: <ID> #<N>: <how it was found>` under "Questions and decisions". It is not this PR's scope unless the acceptance needs it.

## Labels

The same scheme in every repo. `change-ledger` creates missing ones with these colours and descriptions.

| Label | Colour | Description | Rule |
| --- | --- | --- | --- |
| `risk:Lo` | `c2e0c6` | Risk Lo: a mistake is visible and cheap | exactly one per issue (not epics) |
| `risk:Med` | `fbca04` | Risk Med: caught by the standard tests | |
| `risk:Hi` | `d93f0b` | Risk Hi: a mistake is silent or costly | |
| `size:Sm` | `c5def5` | Size Sm: about one session | exactly one per issue (not epics) |
| `size:Md` | `77b5f0` | Size Md: one to two sessions | |
| `size:Lg` | `1d76db` | Size Lg: more than two sessions | |
| `type:fix` | `d73a4a` | Something does not work as intended | exactly one `type:` per issue (not epics) |
| `type:user-requested` | `a2eeef` | Came from using the product: playtests, readers, players, users | |
| `type:planned` | `0052cc` | Came from design or planning | |
| `type:optimization` | `0e8a16` | Same behaviour, faster, cheaper or smaller | |
| `type:infrastructure` | `5319e7` | CI, deploy, hosting, data stores, agent and dev tooling | |
| `type:security` | `b60205` | Vulnerability, secrets, auth or privacy hardening | |
| `type:visibility` | `f9d0c4` | Marketing, SEO, public presence | |
| `type:maintenance` | `cfd3d7` | Docs, chores, dependency bumps, refactors | |
| `type:research` | `d4c5f9` | Spike or research; the outcome is a decision or report | |
| `epic` | `3e4b9e` | This issue is an epic (Q1) | epic issues only |
| `epic:<slug>` | `c5b4e3` | Belongs to the `<slug>` epic | exactly one per issue, and on its epic |
| `hi:<area>` | `9e1c23` | Hi-risk area: `<area>` | one or more on every `risk:Hi` issue; areas from the block |
| `needs:filipe` | `fef2c0` | Waiting on Filipe's decision | while the decision is open |
| `blocked` | `000000` | Blocked by something outside the project | external blockers only: legal, outage, vendor; a comment names it |

- Ratings on labels are the current expected ones. The seen ratings and their history are in the PR text and the ledger.
- GitHub's defaults `duplicate`, `invalid`, `question`, `wontfix`, `help wanted`, `good first issue` are deleted; `bug` becomes `type:fix`; `enhancement` and `documentation` are deleted once each issue has its type from the rules below. `phase:*` labels are deleted. Deleting a label on GitHub removes it from every issue.
- `needs:filipe` is for issues waiting outside a running thread (an audit flag, a decision before work can start). A thread's own questions stay in the thread and the PR text.

### Which type

Take the first that fits:

1. `security`: the main point is a vulnerability, a secret, authorization or privacy hardening.
2. `fix`: something does not behave as intended or as its acceptance said, including bugs and regressions.
3. `user-requested`: it came from using the product: Filipe's own playtests or reading, friends, players, readers or other users (a feature or a change), and it is not a fix.
4. `research`: the outcome is a decision, a report or a prototype to throw away, not shipped behaviour.
5. `visibility`: making something public (a launch), marketing, SEO, social or public presence, outreach, site copy written for reach.
6. `infrastructure`: CI, deploy, hosting, databases and pipelines the product runs on, release plumbing (CI, deploy, versioning), agent and dev tooling, observability.
7. `optimization`: the same behaviour made faster, cheaper or smaller.
8. `maintenance`: docs, chores, dependency bumps, refactors with no change in behaviour, cleanup.
9. `planned`: new product capability that came from design or planning.

## Milestones and order

- A milestone is named `vX.Y.Z <value delivered>` in every repo: its version, then the value it delivers to a user, not an epic or a phase: "v0.2.0 Offline study", "v0.3.0 Bank import for Itaú". Never "Phase 2", "Misc", "Backlog" or an epic's name alone. `change-ledger` checks the form (D16; `migrate` V8).
- Versions go up in delivery order. Closed milestones of past work are versioned too, from `v0.1.0` upward; a repo with no releases yet continues at the next free version after them.
- At most 3 milestones are open: the current one and the next two. Filipe opens and closes milestones; an agent creates one only when he asks.
- Later work has no milestone. In `ROADMAP.md` it sits in sections by type: Fixes, User Requested Features, Planned Features, Optimizations, Infrastructure, Security, Visibility, Maintenance, Research.
- Order lives only in milestones and issue dependencies. Within a milestone: dependencies first, then issue number. No roadmap has an order list ("Suggested order" sections are removed).
- Dependencies are GitHub issue dependencies ("blocked by"). The REST endpoints `issues/{n}/sub_issues` and `issues/{n}/dependencies/blocked_by` answered on public and private repos of this account (checked 2026-12-01). If the dependency endpoint ever fails, `change-ledger` writes a `Depends on: #N` line in the issue body instead and says so.

## Roadmap and ratings

- `ROADMAP.md` (`claude/templates/epics/ROADMAP.md`): an Epics table, then one table per open milestone, then the later-work sections, then delivered milestones (Q4). Columns: ID, Title, Epic, Type, Milestone, Expected/Seen Risk, Expected/Seen Size, Status. Each rating cell is `expected/seen` (`Med/-`, then `Med/Hi`).
- Status is `Planned`, `In progress`, `Delivered`, `Verified` or `Withdrawn`.
- The roadmap changes at milestone start and end, not in every issue PR (neighbouring rows conflict):
  - **Milestone start:** the first issue PR of a milestone checks its issues: each has a current rating on its labels and the expected halves in its row, and its dependencies are set. The PR fixes the rows that lack them, in its first commit.
  - **During the milestone:** issue PRs leave roadmap rows alone, except a new issue's row (added in the PR that found it) and a row whose scope Filipe changed in feedback. Ratings given in a plan, raised ratings and seen ratings go to the ledger (`change-ledger finish --risk --size --seen-risk --seen-size`). A raised expected rating also updates the issue's labels.
  - **Milestone end:** the PR of the milestone's last open issue records its own seen rating (`change-ledger set --seen-risk … --seen-size …`), runs `change-ledger roadmap --write`, sets the Status of the milestone's rows, writes the release notes and walks the milestone-close checklist (`claude/templates/epics/milestone-close.md`). `change-ledger milestone` prints the checklist and a draft of the notes. The PR passes `--owner-actions "close milestone <title>"`.
  - **Per-issue rows:** with `**Roadmap rows:** per issue`, each issue PR also sets its own row's Status.
- `PROJECT_STATUS.md` holds the current state only, no history.
- Release notes are written when a milestone closes, from its closed issues, grouped by value. `CHANGELOG.md` is always written, in English. A front-end-facing project also writes notes for its users, in their language, where they see them: the file and language of its `Release notes` line (plantao: `src/data/changelog.js`, pt-BR, the "Novidades" screen). The two are written separately; `CHANGELOG.md` is not generated from the users' notes.
- Old history files (`status-log.md` and kin) move unchanged to `docs/history/` and are no longer maintained. Nothing is deleted.
- Implementation detail lives in PR descriptions (questions, decisions, review verdicts), epic docs (decisions and limitations beyond one PR) and ADRs in `docs/decisions/`. The ledger holds metrics only.

## Risk areas

- Each project splits its Hi risk into areas (the `Hi areas` line, described in "Hi risk here"). Every `risk:Hi` issue carries at least one `hi:<area>`.
- A concern that several projects share has one name everywhere. Every project has `agent-ci`; the others are listed when the project has the concern. Project-specific areas keep their own names (`medical-content`, `money-math`, `cdc-semantics`).

| Shared area | Covers | Replaces |
| --- | --- | --- |
| `deploy` | deploy, release, publishing, production | `deploy-release`, `publishing`, `production` |
| `personal-data` | personal data of users, players or clients, and its exposure | `player-data`; `data-exposure` when it is about personal data |
| `legal` | legal, compliance and disclaimer text | `legal-compliance`, `legal-text` |
| `secrets` | keys, tokens and credentials | `keys-and-spend` (spend may stay a project area when it is distinct) |
| `agent-ci` | agent rules, review gates, CI workflows and their tokens | |
- The PR that closes a milestone reviews the risk areas and the hard rules against what the milestone changed (the checklist), and updates `Hi areas` when an area appeared or went away.

## PRs and links

- The PR body has `Closes #<issue>` and `Part of #<epic>` (`claude/templates/epics/pr-body.md`). On the epic's last open sub-issue it has `Closes #<epic>` instead of `Part of`. `change-ledger finish` fails without them.
- A PR with no issue (docs, planning, the migration itself) says why in a line `No issue link: <why>`, the PR-text form of `finish --no-issue-link "<why>"`.
- Every repo runs the PR-text check, `claude/templates/pr-text.yml`, copied unchanged to `.github/workflows/pr-text.yml`. It reads `Framework` and `ID prefix` from `AGENTS.md` and fails a PR whose title has `<PREFIX>-N` without `Closes #N` or `Refs #N` in the body, a PR that names no issue at all, or one without `Part of #<epic>` (or the epic's `Closes`). A bot's PR and a `No issue link:` line pass. Before the block says `epics`, it checks only that a legacy roadmap ID in the title has a `Closes` or `Refs` line, so a repo adopts it in a prerequisite PR before its migration.
- A T3 thread links both the issue and the PR (`link_issue`, `link_pull_request`).

## Issue states

| State | Needs |
| --- | --- |
| open, scheduled | milestone, epic (parent and label), one type, risk, size, `hi:` when Hi, roadmap row |
| open, later | as above, no milestone; row in a later-work section |
| closed, completed | as scheduled, plus a linked PR or a `Completed in <sha>` comment |
| closed, not planned | a comment saying why; nothing else is checked |
| epic | `epic` and `epic:<slug>` labels, a doc at `docs/epics/<slug>.md`, a row in the roadmap's Epics table |

## Drift

`change-ledger issues` reports drift; a project on this framework keeps it at zero. D2–D7 and D10 check work issues: epic issues are exempt from them (Q1) and checked by D12. An issue closed as not planned or as a duplicate, or carrying a `Report labels` label, is exempt from every per-issue check. The checks:

| Check | Drift when |
| --- | --- |
| D1 horizon | more than 3 open milestones |
| D2 milestone | an issue (not an epic, not closed as not planned) has no milestone and is not a later-work row; or an open issue is in a closed milestone |
| D3 epic label | an issue has no `epic:` label or more than one |
| D4 epic parent | an issue has no parent epic, or its parent is not the epic its label names |
| D5 type | not exactly one `type:` label |
| D6 rating | not exactly one `risk:` and one `size:` label |
| D7 Hi area | a `risk:Hi` issue has no `hi:` label, or a `hi:` label names an area not in the block; the block's Hi areas lack `agent-ci` or use a replaced name ("Risk areas") |
| D8 closed without PR | closed as completed with no linked PR, no closing commit and no `Completed in <sha>` comment |
| D9 roadmap row | a roadmap row has no GitHub issue, or the issue's title does not start with the row's ID; a title starts with an ID other than `<prefix>-<its number>` (a legacy ID left behind) |
| D10 missing row | an issue (not closed as not planned) has no roadmap row; an epic is missing from the Epics table |
| D11 labels | a label outside the scheme and the `Extra labels` and `Report labels` lines exists in the repo or on an issue |
| D12 epic | an epic issue lacks the `epic` label, its doc file, or the doc link in its body |
| D13 order list | `ROADMAP.md` has a "Suggested order" (or other order list) section |
| D14 duplicate ID | two GitHub issues carry the same ID |
| D15 body | an open work issue's body lacks `## Scope` or `## Acceptance` |
| D16 milestone name | an open milestone, or one holding a work issue, is not named `vX.Y.Z <value delivered>` |
