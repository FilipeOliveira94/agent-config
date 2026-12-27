# CI workflows and runners

Read this before changing a project's CI workflow, its triggers or its required checks, or setting up or changing a runner. Push habits for private repos are in "Minute budget" in `~/.agents/claude/workflow.md`. The template is `~/.agents/claude/templates/ci-docs-skip.yml`.

## Docs-only skip

- The PR workflow starts with a `changes` job that lists the PR's files against its base. The other jobs have `needs: changes` and run only when a file outside the docs list changed.
- The docs list: `**/*.md`, `docs/**`, `.claude/**`, `AGENTS.md`, `CLAUDE.md`, `LICENSE`. Everything else runs the full CI on a PR, including workflow files, lockfiles and config.
- A project's `CI docs list:` line may narrow, extend or opt out of the list, for example when its `.md` files are built site content, prompts or test fixtures.
- Skip required checks at job level, never with a workflow `paths` or `paths-ignore`: a skipped job still reports a check, while a filtered workflow reports none and leaves a required check pending. A workflow that is not a required check may filter by path.
- The required check is an aggregate job (`ci` in the template) that needs `changes` and every heavy job, runs with `if: always()`, and fails when any of them failed or was cancelled. It also covers matrix jobs, whose skipped legs report one check without the matrix suffix.

## Job shape

GitHub bills each job rounded up to a whole minute. Private repos spend the account's included minutes (GitHub Pro: 3,000 Linux minutes a month); public repos run free. The job shape is the same in both.

- Short checks (lint, format, secret scan, rule checks) are steps of one job, each with its own step name and failure message.
- A separate job is for heavy work that runs in parallel, a different runner or permissions, or a check that must report on its own.

## Pushes to `main`

- Public repos, and private repos without "require branches to be up to date", run everything on `main`: nothing guarantees the PR tested the merged tree.
- A private repo whose branch protection requires up-to-date branches, with the aggregate `ci` as a required check, runs on `main` only what a merge can change by itself, such as release, image and deploy jobs. It does not re-run the tests the PR passed.
- `schedule` and `workflow_dispatch` still run everything.
- For a private repo, the block's `Actions minutes:` line says whether up-to-date branches are required.

Take job timings (for a `timeout-minutes`, say) from the run history (`gh run list`, `gh run view <id> --json jobs`) before making new runs to measure.

## Dependency audits

They run when a lockfile or dependency manifest changes, plus a weekly `schedule` and `workflow_dispatch`, not on every PR and push. They are not a required check, so their workflow may use `paths:`.

## Self-hosted runners

For private repos only. Each runner is ephemeral (one job, then gone), never runs fork PRs, and is isolated from production: no production network, hosts or credentials. aconta's ACO-257 is the reference setup.
