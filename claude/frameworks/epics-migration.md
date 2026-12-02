# Migrating a project to the epics framework

The rules of the framework are in `claude/frameworks/epics.md`. This file is the contract for moving a repo onto it: the audit, the proposal (which is also the mapping file `change-ledger migrate` applies), the judgment calls, and when the migration is done.

## Steps

1. **Audit** (one thread per repo, no writes to GitHub): read every issue (open and closed), milestone, label, `ROADMAP.md`, `PROJECT_STATUS.md` and history files. Copy the current `ROADMAP.md` to `docs/history/ROADMAP-phases.md` first: `migrate` reads old scope and acceptance from it. Write the proposal from `claude/templates/epics/migration-proposal.md` to `docs/history/epics-migration.md` in the repo's migration branch, and copy it to `~/.local/share/epics-framework/proposals/<repo>.md` so the five proposals can be read side by side.
2. **Validate:** `change-ledger migrate --plan docs/history/epics-migration.md` (a dry run). It must report no errors. Paste its summary into the proposal's section 8. `--show-body <N>` prints the body it would write for issue N; check one per body shape before applying.
3. **Filipe reviews** the proposal and answers section 7. The thread updates the rows and validates again.
4. **Prerequisite PR** (its own branch and CI, merged before applying): it adds the PR-text check (`claude/templates/pr-text.yml`, "PRs and links" in `epics.md`) and fixes the repo's scripts that read old IDs, labels, milestone names or the old roadmap.
5. **Apply:** on Filipe's yes, `change-ledger migrate --plan docs/history/epics-migration.md --yes`. Filipe's approval of the proposal covers every write it lists: labels, milestones created or renamed, epic issues, titles, bodies (Q5), parents, dependencies and comments. Then run the dry run again: it must report nothing to do. `migrate` never closes an open issue or an open milestone: it prints the `gh issue close` and milestone-close commands for the `merge` and `not-planned` rows and the milestones marked `closed`, and Filipe runs them (Q2). A past milestone that does not exist yet is created already closed: that records history and closes nothing.
6. **Docs PR:** in the migration branch, write the new `ROADMAP.md`, `PROJECT_STATUS.md` and `docs/epics/<slug>.md` from the templates, move history files to `docs/history/`, and add the block lines to `AGENTS.md`. The proposal file stays in `docs/history/`, frozen.
7. **Done** when the definition of done below holds.

## The proposal file

One Markdown file. `migrate` reads its header list and four tables (Labels, Milestones, Epics, Issues) by their headings and column names, and ignores every other section. A heading matches with or without its number (`## 3. Labels` reads as Labels). The header list is authoritative for Prefix, Hi areas, Extra labels and Report labels; section 2 of the proposal repeats them with the reasons. Column names are exact and in this order; the Issues table's last column, `Labels`, may be left out. A blank cell means "leave as is"; `-` means "none". Write `|` inside a cell as `\|`.

### Header

```markdown
- **Repo:** FilipeOliveira94/plantao
- **Prefix:** PLT
- **Hi areas:** medical-content, legal, deploy, personal-data, agent-ci
- **Extra labels:** dependencies
- **Report labels:** release
```

| Field | Required | Allowed values |
| --- | --- | --- |
| Repo | yes | `owner/name`; must equal the checkout's `origin` |
| Prefix | yes | 2–4 capital letters (ACO, PDL, ODP, PLT, HUB) |
| Hi areas | yes | comma-separated slugs, lowercase kebab case; includes `agent-ci`; the shared names where they fit ("Risk areas" in `epics.md`) |
| Extra labels | no | comma-separated label names kept outside the scheme |
| Report labels | no | comma-separated labels that automation puts on the issues it opens; kept like Extra labels, and their issues need no row |

### Labels

Scheme labels (`claude/frameworks/epics.md`, "Labels") are created when missing and their colour and description are set, without being listed. `epic:<slug>` labels come from the Epics table and `hi:<area>` labels from the header. List here every other label the repo has.

| Column | Required | Allowed values |
| --- | --- | --- |
| Action | yes | `rename` (keeps it on its issues), `delete`, `keep` (must also be in Extra labels or Report labels) |
| Label | yes | the label's current name |
| New name | with `rename` | a scheme label or an Extra label |
| Issues | no | how many issues carry it (information) |

`phase:*` labels are deleted without being listed. A `delete` deletes the label on GitHub, which removes it from every issue; it runs after the Issues rows are applied, so each issue already has its type. A `rename` onto a label that already exists (`bug` → `type:fix` when `type:fix` exists) adds the target to each issue carrying the old label, then deletes the old one.

### Milestones

