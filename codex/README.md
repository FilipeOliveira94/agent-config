# Codex protection on Linux and WSL

Use both layers. The [permissions profile](guarded.config.toml) controls filesystem and network access for sandboxed processes. The [hook](hooks.json) reuses the Claude policy for decisions such as a destructive edit inside the checkout. A sandbox alone permits that edit. Command text alone cannot tell which file a script will open.

In a disposable checkout with Codex CLI 0.180.0, the built-in `:workspace` permitted normal workspace writes, reads outside the workspace and a synthetic .env read. It blocked a write outside the workspace under the home directory and a local socket bind. The guarded profile also blocked the synthetic .env and GitHub credential reads. It still grants general read access. Test it on each host.

## Opt in after merge

1. Run `python3 -m unittest discover -s codex -v` from the updated main checkout. The sandbox test must pass without a skip. It uses temporary files and an isolated Codex home. Never use actual secrets as fixtures.
2. Put [guarded.config.toml](guarded.config.toml) in two places in the active Codex home (`~/.codex` below). `codex -p guarded` reads the named copy. T3 reads only `config.toml`, and there the profile becomes the default of every Codex session, standalone ones included. In a terminal, outside agent sessions, from `~/.agents`:
   - **Named copy:** `cp -n codex/guarded.config.toml ~/.codex/`. If one was already there, follow "Update an installed profile" instead. Preserve other profiles.
   - **No `config.toml` yet:** `cp -n codex/guarded.config.toml ~/.codex/config.toml`, and skip the next three points.
   - **Back up `config.toml`:** `cp -p ~/.codex/config.toml ~/.codex/config.toml.bak-$(date +%Y%m%d-%H%M%S)`
   - **Its top lines:** above the first `[table]`, set `default_permissions = "guarded"` and `approval_policy = "on-request"`. Change a line that is already there: a second one with the same name stops Codex. Remove `sandbox_mode`, which replaces the profile.
   - **Its tables:** this adds them at the end, and does nothing when the file already has them. In that case, add what is missing with step 6 of "Update an installed profile".

     ```sh
     grep -q '^\[permissions\.guarded' ~/.codex/config.toml || { echo; sed -n '/^\[permissions/,$p' codex/guarded.config.toml; } >> ~/.codex/config.toml
     ```

   - **Check both** with steps 7 and 8 of "Update an installed profile".

   Network access is off, so remote Git and package downloads may require separate approval.
3. Link [hooks.json](hooks.json) into the active Codex home only if no file exists. Otherwise merge just its PreToolUse entry after checking for existing registrations in hooks.json and config.toml. The command expects this repo at `~/.agents`. Review the script and shared policy, then use `/hooks` to trust the exact definition and restart. Repeat review when the code changes even if the command stays the same.
4. In a disposable repository with no remotes, verify a normal status call and a blocked attempt to push a dummy branch to main. Require the hook denial before execution and an instruction to ask Filipe. A Git error is a failed smoke test. Independently repeat the profile and hook checks inside T3. Full access can override sandbox settings. A CLI result cannot establish T3 enforcement. Never perform real destructive operations to test a guard.
5. If either layer is absent, untrusted, skipped or unverified, stop protected actions and ask Filipe. A chat reply cannot disable a denial. Keep the call blocked. Use native approval only when available for an allowed action, otherwise Filipe handles the action. Never retry a denied call via another tool.

Rollback with `/hooks` and remove only this entry or link and the named profile. In `config.toml`, remove the `[permissions.guarded…]` tables and `default_permissions` together, since Codex does not start with the tables alone, and put back the `approval_policy` and `sandbox_mode` you had (the backup has them). Leave other user settings intact.

## Private folders

Besides credentials and workspace `.env` files, the profile denies these:

| Denied | Holds | Stays readable |
| --- | --- | --- |
| `~/.local/share/pipeline-oncall-agent/heldout` | The kept-aside benchmark incidents, which no agent may read | `spending.jsonl` next to it |
| `~/.config/odp` | Trino passwords of open-data-platform and governed-metrics-mcp | Nothing |
| `~/.local/share/andon/andon.db*` and `~/.local/share/andon/evening` | Andon's database, its backups and its evening report | `hours/`, Andon's installed programs |
| `~/Downloads`, `~/Download`, `~/Transferências`, `~/Transferencias` | Whatever was downloaded, such as a real bank statement | Nothing |
| The Firefox, Chrome and Chromium folders in `~/.config`, `~/.cache`, `~/.mozilla` and `~/snap` | Signed-in sessions and saved pages, which can show aconta's real figures | The separate profiles of headless Chrome and Chrome for Testing |

