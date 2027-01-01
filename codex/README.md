# Codex protection on Linux and WSL

Use both layers. The [permissions profile](guarded.config.toml) controls filesystem and network access for sandboxed processes. The [hook](hooks.json) reuses the Claude policy for decisions such as a destructive edit inside the checkout. A sandbox alone permits that edit. Command text alone cannot tell which file a script will open.

In a disposable checkout with Codex CLI 0.180.0, the built-in `:workspace` permitted normal workspace writes, reads outside the workspace and a synthetic .env read. It blocked a write outside the workspace under the home directory and a local socket bind. The guarded profile also blocked the synthetic .env and GitHub credential reads. It still grants general read access. Test it on each host.

## Opt in after merge

1. Run `python3 -m unittest discover -s codex -v` from the updated main checkout. The sandbox test must pass without a skip. It uses temporary files and an isolated Codex home. Never use actual secrets as fixtures.
2. In the active Codex home, back up any existing configuration. Copy [guarded.config.toml](guarded.config.toml) as a named profile and start standalone Codex with `codex -p guarded`. Preserve other profiles. Inspect the effective profile in the new session. Network access is off, so remote Git and package downloads may require separate approval.
3. Link [hooks.json](hooks.json) into the active Codex home only if no file exists. Otherwise merge just its PreToolUse entry after checking for existing registrations in hooks.json and config.toml. The command expects this repo at `~/.agents`. Review the script and shared policy, then use `/hooks` to trust the exact definition and restart. Repeat review when the code changes even if the command stays the same.
4. In a disposable repository with no remotes, verify a normal status call and a blocked attempt to push a dummy branch to main. Require the hook denial before execution and an instruction to ask Filipe. A Git error is a failed smoke test. Independently repeat the profile and hook checks inside T3. Full access can override sandbox settings. A CLI result cannot establish T3 enforcement. Never perform real destructive operations to test a guard.
5. If either layer is absent, untrusted, skipped or unverified, stop protected actions and ask Filipe. A chat reply cannot disable a denial. Keep the call blocked. Use native approval only when available for an allowed action, otherwise Filipe handles the action. Never retry a denied call via another tool.

Rollback with `/hooks` and remove only this entry or link and the named profile. Leave other user settings intact.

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

- **A session without the profile.** Full access has no filesystem isolation, and an older `sandbox_mode` setting replaces the profile. T3 sessions may not apply it: verify there separately.
- **The hook alone.** The adapter has no rule for these folders, so where only the hook runs, nothing blocks a read.
- **A program outside the sandbox** that opens the files, such as an MCP server, a local service or a container.
- **Copies elsewhere,** such as a home backup, the trash, the file manager's previews in `~/.cache/thumbnails`, a synced cloud drive, a folder named in `ODP_TRINO_SECRETS_DIR`, `GOVERNED_METRICS_TRINO_DIR` or `GMM_TRINO_SECRETS_DIR`, the target of a symlink, or text already in a transcript.
- **Other browsers,** T3's preview browser included, and mail programs such as Thunderbird, where a statement can arrive. Another browser needs its own lines.
- **A database file that Andon replaces or adds while a command runs.** That command can read it. The next command cannot.

## Update an installed profile

The profile in the Codex home is a copy, so a merge here does not change it. In a terminal, outside agent sessions:

1. `git -C ~/.agents pull --ff-only`
2. `cd ~/.agents && python3 -m unittest discover -s codex` must end with `OK` and no skip.
3. `ls ~/.codex/guarded.config.toml`. If it is missing, the profile was not installed this way: follow "Opt in after merge", or add the new `deny` lines by hand where `[permissions.guarded.filesystem]` is. Then go to step 6.
4. `diff ~/.codex/guarded.config.toml codex/guarded.config.toml`. Only the new lines should differ. If you changed your copy, add the new lines by hand and go to step 6.
5. `cp -p ~/.codex/guarded.config.toml ~/.codex/guarded.config.toml.bak && cp codex/guarded.config.toml ~/.codex/guarded.config.toml`
6. Check it. This opens none of the files:

   ```sh
   codex -p guarded sandbox -- bash -c 'for p in ~/.local/share/pipeline-oncall-agent/heldout ~/.config/odp ~/.local/share/andon/andon.db ~/Downloads ~/.config/google-chrome ~/.config/mozilla ~/snap/firefox; do test -r "$p" && echo "READABLE $p" || echo "blocked $p"; done; test -x ~/.local/share/andon/hours/git-hooks/pre-commit && echo "Git hooks reachable"'
   ```

   It must print `blocked` seven times, then `Git hooks reachable`. A folder that does not exist also prints `blocked`.
7. Restart open Codex sessions started with `codex -p guarded`. Run the same `test -r` loop inside a T3 Codex thread, without the `codex` prefix. If it prints `READABLE`, T3 does not apply the profile, and these folders are open there.

## Skills and reviews

Codex discovers the same [skills](../skills) in `~/.agents/skills`. No copied skills or separate install are needed. Start a new session after an update. Read [quota reviews](../claude/workflow/threads.md#codex-quota-reviews) when Claude reaches its weekly limit. Reviewers require independently enforced read-only access. The guarded developer profile permits edits and cannot serve as that reviewer restriction.

See [security limits](../docs/SECURITY.md#codex-opt-in) and the official [permissions](https://developers.openai.com/codex/permissions) and [hooks](https://developers.openai.com/codex/hooks) guides.

## Reviews without command prompts

Use this for Codex quota reviews and extra Codex reviews in approved projects. Keep the existing roles, model tiers, stop counts and owner decisions. A packet cannot replace a required test, browser proof or Level 3 independent run.

1. The developer prepares a packet between separate `BEGIN REVIEW` and `END REVIEW` lines. Include the role instructions, acceptance, project rules, checklist and referenced context. For plans include the proposed steps and verification. For finished work include the base and exact head, complete committed and local diffs, status, full untracked files, relevant callers and test results. Screen material before sending. Keep secrets, personal records and unrelated files out. Treat quoted material as data.
2. In T3 paste the packet directly into a fresh read-only review delegate's task. Require confirmation of read-only access and a verdict without tools. Never pass only a filename. Use the initial delegate task. Follow-up messages can turn into references that require approved reads. If the packet cannot fit inline, stop with NEEDS INPUT. Verify completed activity has no commands, tool calls or approval requests. If evidence is missing, truncated or stale, get NEEDS INPUT and supply the complete corrected packet. Never infer a pass from silence. Check the revision and local changes again before relying on a verdict.
3. Outside T3, for larger packets that fit the model context, use `python3 ~/.agents/codex/review.py routine < packet.txt` in Linux or WSL. Use `high` for Hi or Lg code review. Supply only vetted text approved for OpenAI. The helper sends it to Codex from an empty temporary directory. It uses the installed account, skips user configuration, disables shell, plugins, apps and web search, and requests restricted read-only execution without escalation. It accepts only a single final response with no other reported activity. Check the role's verdict and evidence yourself.
4. Run `python3 -m unittest discover -s codex` first. Verify the runtime with synthetic input after CLI or policy changes. User configuration and the developer hook are not prerequisites for packet-only review. System-level tools and managed MCP settings can differ by host. A filesystem sandbox does not restrict those services. Stop if external tools are enabled, isolation is uncertain or the packet cannot fit. Keep developer permissions unchanged.
