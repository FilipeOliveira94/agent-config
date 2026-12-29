#!/usr/bin/env python3
"""Adapt the shared command policy to the Codex PreToolUse protocol."""

import json
import re
import runpy
import sys
from pathlib import Path

CLAUDE = Path(__file__).resolve().parents[1] / "claude"
ASK_OWNER = (
    "Ask Filipe for approval before proceeding. Keep this call blocked. "
    "If Codex cannot request native approval, Filipe must perform the approved action."
)


# Match sensitive operation families anywhere, including in nested shell text.
# This deliberately includes harmless mentions. The sandbox controls actual reads.
CREDENTIAL = re.compile(r"\bgh\s+(?:auth\b|config\s+get\b)|\bgit\s+credential\b", re.I)


def decision(data, policy):
    tool = data["tool_name"]
    args = data["tool_input"]
    if not isinstance(tool, str) or not isinstance(args, dict):
        raise ValueError("invalid tool call")
    if tool == "mcp__t3_code__pull_request_merge":
        return "deny", "Direct merge blocked. Ask Filipe to handle it or use the verified coordinator gate when authorized."
    if tool == "Bash":
        command = args["command"]
        if not isinstance(command, str):
            raise ValueError("invalid command")
        if policy["merge_mentioned"](command):
            return "deny", "Direct merge blocked. Ask Filipe to handle it or use the verified coordinator gate when authorized."
        normalized = command.replace("\\\n", "").replace('"', "").replace("'", "")
        if CREDENTIAL.search(normalized):
            return "ask", "Policy check: credential command."
        # Codex gets neither the Claude coordinator nor the own-stack exception.
        return policy["decide"](command)
    if policy["CONNECTED"].match(tool):
        return policy["connected"](tool, args)
    return "deny", "Unexpected tool for this policy hook."


def block(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))


def main():
    try:
        data = json.load(sys.stdin)
        policy = runpy.run_path(str(CLAUDE / "hooks" / "bash-policy.py"))
        result, reason = decision(data, policy)
        if result == "allow":
            return
        block(f"{reason} {ASK_OWNER}" if result == "ask" else f"{reason} Ask Filipe to review the block. Do not retry by another route.")
    except Exception:
        block("Codex could not check this action. Ask Filipe to review the hook before proceeding.")


if __name__ == "__main__":
    main()