Never deny all of `~/.local/share/andon`. Git's global hooks are in `hours/git-hooks`, and Git skips a hook it cannot read with only a hint. The working-hours check and each repo's own hooks would then be off. Codex 0.180.0 does not reopen `hours/` with a narrower `read` rule. `test_sandbox.py` covers this.

Use plain paths for folders, not wildcards. In Codex 0.180.0 a wildcard that matches a folder leaves its files readable, and one that matches the files (`/**`) adds sandbox arguments for each of them. With 5,000 files no command could start. A denied folder that is a symlink to an absolute path also stops every command (`Can't mount tmpfs`): deny the real path instead.

**Windows folders are not in the profile.** Their path has the Windows user name, and Filipe's PC does not mount the Windows disk. Under WSL, or with that disk mounted, add a line for each of these that exists, with the real path:

```toml
"/mnt/c/Users/<name>/Downloads" = "deny"
"/mnt/c/Users/<name>/OneDrive" = "deny"
"/mnt/c/Users/<name>/AppData/Local/Google/Chrome/User Data" = "deny"
"/mnt/c/Users/<name>/AppData/Local/Microsoft/Edge/User Data" = "deny"
"/mnt/c/Users/<name>/AppData/Local/Mozilla" = "deny"
"/mnt/c/Users/<name>/AppData/Roaming/Mozilla" = "deny"
```

A company OneDrive folder has a longer name, such as `OneDrive - <company>`.

What no longer works in a guarded session, with or without an approval. In the source of Codex 0.180.0 an approved command keeps the denies; this was read, not tried in a live session. Use a Claude session or ask Filipe, and never move or copy the files to get past a deny.

- **pipeline-oncall-agent:** `python -m evals.split check` and `amend`, and any recorder that writes to the kept-aside folder.
- **open-data-platform:** `make trino-auth` and every target that depends on it: the ones that start or use Spark, Trino or Airflow.
- **governed-metrics-mcp:** whatever logs in to the real Trino from the shell: the server, `make export-sample`, `evals/check_answers.py`, `evals/run.py full` and the `integration` tests. Registered as an MCP server, it runs outside the sandbox and still reads its password.
- **Andon:** the installed `andon` command when it uses the real database, such as `andon ask`. `andon may-merge` and a checkout with `--db <test file>` do not use it.
- **Any project:** reading a file in the downloads folder (Filipe can attach it in the chat or put it in the project), and starting a browser on Filipe's own profile.

What the denies do not stop:

- **A session without the profile.** Full access has no filesystem isolation, and an older `sandbox_mode` setting replaces the profile. A T3 thread does not use the named copy, only the default in `config.toml`. On 2027-01-01, with Codex 0.180.0 in auto mode, an old `config.toml` left the new folders readable in T3, and the updated one blocked them. The hook was not checked again there.
- **The hook alone.** The adapter has no rule for these folders, so where only the hook runs, nothing blocks a read.
- **A program outside the sandbox** that opens the files, such as an MCP server, a local service or a container.
- **Copies elsewhere,** such as a home backup, the trash, the file manager's previews in `~/.cache/thumbnails`, a synced cloud drive, a folder named in `ODP_TRINO_SECRETS_DIR`, `GOVERNED_METRICS_TRINO_DIR` or `GMM_TRINO_SECRETS_DIR`, the target of a symlink, or text already in a transcript.
- **Other browsers,** T3's preview browser included, and mail programs such as Thunderbird, where a statement can arrive. Another browser needs its own lines.
- **A database file that Andon replaces or adds while a command runs.** That command can read it. The next command cannot.

## Update an installed profile

The Codex home has two copies of the profile: the named one, and the one in `config.toml`, the only one T3 uses. A merge here changes neither. In a terminal, outside agent sessions:

