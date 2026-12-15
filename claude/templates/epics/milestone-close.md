## Milestone close: <milestone title>

In the PR of the milestone's last open issue. `change-ledger milestone` prints this list with the milestone's issues and a draft of the notes.

- [ ] Own seen rating recorded: `change-ledger set --seen-risk <…> --seen-size <…>`
- [ ] `change-ledger roadmap --write` run; cells where the roadmap and the ledger differ checked by hand
- [ ] Status set on the milestone's roadmap rows, each edited by its row ID; the milestone's table moved under "Delivered"
- [ ] Release notes written in CHANGELOG.md (English)<user notes>, from the milestone's closed issues, grouped by value delivered, not by issue; after merging `main`, bullets that merge added go back to the unreleased section
- [ ] Risk areas reviewed: each `hi:` area the milestone touched still describes the risk; `Hi areas` updated if an area appeared or went away
- [ ] Hard rules reviewed against what the milestone changed; anything that drifted is an issue
- [ ] `PROJECT_STATUS.md` matches the new state
- [ ] `change-ledger issues` reports zero drift
- [ ] `--owner-actions "close milestone <title>"` passed to `change-ledger finish`; open the next one if Filipe asked
