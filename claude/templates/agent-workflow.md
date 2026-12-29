## Agent workflow

Language, size and risk, review gates and model policy: `~/.agents/claude/workflow.md` (repo `FilipeOliveira94/agent-config`).

- **Profile:** reviewed | solo
- **Language:** English for everything (default); name any scope that uses another language, for example "site content: pt-BR"
- **Hi risk here:** what makes an issue Hi in this project, beyond the general list
- **Extra reviewers:** (reviewed only) `<agent>` from `.claude/agents/`, when `<paths or topics>`; or "none". The rating does not matter, only the trigger
- **Skip review:** `<kinds of PR that skip all gates>`, or "none" (docs-only changes always skip `code-reviewer`)
- **Plan stops:** above Sm + Lo (the default), or the ratings whose plan stops for approval, each named with its axis, for example "Hi risk or Lg size"; keep it on one line, and put exceptions after a ";" (the parser stops at "not", "except" and "unless"). `none` only in a level 3 project ("Level 3" in `workflow.md`)
- **Model exceptions:** for example "in batch mode, Med work runs on Opus medium", or "none"; never a version number ("Model policy" in `workflow.md`)
- **Framework:** `epics`, `phases` or `none` (no roadmap or GitHub-issue rules; the default when the line is missing); the rules are in `~/.agents/claude/frameworks/<name>.md`
- **ID prefix:** (epics) 2–4 capital letters; new IDs are `<prefix>-<issue number>`, for example `PLT-57`
- **Hi areas:** (epics) the `hi:<area>` slugs: the shared names `deploy`, `personal-data`, `legal`, `secrets` where they fit, always `agent-ci`, and the project's own, for example `medical-content, deploy, agent-ci`; "Hi risk here" describes each
- **Release notes:** (epics, optional, front-end-facing projects) `<path>, <language>`: the notes users see, in their language; `CHANGELOG.md` in English is written either way
- **Extra labels:** (epics, optional) labels kept outside the scheme, for example `dependencies`
- **Report labels:** (epics, optional) labels that automation puts on the issues it opens, for example `gate-drop`; those issues skip the per-issue drift checks
- **Roadmap rows:** (optional) `phase` (the default: issue PRs leave roadmap rows alone; the phase-end PR, or the milestone-end PR under `epics`, sets Status) or `per issue` (each issue PR sets its own row's Status)
- **Actions minutes:** `public (free)` or `private (quota)`; for a private repo, add whether branch protection requires branches to be up to date, for example `private (quota), up to date required` (the rules are "Minute budget" in `workflow.md` and `~/.agents/claude/workflow/ci.md`)
- **CI docs list:** (optional) the default from `~/.agents/claude/workflow/ci.md`, the paths added or removed, or "none" (heavy jobs run on every PR)
- **Shared resources:** (optional) what parallel worktrees must not share, such as a dev database, a fixed port or a cache folder, and how each one gets its own; or "none"

<!-- Examples

any project with a dev database and E2E tests:
- Shared resources: the dev database (tests run against `<db>_test_<worktree>`, never the shared one); the E2E server (`E2E_PORT`, or a free port picked at start)

aconta:
- Profile: reviewed
- Language: English for everything; the UI is bilingual (en + pt-BR) through i18n keys
- Hi risk here: any hard rule in §5
- Extra reviewers: `migration-reviewer` for migrations or any new table, column or index; `privacy-auditor` for imports, llm_gateway, logging, identity, audit or admin. The global `code-reviewer` also reports on the hard-rule checklist in .claude/review-checklist.md.
- Skip review: none
- Model exceptions: none
- Roadmap rows: per issue
- Actions minutes: private (quota), up to date required

pedsletter:
- Profile: reviewed
- Language: English for everything; site content (posts, pages, UI) in pt-BR
- Hi risk here: the §4 content rules, the auto-merge workflow and its token, calculator math
- Extra reviewers: none
- Skip review: content PRs in src/content/posts/ published by the auto-merge workflow (ADR-003)
- Model exceptions: none

plantao (epics):
- Profile: reviewed
- Framework: epics
- ID prefix: PLT
- Hi risk here: medical content (physician review is the v1.0 gate); legal and compliance text (disclaimer, age rating); deploy and release; player data and privacy (once a backend exists); agent and CI rules
- Hi areas: medical-content, legal, deploy, personal-data, agent-ci
- Release notes: src/data/changelog.js, pt-BR
- Report labels: release

dra-victoria-laufer:
- Profile: solo
- Language: English for everything; site content in pt-BR
- Hi risk here: any published word (CFM checklist), deploy, private assets
- Model exceptions: none
-->