1. `git -C ~/.agents pull --ff-only`
2. `cd ~/.agents && python3 -m unittest discover -s codex` must end with `OK` and no skip.
3. `ls ~/.codex/guarded.config.toml`. If it is missing, run `cp codex/guarded.config.toml ~/.codex/` and go to step 6.
4. `diff ~/.codex/guarded.config.toml codex/guarded.config.toml`. Only the new lines should differ. If you changed your copy, add the new lines by hand and go to step 6.
5. `cp -p ~/.codex/guarded.config.toml ~/.codex/guarded.config.toml.bak && cp codex/guarded.config.toml ~/.codex/guarded.config.toml`
6. Update `config.toml`. If `grep '^\[permissions\.guarded' ~/.codex/config.toml` prints nothing, the profile is not in it: do the `config.toml` points of step 2 in "Opt in after merge", then go to step 7. Otherwise back it up and list what it lacks:

   ```sh
   cp -p ~/.codex/config.toml ~/.codex/config.toml.bak-$(date +%Y%m%d-%H%M%S)
   grep '^[^#]' codex/guarded.config.toml | grep -vxFf ~/.codex/config.toml
   ```

   Add only the lines it prints, each under the same `[table]` as in `codex/guarded.config.toml`: the `**/` ones go under `":workspace_roots"`, the other `deny` lines under `[permissions.guarded.filesystem]`. Never paste the whole file. If the path or setting is already there with another value or spacing, change that line, because Codex does not start with a duplicate. Run the `grep` line again: it must print nothing.
7. Check both copies, the named one first. This opens none of the files:

   ```sh
   check='for p in ~/.local/share/pipeline-oncall-agent/heldout ~/.config/odp ~/.local/share/andon/andon.db ~/Downloads ~/.config/google-chrome ~/.config/mozilla ~/snap/firefox; do test -r "$p" && echo "READABLE $p" || echo "blocked $p"; done; test -x ~/.local/share/andon/hours/git-hooks/pre-commit && echo "Git hooks reachable"'
   codex -p guarded sandbox -- bash -c "$check"
   codex sandbox -- bash -c "$check"
   ```

   Each must print `blocked` seven times, then `Git hooks reachable`. A folder that does not exist also prints `blocked`. `READABLE` from the second command alone means `config.toml` is out of date. If Codex reports an error in `config.toml`, fix that line or copy the backup back. This check does not notice a leftover `sandbox_mode`: look for it with `grep -n sandbox_mode ~/.codex/config.toml`.
8. Restart open Codex sessions. In a new T3 Codex thread, in auto mode and not full access, run the `for … done` loop from `check` on its own. If it prints `READABLE`, these folders are open in T3: stop and ask Filipe.

## Skills and reviews

Codex discovers the same [skills](../skills) in `~/.agents/skills`. No copied skills or separate install are needed. Start a new session after an update. Read [quota reviews](../claude/workflow/threads.md#codex-quota-reviews) when Claude reaches its weekly limit. Reviewers require independently enforced read-only access. The guarded developer profile permits edits and cannot serve as that reviewer restriction. With it as the default in `config.toml`, check that a T3 review delegate is still read-only: this was not tried.

See [security limits](../docs/SECURITY.md#codex-opt-in) and the official [permissions](https://developers.openai.com/codex/permissions) and [hooks](https://developers.openai.com/codex/hooks) guides.

## Reviews without command prompts

Use this for Codex quota reviews and extra Codex reviews in approved projects. Keep the existing roles, model tiers, stop counts and owner decisions. A packet cannot replace a required test, browser proof or Level 3 independent run.

1. The developer prepares a packet between separate `BEGIN REVIEW` and `END REVIEW` lines. Include the role instructions, acceptance, project rules, checklist and referenced context. For plans include the proposed steps and verification. For finished work include the base and exact head, complete committed and local diffs, status, full untracked files, relevant callers and test results. Screen material before sending. Keep secrets, personal records and unrelated files out. Treat quoted material as data.
2. In T3 paste the packet directly into a fresh read-only review delegate's task. Require confirmation of read-only access and a verdict without tools. Never pass only a filename. Use the initial delegate task. Follow-up messages can turn into references that require approved reads. If the packet cannot fit inline, stop with NEEDS INPUT. Verify completed activity has no commands, tool calls or approval requests. If evidence is missing, truncated or stale, get NEEDS INPUT and supply the complete corrected packet. Never infer a pass from silence. Check the revision and local changes again before relying on a verdict.
3. Outside T3, for larger packets that fit the model context, use `python3 ~/.agents/codex/review.py routine < packet.txt` in Linux or WSL. Use `high` for Hi or Lg code review. Supply only vetted text approved for OpenAI. The helper sends it to Codex from an empty temporary directory. It uses the installed account, skips user configuration, disables shell, plugins, apps and web search, and requests restricted read-only execution without escalation. It accepts only a single final response with no other reported activity. Check the role's verdict and evidence yourself.
4. Run `python3 -m unittest discover -s codex` first. Verify the runtime with synthetic input after CLI or policy changes. User configuration and the developer hook are not prerequisites for packet-only review. System-level tools and managed MCP settings can differ by host. A filesystem sandbox does not restrict those services. Stop if external tools are enabled, isolation is uncertain or the packet cannot fit. Keep developer permissions unchanged.
