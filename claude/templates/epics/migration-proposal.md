# Epics migration: <owner/repo>

<!-- The audit thread's proposal and, once Filipe approves it, the mapping file that `change-ledger migrate --plan` applies.
     Keep every section, in this order, with these headings and columns, so the five proposals read side by side.
     Rules: ~/.agents/claude/frameworks/epics-migration.md. migrate reads only the header list and the tables of sections 3–6. -->

- **Repo:** <owner/repo>
- **Prefix:** <ACO|PDL|ODP|PLT|HUB>
- **Hi areas:** <area-slug>, <area-slug>
- **Extra labels:** <label>, … (or leave the line out)

## 1. Summary

| Measure | Count |
| --- | --- |
| Issues, open | |
| Issues, closed | |
| Epics proposed (new / from existing issues) | |
| Milestones open / closed | |
| keep | |
| later | |
| merge | |
| not-planned | |
| completed (commit found) | |
| flag | |
| Labels renamed / deleted / kept | |

Two or three sentences: the shape of the project and the main calls this proposal makes.

## 2. Project block

The lines this migration adds to the `AGENTS.md` "Agent workflow" block. The header list above is authoritative; this table repeats it with the reasons.

| Line | Value | Why |
| --- | --- | --- |
| Framework | epics | |
| ID prefix | | |
| Hi areas | | one area per Hi-risk concern, with what each covers |
| Release notes | CHANGELOG.md, English | |
| Extra labels | | |

## 3. Labels

| Action | Label | New name | Issues |
| --- | --- | --- | --- |

## 4. Milestones

| Action | Title | New title | State | Due | Value delivered |
| --- | --- | --- | --- | --- | --- |

## 5. Epics

| Slug | Issue | Title | Definition |
| --- | --- | --- | --- |

## 6. Issues

Sorted by Action (keep, later, merge, not-planned, completed, flag), then Epic, then issue number.

| Issue | Action | Title | Epic | Type | Risk | Size | Hi | Milestone | Blocked by | Commit | Into | Body | Comment |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |

## 7. Questions for Filipe

Numbered. Each names the issues it covers (every `flag` row appears in one), the options and a recommendation.

1. <question> (#9, #14). Options: … Recommended: …

## 8. Validation

The summary that `change-ledger migrate --plan docs/history/epics-migration.md` printed (errors must be zero; list each warning with the reason it stays). Before `migrate` exists: "checked by hand against V1–V15", and the dry run is pasted before applying.

## 9. Docs

| File | Action | Target |
| --- | --- | --- |
| ROADMAP.md | copy, frozen (before the rewrite) | docs/history/ROADMAP-phases.md |
| ROADMAP.md | rewrite from template | ROADMAP.md |
| PROJECT_STATUS.md | rewrite from template | PROJECT_STATUS.md |
| status-log.md | move, frozen | docs/history/status-log.md |
| — | new, from template | docs/epics/<slug>.md (one per epic) |

## 10. Risks and notes

What could go wrong in applying this, and anything a reviewer of the other four proposals should compare.
