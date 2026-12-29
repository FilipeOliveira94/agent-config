"""One request per accepted Linux Unix-domain socket. See README before use."""
import base64
import fnmatch
import http.client
import json
import os
from pathlib import Path
import re
import socket
import struct
import time

ROOT = Path("/etc/batch-merge")
FIELDS = ("Effect", "Rules at stake", "Verdicts", "Not verified", "Undo")


class Denied(Exception):
    pass


def require(ok, gate):
    if not ok:
        raise Denied(gate)


def positive(n):
    return type(n) is int and n > 0


def peer(sock):
    pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return uid, os.readlink(f"/proc/{pid}/cwd")


def identity(sock, state):
    uid, cwd = peer(sock)
    require(uid == state["uid"] and cwd == state["checkout"], "peer")
    git = Path(cwd) / ".git"
    require(git.is_dir() and not git.is_symlink(), "main checkout")
    require((git / "HEAD").read_text().strip() == "ref: refs/heads/main", "branch")
    return uid, cwd, "main"


def workflow(doc, s):
    require(doc["type"] == "file" and doc["encoding"] == "base64", "workflow file")
    text = base64.b64decode(doc["content"]).decode()
    blocks = re.split(r"(?m)^#{1,6} Agent workflow[ \t]*$", text)
    require(len(blocks) == 2, "workflow section")
    lines = re.split(r"(?m)^#{1,6} ", blocks[1])[0].splitlines()
    batch = s["batch_line"]
    require(batch.startswith(("- **Batch mode (", "- **Batch mode, level 3 ("))
            and s["batch_file"] and s["batch_file"] in batch, "batch")
    for prefix, expected in [("Batch mode", batch),
                             ("OpenAI project access", "- **OpenAI project access:** approved"),
                             ("Codex merge gate", "- **Codex merge gate:** enabled")]:
        require([x for x in lines if x.strip().startswith("- **"+prefix)] == [expected], prefix)
    level3 = batch.startswith("- **Batch mode, level 3 (")
    require(type(s["level3_safe"]) is bool, "level policy")
    if level3:
        require(s["level3_safe"] and s["repo"].lower() != "filipeoliveira94/agent-config",
                "level 3 eligibility")
    return level3


def file_risk(files, pr, s):
    require(0 < len(files) == pr["changed_files"] <= 100, "file count")
    protected = [".github/*", ".claude/*", "claude/*", "skills/*", "tools/merge-guard/*",
                 "install.sh", *s["protected"]]
    high = s["high"]
    require(isinstance(high, list) and isinstance(s["protected"], list), "path rules")
    paths = {item["filename"] for item in files}
    require(len(paths) == len(files), "duplicate file")
    for item in files:
        if item["status"] == "renamed" or "previous_filename" in item:
            paths.add(item["previous_filename"])
    for path in paths:
        require(path and path != s["batch_file"] and path.split("/")[-1] not in
                ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md", ".mcp.json")
                and not {".agents", ".claude", ".codex"}.intersection(path.split("/"))
                and not any(
                    fnmatch.fnmatchcase(path, pattern) for pattern in protected), "reserved file")
    return any(fnmatch.fnmatchcase(path, pattern) for path in paths for pattern in high)


def reviews(e, level3, high):
    require(e["approved"] is True and e["policy_passed"] is True
            and e["owner_reserved"] is False, "approval")
    for key in ("quota", "database", "final_split"):
        require(type(e[key]) is bool, key)
    for key in ("batch_risk", "seen_risk"):
        require(e[key] in ("Lo", "Med", "Hi"), "risk")
        high |= e[key] == "Hi"
    for key in ("batch_size", "seen_size"):
        require(e[key] in ("Sm", "Md", "Lg"), "size")
    require(level3 or not high, "owner risk")
    require(isinstance(e["extras"], list), "extra reviews")
    roles = {"code", *e["extras"]}
    if level3:
        require(e["seen_size"] != "Lg", "split required")
        if e["database"]:
            require(all(e[k] is True for k in ("copy_tested", "backup", "restore_tested")),
                    "database")
        if high or e["final_split"]:
            roles.add("independent")
        if high:
            roles.add("po")
            before, tests, _ = e["body"].partition("## Tests")
            require(tests and before.count("## Hi evidence") == 1 and e["hi_verified"] is True,
                    "Hi evidence")
            lines = before.split("## Hi evidence")[1].strip().splitlines()
            require(len(lines) == 5 and all(re.fullmatch(
                rf"(?:- )?(?:\*\*)?{name}:(?:\*\*)?\s*\S.*", line)
                for name, line in zip(FIELDS, lines)), "Hi fields")
    people = {e["worker"]}
    require(isinstance(e["worker"], str) and e["worker"], "worker")
    for role in roles:
        r = e["reviews"][role]
        require(r["passed"] is True and r["readonly"] is True and
                (r["provider"] == "claude" or (e["quota"] and r["provider"] == "codex")),
                "review")
        who = r["reviewer"]
        require(isinstance(who, str) and who and who not in people, "independence")
        people.add(who)


