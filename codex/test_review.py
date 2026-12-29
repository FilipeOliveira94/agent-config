import os
import json
from unittest.mock import patch
from pathlib import Path
import subprocess
import tempfile
import unittest
import review


class ReviewTests(unittest.TestCase):
    def test_environment(self):
        with patch.dict(os.environ, FAKE_CREDENTIAL="fixture"):
            self.assertNotIn("FAKE_CREDENTIAL", review.environment())

    def test_read_only(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as tmp:
            root = Path(tmp)
            work = root / "checkout"
            work.mkdir()
            (work / "packet").write_text("fixture")
            (root / "credential").write_text("fixture")
            subprocess.run(["codex", "sandbox", *review.POLICY,
                            "--", "/usr/bin/python3", "-c", """
from pathlib import Path
import socket
if Path("packet").read_text() != "fixture":
    raise RuntimeError("read failed")
for action in (lambda: Path("new").touch(), lambda: Path("../credential").read_text(),
               lambda: socket.socket().bind(("127.0.0.1", 0))):
    try:
        action()
    except OSError as exc:
        if exc.errno not in (1, 2, 13, 30):
            raise
    else:
        raise RuntimeError("expected sandbox denial")
"""], cwd=work, env=review.environment(), check=True, timeout=20)

    def test_incomplete(self):
        for packet in ("BEGIN REVIEW\n1\nEND REVIEW\nBEGIN REVIEW\n2\nEND REVIEW", "", "diff", "END REVIEW", "BEGIN REVIEW\nEND REVIEW"):
            with self.assertRaises(ValueError):
                review.validate(packet)


    def test_final_only(self):
        events = [{"type": name} for name in (
            "thread.started", "turn.started", "item.completed", "turn.completed")]
        events[2]["item"] = dict(type="agent_message", phase="final_answer", text="BLOCK")
        output = "\n".join(map(json.dumps, events))
        self.assertEqual(review.verdict(output), "BLOCK")
        for invalid in (output.replace("BLOCK", " "), output.splitlines()[2], output + '\n{"type":"tool"}'):
            with self.assertRaises(ValueError):
                review.verdict(invalid)
