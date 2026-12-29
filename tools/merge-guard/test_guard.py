import base64
import copy
import socket
import os
import unittest
from unittest.mock import Mock

import guard

HEAD, BASE = "a"*40, "b"*40
REPO = "example/project"
BATCH = "- **Batch mode (test):** see batch.md"
REQUEST = {"repo": REPO, "number": 7, "head": HEAD}
PR = "/pulls/7"


def state():
    return dict(repo=REPO, uid=1500, checkout="/srv/project", expires=1200,
                batch_line=BATCH, batch_file="batch.md", level3_safe=False, broker_bound=True,
                protected=["policy/*"], high=["db/*"], checks={"test": 42},
                designation="batch-8", evidence=dict(
                    **REQUEST, base=BASE, designation="batch-8", expires=1100,
                    batch_risk="Med", seen_risk="Med", batch_size="Md", seen_size="Md", database=False, worker="dev", owner_reserved=False, approved=True, body="",
                    policy_passed=True, quota=True, final_split=False,
                    reviews={"code": dict(provider="codex", reviewer="review1",
                                          readonly=True, passed=True)}, extras=[]))


def agents(line=BATCH):
    block = f"""## Agent workflow
{line}
- **OpenAI project access:** approved
- **Codex merge gate:** enabled
"""
    return {"type": "file", "encoding": "base64",
            "content": base64.b64encode(block.encode()).decode()}