def checks(api, head, expected):
    protection = api.get("/branches/main/protection")
    rules = protection["required_status_checks"]
    require(protection["enforce_admins"]["enabled"] is True and rules["strict"] is True,
            "strict protection")
    bypass = (protection.get("required_pull_request_reviews") or {}).get(
        "bypass_pull_request_allowances", {})
    require(not any(bypass.values()), "bypass")
    require(expected and all(name and positive(app) for name, app in expected.items()),
            "required checks")
    required = {(c["context"], c["app_id"]) for c in rules["checks"]}
    require(required == set(expected.items()), "protected checks")
    path = f"/commits/{head}"
    runs = api.get(path+"/check-runs?per_page=100&filter=latest")
    statuses = api.get(path+"/status?per_page=100")
    for result, key in [(runs, "check_runs"), (statuses, "statuses")]:
        require(len(result[key]) == result["total_count"] <= 100, "incomplete checks")
    require(all(st["state"] == "success" for st in statuses["statuses"]), "commit status")
    seen = set()
    for run in runs["check_runs"]:
        name = run["name"]
        require(run["head_sha"] == head and run["status"] == "completed"
                and run["conclusion"] in ("success", "skipped") and name not in seen, "check")
        if name in expected:
            require(run["app"]["id"] == expected[name], "check source")
        seen.add(name)
    require(expected.keys() <= seen, "missing check")


def merge(request, context, load, api, clock=time.time):
    s = load()
    uid, cwd, branch = context
    require(positive(s["uid"]) and (uid, cwd, branch) == (s["uid"], s["checkout"], "main")
            and s["designation"] and s["broker_bound"] is True, "designation")
    e = s["evidence"]
    head, number = request["head"], request["number"]
    require(positive(number) and re.fullmatch("[0-9a-f]{40}", head)
            and request == {k: e[k] for k in ("repo", "number", "head")}
            and request["repo"] == s["repo"] == api.repo
            and s["designation"] == e["designation"], "scope")
    require(all(positive(x["expires"]) and clock() < x["expires"] for x in (s, e)), "expiry")
    path = f"/pulls/{number}"
    pr = api.get(path)
    base = api.get("/branches/main")
    require(pr["number"] == number and pr["state"] == "open" and pr["draft"] is False
            and pr["mergeable"] is True and pr["mergeable_state"] == "clean"
            and pr["head"]["sha"] == head and pr["base"]["ref"] == "main"
            and all(pr[k]["repo"]["full_name"] == api.repo for k in ("base", "head"))
            and base["protected"] is True and base["commit"]["sha"] == pr["base"]["sha"] == e["base"]
            and (pr["body"] or "") == e["body"], "PR state")
    level3 = workflow(api.get("/contents/AGENTS.md?ref="+e["base"]), s)
    reviews(e, level3, file_risk(api.get(path+"/files?per_page=100"), pr, s))
    checks(api, head, s["checks"])
    require(api.get(path) == pr and api.get("/branches/main") == base, "changed PR or base")
    require(load() == s and clock() < min(e["expires"], s["expires"]), "revoked")
    merged = api.merge(number, head)["merged"]
    if type(merged) is not bool:
        raise ValueError("invalid merge result")
    require(merged, "merge refused")


class GitHub:
    def __init__(self, repo, token):
        require(re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII) and token, "configuration")
        self.repo, self.token = repo, token

    def request(self, method, path, data=None):
        conn = http.client.HTTPSConnection("api.github.com", timeout=10)
        try:
            conn.request(method, "/repos/"+self.repo+path, data, {
                "Authorization": "Bearer "+self.token, "User-Agent": "batch-merge-guard",
                "Content-Type": "application/json", "Accept": "application/vnd.github+json"})
            response = conn.getresponse()
            if method == "PUT":
                if response.status in (405, 409):
                    raise Denied("merge refused")
                if response.status != 200 or response.getheader("Link"):
                    raise OSError("unknown merge outcome")
            else:
                require(response.status == 200 and not response.getheader("Link"), "GitHub response")
            return json.loads(response.read())
        finally:
            conn.close()

    def get(self, path):
        return self.request("GET", path)

    def merge(self, number, head):
        return self.request("PUT", f"/pulls/{number}/merge",
                            json.dumps({"sha": head, "merge_method": "merge"}))


def serve(sock):
    def load():
        return json.loads((ROOT / "state.json").read_text())

    sock.settimeout(5)
    try:
        s = load()
        context = identity(sock, s)
        raw = sock.makefile("rb").readline(1025)
        require(len(raw) <= 1024 and raw.endswith(b"\n"), "request")
        api = GitHub(s["repo"], (ROOT / "token").read_text().strip())

        def current():
            require(load() == s and identity(sock, s) == context, "designation changed")
            return s

        merge(json.loads(raw), context, current, api)
        result = "merged"
    except Denied as exc:
        result = "blocked: "+str(exc)
    except Exception:
        result = "unconfirmed: ask Filipe to check state before retrying"
    sock.sendall((result+"\n").encode())


if __name__ == "__main__":
    with socket.socket(fileno=0) as connection:
        serve(connection)
