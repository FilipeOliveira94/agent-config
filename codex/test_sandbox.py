"""Exercise the installed Linux Codex sandbox with disposable files only."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class SandboxTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("codex"), "requires Codex CLI")
    def test_permissions(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as root:
            home = Path(root)
            config = home / "config"
            config.mkdir()
            profile = Path(__file__).with_name("guarded.config.toml").read_text()
            (config/"config.toml").write_text(profile.replace("~/", str(home)+"/"))
            work = home / "work"
            work.mkdir()
            for path in (work/".env", work/"nested/.env.local", home/".config/gh/fixture"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("synthetic")
            result = subprocess.run([
                "codex", "sandbox", "-P", "guarded",
                "--", "/usr/bin/python3", "-c", """
from pathlib import Path
import socket
Path("output").write_text("ok")
for operation in [lambda: Path(".env").read_text(), lambda: Path("nested/.env.local").read_text(),
                  lambda: Path("../.config/gh/fixture").read_text(), lambda: Path("../outside").touch(),
                  lambda: socket.socket().bind(("127.0.0.1", 0))]:
    try:
        operation()
    except OSError as exc:
        if exc.errno not in (1, 13, 30):
            raise
    else:
        raise RuntimeError("expected sandbox denial")
print("verified")
"""], cwd=work, env=dict(os.environ, CODEX_HOME=str(config)),
                capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "verified")
            self.assertEqual((work/"output").read_text(), "ok")
