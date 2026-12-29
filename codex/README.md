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

## Skills and reviews

Codex discovers the same [skills](../skills) in `~/.agents/skills`. No copied skills or separate install are needed. Start a new session after an update. Read [quota reviews](../claude/workflow/threads.md#codex-quota-reviews) when Claude reaches its limit. Reviewers require independently enforced read-only access. The guarded developer profile permits edits and cannot serve as that reviewer restriction.

See [security limits](../docs/SECURITY.md#codex-opt-in) and the official [permissions](https://developers.openai.com/codex/permissions) and [hooks](https://developers.openai.com/codex/hooks) guides.
