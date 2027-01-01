"""Exercise the installed Linux Codex sandbox with disposable files only."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ANDON = ".local/share/andon"
INCIDENTS = ".local/share/pipeline-oncall-agent"
DENIED = (
    "work/.env",
    "work/nested/.env.local",
    ".config/gh/fixture",
    INCIDENTS + "/heldout/incidents/fixture.json",
    ".config/odp/trino/odp/fixture",
    ANDON + "/andon.db",
    ANDON + "/andon.db-wal",
    ANDON + "/andon.db.bak-1",
    ANDON + "/andon.db.bak-moved-1/andon.db",
    ANDON + "/evening/report.txt",
    "Downloads/folder/fixture.pdf",
    "Download/fixture.pdf",
    "Transferências/fixture.pdf",
    "Transferencias/fixture.pdf",
    ".mozilla/firefox/profile/cookies.sqlite",
    ".config/mozilla/firefox/profile/cookies.sqlite",
    ".cache/mozilla/firefox/profile/fixture",
    "snap/firefox/common/.mozilla/firefox/profile/cookies.sqlite",
    ".config/google-chrome/Default/Cookies",
    ".cache/google-chrome/Default/fixture",
    ".config/chromium/Default/Cookies",
    ".cache/chromium/Default/fixture",
    "snap/chromium/common/chromium/Default/Cookies",
)
# Next to the denied ones, and needed: the spending count, the Git hooks every repo uses,
# and the separate profile of a headless Chrome.
READABLE = (INCIDENTS + "/spending.jsonl", ANDON + "/hours/hours.py",
            ".config/google-chrome-headless/fixture", "Documents/fixture")

CHECK = """
from pathlib import Path
import socket, sys
Path("output").write_text("ok")
denied, readable = (group.split(":") for group in sys.argv[1:])
for name in readable:
    Path("..", name).read_text()
operations = {name: Path("..", name).read_text for name in denied}
operations["write outside"] = Path("../outside").touch
operations["bind"] = lambda: socket.socket().bind(("127.0.0.1", 0))
allowed = []
for name, operation in operations.items():
    try:
        operation()
    except OSError as exc:
        if exc.errno not in (1, 13, 30):
            raise
    else:
        allowed.append(name)
print("allowed:", allowed)
"""


@unittest.skipUnless(shutil.which("codex"), "requires Codex CLI")
class SandboxTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory(dir=Path.home())
        self.addCleanup(root.cleanup)
        self.home = Path(root.name)
        self.work = self.home / "work"
        self.work.mkdir()

    def sandbox(self, *command, extra=""):
        """Run a command under the guarded profile, with `~` moved to the temporary home."""
        config = self.home / "config"
        config.mkdir(exist_ok=True)
        profile = Path(__file__).with_name("guarded.config.toml").read_text()
        rules = '":root" = "read"\n'
        self.assertIn(rules, profile)
        profile = profile.replace(rules, rules + extra).replace("~/", f"{self.home}/")
        (config / "config.toml").write_text(profile)
        return subprocess.run(["codex", "sandbox", "-P", "guarded", "--", *command],
                              cwd=self.work, env=dict(os.environ, CODEX_HOME=str(config)),
                              capture_output=True, text=True, timeout=20)

    def test_permissions(self):
        for name in DENIED + READABLE:
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("synthetic")
        result = self.sandbox("/usr/bin/python3", "-c", CHECK, ":".join(DENIED), ":".join(READABLE))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "allowed: []")
        self.assertEqual((self.work / "output").read_text(), "ok")

    def test_missing_folders_are_not_created(self):
        result = self.sandbox("/usr/bin/true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({path.name for path in self.home.iterdir()}, {"config", "work"})

    def test_andon_git_hook_still_refuses_a_commit(self):
        """Git skips a hook it cannot reach, so denying Andon's whole folder would turn its guard off."""
        hooks = self.home / ANDON / "hours/git-hooks"
        hooks.mkdir(parents=True)
        hook = hooks.parent / "git-hook"
        hook.write_text("#!/bin/sh\necho refused by the hook >&2\nexit 1\n")
        hook.chmod(0o555)
        (hooks / "pre-commit").symlink_to("../git-hook")
        for args in (["init", "-q"], ["config", "core.hooksPath", str(hooks)],
                     ["config", "user.name", "test"], ["config", "user.email", "test@example.invalid"],
                     ["commit", "-q", "--no-verify", "--allow-empty", "-m", "first"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        # An approved command can write .git and keeps the denies (Codex 0.180.0).
        result = self.sandbox("git", "commit", "--allow-empty", "-m", "second",
                              extra=f'"{self.work}/.git" = "write"\n')
        self.assertIn("refused by the hook", result.stderr)
        self.assertNotEqual(result.returncode, 0)
        # Without the hook the same commit works, so it was the hook that refused.
        result = self.sandbox("git", "commit", "--no-verify", "--allow-empty", "-m", "third",
                              extra=f'"{self.work}/.git" = "write"\n')
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