def responses():
    ref = dict(repo={"full_name": REPO}, ref="main", sha=BASE)
    protection = dict(enforce_admins={"enabled": True}, required_status_checks=dict(
        strict=True, checks=[dict(context="test", app_id=42)]))
    return {PR: dict(number=7, state="open", body="", draft=False, mergeable=True,
                     mergeable_state="clean", changed_files=1, base=ref,
                     head=dict(ref, ref="feature", sha=HEAD)),
            "/branches/main/protection": protection,
            "/branches/main": {"commit": {"sha": BASE}, "protected": True},
            "/contents/AGENTS.md?ref="+BASE: agents(),
            PR+"/files?per_page=100": [{"filename": "src/file", "status": "modified"}],
            f"/commits/{HEAD}/check-runs?per_page=100&filter=latest":
                dict(total_count=1, check_runs=[dict(name="test", head_sha=HEAD,
                     app={"id": 42}, status="completed", conclusion="success")]),
            f"/commits/{HEAD}/status?per_page=100": dict(total_count=0, statuses=[])}


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.s = state()
        self.e = self.s["evidence"]
        self.data = responses()
        self.pr = self.data[PR]
        self.api = Mock()
        self.api.get.side_effect = self.data.__getitem__
        self.api.merge.return_value = {"merged": True}
        self.api.repo = REPO
        self.context = (1500, "/srv/project", "main")
        self.load = Mock(return_value=copy.deepcopy(self.s))

    def run_guard(self):
        self.load.return_value = copy.deepcopy(self.s)
        guard.merge(REQUEST, self.context, self.load, self.api, lambda: 1000)

    def denied(self):
        with self.assertRaises((guard.Denied, KeyError, OSError)):
            self.run_guard()
        self.api.merge.assert_not_called()

    def variations(self, obj, **cases):
        for key, values in cases.items():
            original = obj[key]
            for value in values:
                with self.subTest(key=key, value=value):
                    obj[key] = value
                    self.denied()
            obj[key] = original

    def test_quota_and_normal(self):
        for quota in (True, False):
            self.e["quota"] = quota
            self.e["reviews"]["code"]["provider"] = "codex" if quota else "claude"
            self.run_guard()
            self.api.merge.assert_called_once_with(7, HEAD)
            self.api.merge.reset_mock()

    def test_identity(self):
        for self.context in [(1501, "/srv/project", "main"), (1500, "/tmp", "main"),
                             (1500, "/srv/project", "feature")]:
            self.denied()

    def test_record(self):
        self.variations(self.s, expires=[999], designation=["", "new"], repo=["other/repo"],
                        broker_bound=[False], checks=[{}])
        self.variations(self.e, expires=[999], head=[BASE], base=[HEAD], number=[8],
                        approved=[False], policy_passed=[False], owner_reserved=[True],
                        quota=[False], reviews=[{}], extras=[["security"]], batch_risk=["Hi"],
                        seen_risk=["Hi"], batch_size=["?"], seen_size=["?"])
        self.variations(self.e["reviews"]["code"], passed=[False], readonly=[False],
                        reviewer=["dev"], provider=["unknown"])
        for key in list(self.s):
            old = self.s.pop(key)
            with self.subTest(missing=key):
                self.denied()
            self.s[key] = old

    def test_revoked(self):
        self.load.side_effect = [self.s, dict(self.s, designation="replacement")]
        self.denied()

    def test_pr(self):
        self.variations(self.pr, state=["closed"], draft=[True], mergeable=[False, None],
                        mergeable_state=["behind"], changed_files=[2], body=["edited"])
        self.variations(self.pr["base"], ref=["release"], sha=[HEAD])
        self.variations(self.pr["head"], sha=[BASE], repo=[{"full_name": "fork/x"}])
        self.data["/branches/main"]["commit"]["sha"] = HEAD
        self.denied()

    def test_protection(self):
        p = self.data["/branches/main/protection"]
        self.variations(p, enforce_admins=[{"enabled": False}])
        self.variations(p["required_status_checks"], strict=[False], checks=[[]])
        p["required_pull_request_reviews"] = {"bypass_pull_request_allowances": {"users": [1]}}
        self.denied()

    def test_checks(self):
        checks = self.data[f"/commits/{HEAD}/check-runs?per_page=100&filter=latest"]
        run = checks["check_runs"][0]
        self.variations(run, name=["other"], status=["queued"], head_sha=[BASE],
                        app=[{"id": 99}], conclusion=["cancelled", "failure", None])
        self.variations(checks, total_count=[101], check_runs=[[run, run]])
        checks.update(total_count=0, check_runs=[])
        self.denied()
        checks.update(total_count=1, check_runs=[run])
        status = self.data[f"/commits/{HEAD}/status?per_page=100"]
        status.update(total_count=1, statuses=[{"state": "pending"}])
        self.denied()

    def test_files(self):
        item = self.data[PR+"/files?per_page=100"][0]
        paths = ["AGENTS.override.md", ".codex/config.toml", ".agents/skills/x",
                 ".mcp.json", "pkg/.claude/rules/x", "nested/AGENTS.md", "CLAUDE.md", "batch.md", "policy/x", "db/x",
                 ".github/workflows/y", ".claude/x", "skills/x", "claude/x",
                 "install.sh", "tools/merge-guard/x"]
        self.variations(item, filename=paths)
        item.update(status="renamed", previous_filename="safe")
        self.variations(item, previous_filename=paths)

    def test_live_policy(self):
        key = "/contents/AGENTS.md?ref="+BASE
        doc = self.data[key]
        for line in (BATCH, "OpenAI project access", "Codex merge gate", "Agent workflow"):
            doc["content"] = base64.b64encode(
                base64.b64decode(agents()["content"]).replace(line.encode(), b"")).decode()
            self.denied()

    def test_level3(self):
        line = self.s["batch_line"] = BATCH.replace("mode", "mode, level 3")
        self.data["/contents/AGENTS.md?ref="+BASE] = agents(line)
        self.denied()
        self.s["level3_safe"] = True
        self.e["final_split"] = True
        self.denied()
        self.e.update(seen_risk="Hi", database=True, restore_tested=True, backup=True,
                      copy_tested=True, hi_verified=True)
        self.e["body"] = self.pr["body"] = "## Hi evidence\n" + "\n".join(
            name+": nothing" for name in guard.FIELDS) + "\n## Tests"
        for role in ("po", "independent"):
            self.e["reviews"][role] = dict(self.e["reviews"]["code"], reviewer=role)
        self.run_guard()
        self.api.merge.reset_mock()
        self.variations(self.e, hi_verified=[False], restore_tested=[False], backup=[False],
                        copy_tested=[False], seen_size=["Lg"])
        self.e["reviews"].pop("independent")
        self.denied()

    def test_api_failure(self):
        self.api.get.side_effect = OSError()
        self.denied()

    def test_kernel_identity(self):
        sock, other = socket.socketpair()
        with sock, other:
            self.assertEqual(guard.peer(sock)[0], os.getuid())

    def test_changed_during_checks(self):
        def get(path):
            if path == PR and self.api.get.call_count > 1:
                return dict(self.pr, head=dict(self.pr["head"], sha=BASE))
            return self.data[path]

        self.api.get.side_effect = get
        self.denied()

    def test_merge_refused(self):
        self.api.merge.return_value = {"merged": False}
        with self.assertRaisesRegex(guard.Denied, "merge refused"):
            self.run_guard()
        self.api.merge.assert_called_once_with(7, HEAD)

    def test_wire(self):
        self.wire(200, b"merged")

    def test_uncertain_merge(self):
        for status in (502, 504, 307):
            with self.subTest(status=status):
                self.wire(status, b"unconfirmed:")

    def test_definite_refusal(self):
        for status in (405, 409):
            self.wire(status, b"blocked:")

    def wire(self, status, expected):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        puts = []

        def respond(method, url, data, headers):
            path = url.removeprefix("/repos/"+REPO)
            if method == "PUT":
                response.status = status
                puts.append((path, json.loads(data)))
                payload = {"merged": True}
            else:
                payload = self.data[path]
            response.read.return_value = json.dumps(payload).encode()

        server, client = socket.socketpair()
        with (server, client, tempfile.TemporaryDirectory() as tmp,
            patch.object(guard, "ROOT", Path(tmp)) as root,
           patch.object(guard.http.client, "HTTPSConnection") as https):
            conn = https.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.getheader.return_value = None
            conn.request.side_effect = respond
            self.s.update(checkout=os.getcwd(), uid=1500, expires=4000000000)
            self.e["expires"] = self.s["expires"]
            (root/"state.json").write_text(json.dumps(self.s))
            (root/"token").write_text("fixture")
            client.sendall(json.dumps(REQUEST).encode()+b"\n")
            with patch.object(guard, "identity", return_value=(1500, os.getcwd(), "main")):
                guard.serve(server)
            self.assertTrue(client.recv(100).startswith(expected))
            self.assertEqual(puts, [(PR+"/merge", {"sha": HEAD, "merge_method": "merge"})])

    def test_transport_denies_redirect_and_pagination(self):
        from unittest.mock import patch
        with patch.object(guard.http.client, "HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            for response.status, response.getheader.return_value in [(302, None), (200, "next")]:
                with self.assertRaises(guard.Denied):
                    guard.GitHub(REPO, "fixture").get(PR)

    def test_checkout_from_socket(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from contextlib import chdir
        a, b = socket.socketpair()
        with a, b, TemporaryDirectory() as tmp, chdir(tmp):
            head = Path(".git/HEAD")
            head.parent.mkdir()
            head.write_text("ref: refs/heads/main\n")
            s = dict(uid=os.getuid(), checkout=os.getcwd())
            self.assertEqual(guard.identity(a, s), (s["uid"], s["checkout"], "main"))
            with self.assertRaisesRegex(guard.Denied, "peer"):
                guard.identity(a, dict(s, checkout=tmp+"/other"))
            head.write_text("ref: refs/heads/feature\n")
            with self.assertRaisesRegex(guard.Denied, "branch"):
                guard.identity(a, s)

    def test_client_disconnect(self):
        import request_merge
        from unittest.mock import patch
        with patch.object(socket, "socket") as make:
            sock = make.return_value.__enter__.return_value
            for error in (TimeoutError(), ConnectionResetError()):
                sock.makefile.return_value.readline.side_effect = error
                with self.assertRaisesRegex(SystemExit, "Check the PR"):
                    request_merge.send(REQUEST)