| Column | Required | Allowed values |
| --- | --- | --- |
| Action | yes | `keep`, `create`, `rename` |
| Title | yes | the current title (`keep`, `rename`) or the new one (`create`) |
| New title | with `rename` | `vX.Y.Z <value delivered>` |
| State | yes | `open` or `closed` (a closed one holds past work) |
| Due | no | `YYYY-MM-DD` |
| Value delivered | yes | one sentence: what a user can do once it ships |

List every milestone the repo has. A milestone that should disappear is renamed into the one that replaces it or closed; `migrate` never deletes a milestone. Every open milestone, and every closed one that an Issues row names, ends as `vX.Y.Z <value delivered>`; a closed milestone that the move emptied keeps its old title. A closed milestone is created only for closed issues that go in it.

### Epics

| Column | Required | Allowed values |
| --- | --- | --- |
| Slug | yes | lowercase kebab case, at most 3 words, unique |
| Issue | yes | an existing `#N` that becomes the epic, or `new` |
| Title | yes | the epic's name; the issue title becomes `<ID>: <Title>` |
| Definition | yes | one sentence, copied into the epic doc |

A `new` epic is created with the labels `epic` and `epic:<slug>` and a body from `claude/templates/epics/epic-issue.md`. A re-run finds it by its `epic:<slug>` label, so it is never created twice. An epic issue does not appear in the Issues table.

An existing `#N` becomes an epic only when it already works as an umbrella or tracking issue. `migrate` then removes its `type:`, `risk:`, `size:` and `hi:` labels and its milestone, adds `epic` and `epic:<slug>`, sets the title, and puts the Definition and doc link from the epic-issue template above its old body. An issue with its own deliverable stays a work issue; the epic is `new`.

### Issues

Every issue of the repo, open or closed, has exactly one row, except epic issues, issues already closed as not planned and issues carrying a Report label.

| Column | Required | Allowed values |
| --- | --- | --- |
| Issue | yes | `#N` |
| Action | yes | `keep`, `later`, `merge`, `not-planned`, `completed`, `flag` |
| Title | no | the text after the ID; blank keeps it. Every title becomes `<Prefix>-<N>: <text>`: a legacy ID at its start (followed by a colon, or known to the old roadmap) is dropped, after a `Formerly <old ID>:` comment records it |
| Epic | yes, except `merge`, `not-planned`, `flag` | a slug from the Epics table |
| Type | as Epic | `fix`, `user-requested`, `planned`, `optimization`, `infrastructure`, `security`, `visibility`, `maintenance`, `research` |
| Risk | as Epic | `Lo`, `Med`, `Hi` (the current expected rating) |
| Size | as Epic | `Sm`, `Md`, `Lg` (the current expected rating) |
| Hi | when Risk is `Hi`, never otherwise | comma-separated areas from the header |
| Milestone | `keep` and `completed` | a milestone title from the Milestones table; `later` takes `-` |
| Blocked by | no | `#N`, comma-separated; added as GitHub dependencies |
| Commit | with `completed` | the closing commit SHA (7–40 hex) |
| Into | with `merge` | `#N` of the issue that absorbs it |
| Body | no | `roadmap` (the default for open `keep` and `later` issues whose body lacks `## Scope` or `## Acceptance`), `keep`, or `docs/history/issue-bodies/<N>.md`, a file with the new Scope and Acceptance (Q5) |
| Comment | with `merge`, `not-planned`, `flag`, when the epic changes, and when Labels adds `blocked` | posted on the issue (`flag`: the question for Filipe, not posted) |
| Labels | no (the column may be left out) | blank leaves `needs:filipe` and `blocked` as they are; `-` removes both; `needs:filipe`, `blocked` or both make them exactly that. A `flag` row keeps `needs:filipe` |

What each action does:

| Action | Use for | `migrate` does |
| --- | --- | --- |
| `keep` | an open issue scheduled in a milestone; a closed issue that has a linked PR | sets title, labels, parent epic, milestone and dependencies to the row |
| `later` | an open issue worth doing, outside the 3-milestone horizon | as `keep`, with no milestone |
| `merge` | an issue whose scope another issue covers | comments "Merged into #M: <comment>" on it and "Absorbs #N" on #M, and prints its close (not planned) for Filipe |
| `not-planned` | stale or unnecessary (see the criteria below) | comments the reason and prints its close (not planned) for Filipe |
| `completed` | closed as completed with no linked PR, closing commit found | as `keep`, plus a comment `Completed in <sha>` |
| `flag` | a call only Filipe can make (no commit found, a user request to drop, scope unclear) | adds `needs:filipe`, nothing else; lists the question |

The scheme labels on each `keep`, `later` and `completed` issue become exactly what its row says: other `risk:`, `size:`, `type:`, `epic:` and `hi:` labels are removed. `needs:filipe` and `blocked` follow the Labels cell on any row; Extra and Report labels are left alone. When Filipe answers a `flag`, its row gets its new action and Labels `-`, which clears `needs:filipe`.

