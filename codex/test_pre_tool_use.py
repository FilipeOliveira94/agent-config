"""Exercise the hook protocol with JSON fixtures. No fixture command is executed."""

import json
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path

HOOK = Path(__file__).with_name("pre_tool_use.py")


class CodexHookTests(unittest.TestCase):
    def invoke(self, payload):
        result = subprocess.run(
            [sys.executable, str(HOOK)], input=json.dumps(payload),
            text=True, capture_output=True, check=True,
        )
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout else None

    def bash(self, command):
        return self.invoke({"tool_name": "Bash", "tool_input": {"command": command}})

    def test_normal_command_leaves_native_permissions_in_charge(self):
        self.assertIsNone(self.bash("git status --short"))

    def test_approval_case_blocks_and_asks_filipe(self):
        result = self.bash("sudo true")
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn("Ask Filipe for approval", result["permissionDecisionReason"])

    def test_credential_command_blocks(self):
        commands = (
            "gh auth token",
            "cat <(gh auth token)",
            "git credential fill",
            "gh auth status -t",
            "gh config get oauth_token",
            "true && gh auth token",
            "true&gh auth token",
            "sleep 1 &gh auth token",
            "gh\u00a0auth token",
            "bash <<'SCRIPT'\ngh auth token\nSCRIPT",
            "cd /tmp; gh auth token",
            "echo $(gh auth token)",
            "GH_HOST=github.com gh auth token",
            "gh  auth token",
            "'gh' auth token",
            "gh auth " + chr(92) + "\ntoken",
            "true\ngh auth token",
            "bash -c 'gh auth token'",
        )
        for command in commands:
            with self.subTest(command=command):
                self.assertIn("Ask Filipe", self.bash(command)["permissionDecisionReason"])

    def test_merge_has_no_approval_path(self):
        for result in (self.bash("gh pr merge 123 --merge"),
                       self.bash("gh pr merge 123 --merge --match-head-commit " + "0123456789" * 4),
                       self.invoke({"tool_name": "mcp__t3_code__pull_request_merge", "tool_input": {}})):
            self.assertEqual(result["permissionDecision"], "deny")
            self.assertNotIn("Ask Filipe for approval", result["permissionDecisionReason"])

    def test_connected_tool_requires_approval(self):
        result = self.invoke({"tool_name": "mcp__claude_ai_Gmail__send_email", "tool_input": {}})
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn("Ask Filipe", result["permissionDecisionReason"])

    def test_registered_command(self):
        entry, = json.loads(HOOK.with_name("hooks.json").read_text())["hooks"]["PreToolUse"]
        for name in ("Bash", "mcp__t3_code__pull_request_merge", "mcp__claude_ai_Gmail__send_email"):
            self.assertRegex(name, entry["matcher"])
        command = entry["hooks"][0]["command"]
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git push origin main"}})

            def invoke():
                return subprocess.run(["/bin/sh", "-c", command], cwd=tmp,
                                      env={"HOME": tmp}, input=payload, text=True,
                                      capture_output=True, timeout=10)

            self.assertEqual(invoke().returncode, 2)
            (home / ".agents").symlink_to(HOOK.resolve().parents[1])
            result = invoke()
            self.assertEqual(result.returncode, 0, result.stderr)
            output = json.loads(result.stdout)["hookSpecificOutput"]
            self.assertEqual(output["permissionDecision"], "deny")
            self.assertIn("Ask Filipe", output["permissionDecisionReason"])

    def test_malformed_hook_data_blocks(self):
        self.assertEqual(self.invoke({})["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()
