---
name: browser-proof
description: "Proves a change that a person sees or does in a browser: turns the acceptance into statements, drives the running app, and records passed, failed or untested for each one, with screenshots and the exact commit. Use in issue-cycle's verify step when an issue changes a page, a screen, a form, navigation or layout (aconta web, pedsletter, the open-data-platform site, dra-victoria-laufer, filipeoliveira-hub). Not for docs-only, API-only or pipeline-only changes; those record the command and its output."
---

# Browser proof

A green test suite says the code does what the tests ask. It does not say the page works for the person who opens it. This skill is issue-cycle's "look at that surface" for web work. It never replaces the project's checks: run them too.

## 0. Who runs what

Screenshots and page snapshots are large, and every later call in a thread re-reads them. So the browser work runs in a subagent and the dev's thread gets back text only.

- **The dev** writes the statements (step 1), starts the project's server from its own checkout (a server started inside the subagent dies with it) and records the commit, the branch and the URL.
- **The dev then starts one subagent** (Claude Code's foreground `general-purpose` agent, or a Codex/T3 delegate that can reach the preview) with a brief: "Run steps 2 to 5 of the `browser-proof` skill and return what its step 0 asks for", plus the statements, the URL and port, the commit, the checkout path, the evidence folder, the viewports and locales, and the fixture account. The subagent edits nothing in the repository.
- **The subagent returns text only:**
  - the statement table, with `passed`, `failed` or `untested` for every statement in the brief; a statement it could not run is `untested` with the reason, never left out;
  - the absolute path of each screenshot and of `assertions.md`;
  - the step 4 findings (console, requests, 390 px, keyboard);
  - for each `failed` or `untested` statement: the steps it took, what it expected and what the page showed (as text from the page), the console errors and failed requests, and the screenshot path.
- **The dev never `Read`s a screenshot.** The one exception: open one specific screenshot to diagnose a failure the text did not explain. To show the evidence, the final reply embeds each screenshot by absolute path with Markdown image syntax (`![02 saves on reload](/home/…/02-saves-on-reload-passed.png)`); T3 shows it to Filipe without it entering the model's context.
- **After a fix**, a new subagent re-checks the failed statements and every statement on a page the fix touched. The table in the PR comes from a run on the PR's final commit.

## 1. Statements before the browser

Before opening the page, turn each acceptance criterion into statements a person could check on screen:

- `Precondition: signed in as the fixture user`
- `It should show the saved value after a reload`

One statement per state change a person would notice, not one per label. Add the viewports and locales that matter: 390 px and 1440 px wide by default, and `pt-BR` and `en` where the UI has both (aconta).

For a bug fix, reproduce the failure on the code before your change (the base branch, or your change stashed) and capture it first. If it does not reproduce, say so: the fix then has no "before".

## 2. Make sure the page is your code

Parallel threads and worktrees share this machine, so the server on a port may be serving another branch.

- The dev starts the project's own dev or preview command from this checkout (step 0); the subagent only checks it.
- Confirm the listener: `ss -ltnp "sport = :<port>"`, then `ps -p <pid> -o args=` shows this checkout's path.
- Record `git rev-parse --short HEAD`, the branch and the URL.

## 3. Drive it

Use the first one available:

1. When browser work is authorized in T3, discover the preview tools and check `preview_status` first: `preview_open`, `preview_act`, `preview_snapshot`, `preview_resize`, and a screenshot of each state.
2. The project's own browser tooling, when it has some (a Playwright config, a puppeteer or axe script). Use it the way the project does.
3. The `playwright` CLI installed for the user (`~/.local/bin/playwright`), with a throwaway script kept outside the repo.

Never add Playwright or another browser dependency to a project for this. Look at the screen before marking a statement: `passed` means you saw it.

Keep each capture small: a screenshot of the element or the viewport that shows the state, not the full page. A statement that only needs a value (a text, a count, an attribute, a computed style) is checked with `preview_evaluate` or a text snapshot, with no image at all; reading the value from the live page counts as seeing it.

## 4. Checks the statements usually miss

On each changed page:

- the browser console shows no new errors;
- no failed requests (4xx, 5xx, blocked assets), and on a site with a privacy promise, no new third-party requests;
- the layout holds at 390 px: nothing clipped, overlapping or scrolling sideways;
- Portuguese text keeps its accents and fits its box;
- when the change touches a form or a dialog, the main path works with the keyboard alone (Tab, Enter, Esc).

## 5. Write it down

Keep the evidence outside the repository, so no project needs a `.gitignore` change: `~/evidence/<repo>/<issue-id>/`.

- Numbered screenshots named after the statement and its result: `01-precondition-signed-in.png`, `02-saves-on-reload-passed.png`.
- `assertions.md`: commit, branch, URL, viewport and locale, then one line per statement with `passed`, `failed` or `untested` and the reason. A statement you could not run is `untested` with the reason, never left out.
- Any throwaway script you used, so the run can be repeated.

## 6. Into the PR

The dev pastes the statement table the subagent returned into the PR's checks section as text, with the evidence folder path. Do not upload screenshots or video anywhere: local files never go to external hosts. Filipe can attach media by hand. `po-reviewer` can cite the table as proof that a UI behavior was exercised.

## Guardrails

- No secrets, tokens, real financial data or personal data on screen. Use fixtures (aconta) or a test account. If a flow needs real data, mark it `untested` and say why.
- A screenshot shows the live page you drove in this run. Never present a mock, a static render or an old capture as this run.
- One capture per meaningful state is enough. The goal is a reviewer who believes the behavior, not a gallery.