**Bodies (Q5).** For an open `keep` or `later` issue, `Body: roadmap` writes `## Scope` and `## Acceptance` above the old body, which stays under `## Notes`:

- Scope: the issue's `Scope` cell in `docs/history/ROADMAP-phases.md`, or the issue's title when there is none.
- Acceptance: its `Acceptance` cell, or `To be written when the issue is planned` when there is none (warning W6; the issue's plan writes it, `issue-cycle` step 1). A `<br>` in a cell becomes a line break.
- Notes: the old body without what the framework made stale: lines that point at the roadmap as the source ("source of truth", "the roadmap wins", "Roadmap issue …", "Backlog row …"), `Depends on` lines (Blocked by replaces them), two-column tables whose every row is a roadmap attribute (Expected Risk or Size, Risk, Size, Depends on, Status, Roadmap status, Category, Phase, Milestone), and items or lines already in the new Scope and Acceptance. Headings left empty go and the rest move one level down. Code blocks are never touched; the old body stays in the issue's edit history.

Rows are matched by ID with the parser `change-ledger` uses for phase roadmaps: a table with `Expected/Seen Risk` and `Expected/Seen Size` columns whose ID column is `ID` or `Issue`; or one key/value table per issue under a heading that starts with the ID. When the old roadmap has another layout, keeps scope elsewhere (per-phase docs), or the generated body is wrong, write the body in `docs/history/issue-bodies/<N>.md` (the only place a Body file may be) or `flag` the issue. `migrate --show-body <N>` prints what it would write. Closed issues keep their bodies.

**Re-runs.** Every comment `migrate` posts ends with a hidden marker (`<!-- epics-migrate:<action> -->`); a re-run that finds the marker does not post again. That is how a second run reports nothing to do.

Example rows, one per action:

```markdown
| Issue | Action | Title | Epic | Type | Risk | Size | Hi | Milestone | Blocked by | Commit | Into | Body | Comment | Labels |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| #12 | keep | | study-flow | planned | Med | Md | | v0.2.0 Offline study | #10 | | | roadmap | | |
| #31 | keep | Dark mode toggle | study-flow | user-requested | Lo | Sm | | v0.2.0 Offline study | | | | keep | Moved from epic ui: it serves the study flow | - |
| #40 | later | | medical-content | planned | Hi | Lg | medical-content | - | | | | docs/history/issue-bodies/40.md | Waits on the physician's review contract | blocked |
| #7 | merge | | | | | | | | | | #6 | | Same acceptance as #6 | |
| #18 | not-planned | | | | | | | | | | | | Obsolete: the quiz engine it targets was replaced in #25 | |
| #3 | completed | | medical-content | fix | Hi | Sm | medical-content | v0.1.0 Playable prototype | | 1a2b3c4 | | | | |
| #9 | flag | | | | | | | | | | | | Closed as completed, no PR or commit found: keep as completed or mark not planned? | |
```

### Validation

`migrate` checks the whole file before it writes anything. Any error stops the run; warnings are printed.

| Rule | Error when |
| --- | --- |
| V1 header | Repo differs from `origin`; Prefix or Hi areas missing or malformed; Hi areas lack `agent-ci` or use a replaced name (`deploy-release` → `deploy`, "Risk areas" in `epics.md`) |
| V2 tables | a table is missing, a column is missing, renamed or out of order (Issues may end at Comment or at Labels) |
| V3 coverage | an issue of the repo (other than epics, closed-not-planned and Report-labelled issues) has no row, or has two rows; a row names an issue that does not exist |
| V4 action | an action is not one of the six; `later` on a closed issue; `completed` on an open one |
| V5 required fields | `keep`, `later` or `completed` lacks Epic, Type, Risk or Size; `keep` or `completed` lacks a Milestone; `later` has one |
| V6 values | Type, Risk or Size not in its list; Hi given without Risk `Hi`, missing with it, or naming an area not in the header; Labels other than `needs:filipe`, `blocked` or `-`, or a `flag` row whose Labels drop `needs:filipe` |
| V7 epic | Epic not in the Epics table; an issue would end with two `epic:` labels; an epic issue also has an Issues row; an epic slug or issue is listed twice |
| V8 milestone | Milestone not in the Milestones table; an open issue in a closed milestone; an open milestone, or a closed one a row names, not named `vX.Y.Z <value delivered>`; a closed milestone created that no row names |
| V9 horizon | more than 3 milestones would be open |
| V10 labels | a repo label is neither a scheme label nor listed in Labels; `keep` on a label not in Extra or Report labels; a rename target outside the scheme and Extra labels |
| V11 closed without PR | a closed-completed issue with no linked PR has action `keep` (use `completed` or `flag`) |
| V12 links | Commit is not 7–40 hex or not in the repo; Into names a row that is not `keep`, `later` or `completed`; Blocked by names a missing issue, the issue itself, or makes a cycle |
| V13 comments | `merge`, `not-planned` or `flag` without a Comment; an epic change without one; Labels adding `blocked` without one (it names the blocker) |
| V14 IDs | two issues share a legacy ID and neither is `merge` or `not-planned`: merge one into the other, mark it not-planned or `flag` it |
| V15 bodies | a Body file that is not `docs/history/issue-bodies/<N>.md` for its own row, does not exist, or lacks `## Scope` and `## Acceptance` |

| Warning | When |
| --- | --- |
| W1 | an epic has fewer than 2 issues, or more than 20 open |
| W2 | the repo's `AGENTS.md` block exists and its Prefix, Hi areas or Extra labels differ from the header |
| W3 | a milestone title starts with "Phase" or equals an epic's title |
| W4 | a title starts with a legacy-shaped ID (`Fix-12:`, `WIP-1:`) that is not in `docs/history/ROADMAP-phases.md`: `migrate` drops it like a legacy ID; if it is a word, give the issue a Title that keeps it |
| W5 | Hi area `data-exposure`: use `personal-data` when it is about personal data |
| W6 | `Body: roadmap` on an issue with no Acceptance in the old roadmap: the body gets `To be written when the issue is planned` (informational) |
| W7 | an issue's old body has a `Depends on` line that the new body drops, and its row's Blocked by is empty: put the dependency in Blocked by, or keep it in a Body file when it is not an issue |

## Judgment calls

Use the same answers in every repo.

- **Epics:** "Sizing an epic" in `epics.md`. Start from the problem's areas, not from the old phases. A phase that was one area may become one epic; a phase that mixed areas splits across epics. Two clearly distinct objectives are two epics, even when one is small.
- **Milestones:** at most 3 open, named `vX.Y.Z <value delivered>` ("Milestones and order" in `epics.md`). Put an open issue in a milestone only if it serves that milestone's value and fits the horizon; otherwise `later`.
- **Past work:** closed issues go into closed milestones named by what shipped, versioned from `v0.1.0` upward in delivery order; every closed issue gets one. A closed milestone is created only when closed issues go in it. Past work that has no GitHub issue gets none: it stays in `docs/history/ROADMAP-phases.md` and in `CHANGELOG.md` history entries.
- **Emptied milestones:** an old future milestone that the move empties is closed (Filipe runs the printed command), never deleted.
- **Type:** the first match of "Which type" in `epics.md`. Where the work came from decides between the two feature types: from using the product (Filipe's playtests or reading, friends, players) is `user-requested`; from design or planning is `planned`. A launch is `visibility`; release plumbing (CI, deploy, versioning) is `infrastructure`.
- **Hi areas:** the shared names of "Risk areas" in `epics.md` where the concern fits, `agent-ci` always, and the project's own names for the rest.
- **Ratings:** the size and risk scale in `workflow.md`; keep the roadmap's current expected rating when there is one; `risk:Hi` needs an area.
- **Stale or unnecessary** (`not-planned` or `merge`), when one of these holds and the Comment says which:
  - duplicate: another issue has the same outcome → `merge` into the one with the clearer acceptance (the older one when equal);
  - obsolete: the code, feature or vendor it targets is gone or replaced;
  - superseded: an ADR or a later decision rules it out (name it);
  - done elsewhere: its acceptance is already met by other work and a commit or PR shows it → `completed` (with the commit) when closed, `flag` when still open;
  - unclear: no acceptance, older than 90 days, nobody asked for it since → `not-planned` with "reopen with acceptance".
- **Never close by judgment alone:** anything `user-requested`, anything with `needs:filipe`, and anything touching a Hi area → `flag`.
- **Closed as completed with no PR:** find the closing commit (`git log --grep '#<N>'`, the issue's timeline, the roadmap row's status date). Found → `completed`; not found → `flag`.

## Definition of done

A repo's migration is done when all of these hold:

1. `change-ledger migrate --plan docs/history/epics-migration.md` reports nothing to do.
2. `change-ledger issues` reports zero drift (D1–D16 in `epics.md`).
3. Every `merge` and `not-planned` issue is closed as not planned, and every `flag` is answered, its row updated (Labels `-`) and applied, so no `needs:filipe` is left from the audit.
4. `ROADMAP.md`, `PROJECT_STATUS.md` and every `docs/epics/<slug>.md` follow the templates; the old roadmap is `docs/history/ROADMAP-phases.md` and the other history files are in `docs/history/`; no order list remains.
5. The `AGENTS.md` block has `Framework: epics`, `ID prefix`, `Hi areas`, and `Release notes`, `Extra labels` and `Report labels` where the project has them.
6. The PR-text check runs on the repo's PRs.
7. Filipe merged the migration PR.
