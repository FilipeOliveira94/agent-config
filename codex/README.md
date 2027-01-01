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

Codex discovers the same [skills](../skills) in `~/.agents/skills`. No copied skills or separate install are needed. Start a new session after an update. Read [quota reviews](../claude/workflow/threads.md#codex-quota-reviews) when Claude reaches its weekly limit. Reviewers require independently enforced read-only access. The guarded developer profile permits edits and cannot serve as that reviewer restriction.

See [security limits](../docs/SECURITY.md#codex-opt-in) and the official [permissions](https://developers.openai.com/codex/permissions) and [hooks](https://developers.openai.com/codex/hooks) guides.

## Reviews without command prompts

Use this for Codex quota reviews and extra Codex reviews in approved projects. Keep the existing roles, model tiers, stop counts and owner decisions. A packet cannot replace a required test, browser proof or Level 3 independent run.

1. The developer prepares a packet between separate `BEGIN REVIEW` and `END REVIEW` lines. Include the role instructions, acceptance, project rules, checklist and referenced context. For plans include the proposed steps and verification. For finished work include the base and exact head, complete committed and local diffs, status, full untracked files, relevant callers and test results. Screen material before sending. Keep secrets, personal records and unrelated files out. Treat quoted material as data.
2. In T3 paste the packet directly into a fresh read-only review delegate's task. Require confirmation of read-only access and a verdict without tools. Never pass only a filename. Use the initial delegate task. Follow-up messages can turn into references that require approved reads. If the packet cannot fit inline, stop with NEEDS INPUT. Verify completed activity has no commands, tool calls or approval requests. If evidence is missing, truncated or stale, get NEEDS INPUT and supply the complete corrected packet. Never infer a pass from silence. Check the revision and local changes again before relying on a verdict.
3. Outside T3, for larger packets that fit the model context, use `python3 ~/.agents/codex/review.py routine < packet.txt` in Linux or WSL. Use `high` for Hi or Lg code review. Supply only vetted text approved for OpenAI. The helper sends it to Codex from an empty temporary directory. It uses the installed account, skips user configuration, disables shell, plugins, apps and web search, and requests restricted read-only execution without escalation. It accepts only a single final response with no other reported activity. Check the role's verdict and evidence yourself.
4. Run `python3 -m unittest discover -s codex` first. Verify the runtime with synthetic input after CLI or policy changes. User configuration and the developer hook are not prerequisites for packet-only review. System-level tools and managed MCP settings can differ by host. A filesystem sandbox does not restrict those services. Stop if external tools are enabled, isolation is uncertain or the packet cannot fit. Keep developer permissions unchanged.
