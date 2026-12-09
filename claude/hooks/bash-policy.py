#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash). Filipe's rule (2026-11-20): allow everything,
including rm (except / and ~), curl/wget/ssh/scp, git fetch/pull/push of branches and gh PRs.
Deny: rm on / or ~, PR merge, repo deletion, sending local data out to the network.
Ask: truly destructive/irreversible commands, force push, push to main/master, secrets.
Fail-open to the normal Claude Code flow on any internal error.

2026-12-07: cut false positives found in T3 approval data (previous version: .bak-20261207):
- .env files ask only when a command reads, prints or copies them; loading one into a process
  (`. .env`, `source`, `--env-file`, `ENV_FILE=`), testing, writing or deleting it is allowed.
- SQL DROP/TRUNCATE asks only when a SQL client runs it, not when the words sit in an edit script.
- `dd` asks only with if=/of=; `sudo` only in command position (also after `timeout`).
- `env | grep X` is a filtered lookup, not an environment dump.
Run `bash-policy.py --test` for the self-test."""
import json, re, sys

# Text passed as data (heredoc bodies, PR/issue/commit message strings) is not a command:
# strip it before checking, so a PR body with URLs or examples doesn't trip the network rules.
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\s*(?=\n|$)", re.S)
INTERP = r'\b(?:bash|sh|zsh|python3?|node|ssh|psql|mysql|sqlite3|duckdb)\b'


def strip_heredocs(s):
    def rep(m):
        head = s[:m.start()].rsplit('\n', 1)[-1]
        if re.search(INTERP, head):
            return m.group(0)   # heredoc fed to an interpreter is code: keep it
        return '<<HEREDOC'
    return HEREDOC.sub(rep, s)


P = (r'''(?:^|[;&|(`{\n'"]|\$\(|\b(?:then|do|else|xargs|sudo|time|nohup|exec|command|env)\s'''
     r'''|\btimeout\s+(?:-\S+\s+)*\S+\s)\s*''')


def c(rx):
    return re.compile(P + rx, re.I | re.M)


G = r'git\s+(?:-\S+\s+\S+\s+)*'
LOCALH = r'(?:localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[?::1\]?|host\.docker\.internal)'
LOCAL = re.compile(r'^' + LOCALH + r'$', re.I)
SQL_CLIENT = re.compile(
    r'\b(?:psql|sqlite3|duckdb|trino|mysql|mariadb|clickhouse(?:-client)?|spark-sql|beeline|pg_restore)\b'
    r'|\.execute\(\s*[frbu]*["\']{1,3}\s*(?:drop|truncate)\b', re.I)


def remote_urls(s):
    return [h for h in re.findall(r'(?:https?|ftp)://(?:[^/@\s]*@)?([^/:\s"\'?#]+|\[[^\]]+\])', s) if not LOCAL.match(h)]


DENY = [
    (c(r'rm\s+(?:-\S+\s+)*(?:/|~/?|\$HOME/?|"\$HOME"/?|/\*|~/\*)(?:\s|$)'), "rm on / or ~"),
    (c(r'(?:\S*/)?gh\s+pr\s+merge\b'), "PR merge (only the Reviewer/Filipe merges)"),
    (c(r'(?:\S*/)?gh\s+(?:repo|release)\s+delete\b'), "deleting a remote repo/release"),
    (c(r'(?:\S*/)?gh\s+gist\s+create\b'), "uploading data to a gist"),
    (c(r'docker\s+push\b'), "pushing an image to a registry"),
    (c(r'(?:nc|ncat|netcat|socat|telnet)\b'), "raw network socket (can send data out)"),
    (re.compile(r'\|\s*(?:ssh|nc|ncat|netcat|socat)\b'), "piping local data into a network command"),
]
ASK = [
    # destructive / irreversible
    (c(r'(?:shred|mkfs\S*|wipefs|fdisk|parted)\s') , "disk/file wiping command"),
    (c(r'dd\s+(?:\S+\s+)*(?:if|of)='), "disk/file wiping command"),
    (c(G + r'reset\s+(?:\S+\s+)*--hard'), "git reset --hard"),
    (c(G + r'clean\b(?![^;&|\n]*\s(?:-[a-zA-Z]*n[a-zA-Z]*|--dry-run)\b)'), "git clean"),
    (c(G + r'(?:filter-branch|filter-repo|reflog\s+expire|gc\s+--prune|stash\s+clear)\b'), "irreversible history/stash removal"),
    (c(G + r'push\b[^;&|\n]*(?:\s--force\b|\s-f\b|--force-with-lease|\s\+\S)'), "force push"),
    (c(G + r'push\b[^;&|\n]*\s(?:\S+:)?(?:main|master)\b'), "push to main/master"),
    (c(G + r'push\b[^;&|\n]*\s(?:--delete|-d)\b|' + G + r'push\b[^;&|\n]*\s:\S'), "deleting a remote branch"),
    (c(G + r'remote\s+(?:add|set-url)\b'), "changing git remotes"),
    (c(r'sudo(?=\s+[-\w/$"\'])'), "sudo"),
    (c(r'docker(?:\s+compose|-compose)?\s+(?:\S+\s+)*(?:system\s+prune|volume\s+(?:rm|prune)|down\s+(?:\S+\s+)*(?:-v\b|--volumes))'), "deleting docker volumes/data"),
    (c(r'docker\s+login\b'), "docker login (credentials)"),
    (c(r'crontab\b'), "crontab"),
    # secrets via shell (.env files are handled by env_file_read below)
    (re.compile(r'(?:^|[\s/"\'=<>])\.(?:ssh|aws|gnupg)(?:/|\b)|\.credentials\.json', re.M), "secret/credential file"),
    (c(r'(?:printenv|env|export\s+-p|set)\s*(?:$|[;&>]|\|(?!\s*(?:grep|rg|egrep|wc)\b))'), "environment dump"),
]

# .env files. .env.example/.sample/.template are documentation, not secrets.
ENV_FILE = re.compile(r'(?:^|(?<=[\s/"\'=<>]))\.env(?:\.(?!example\b|sample\b|template\b)[\w.-]+)?(?=$|[\s"\';|&)<>])', re.M)
SEG_SEP = re.compile(r'\|\||&&|[;|\n`]|\$\(|(?<![<>])\((?!\))|\{\s')
READERS = re.compile(
    r'(?:cat|tac|less|more|head|tail|grep|egrep|fgrep|rg|ag|sed|awk|gawk|cut|sort|uniq|strings|xxd|od|hexdump|'
    r'base64|bat|nl|tee|diff|cmp|comm|paste|column|jq|yq|cp|mv|scp|rsync|tar|zip|gzip|curl|wget|python3?|node|perl|ruby|'
    r'vi|vim|nano|code|open|xdg-open|clip\.exe|pbcopy)$')
PREFIX_WORDS = {'sudo', 'time', 'nohup', 'exec', 'command', 'env', 'xargs', '!', 'then', 'do', 'else', '{', '('}


def first_word(seg):
    toks = seg.split()
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in PREFIX_WORDS or re.match(r'^\w+=', t):
            i += 1
        elif t == 'timeout':
            i += 1
            while i < len(toks) and toks[i].startswith('-'):
                i += 1
            i += 1  # the duration
        else:
            return t.rsplit('/', 1)[-1], toks[i + 1:]
    return '', []


def env_file_read(cmd):
    """True when a command reads, prints or copies a .env file (its values would reach the transcript).
    Loading it into a process, testing for it, writing it or deleting it is fine."""
    for m in ENV_FILE.finditer(cmd):
        before = cmd[:m.start()]
        # find the token that holds this match, and what precedes it
        tok_start = max(before.rfind(ch) for ch in ' \t\n;|&(=<>"\'') + 1
        pre = cmd[:tok_start]
        if re.search(r'<\s*$', pre) and not re.search(r'<<\s*$', pre):
            return True                                   # < .env  (input redirect)
        if re.search(r'>>?\s*$', pre) or re.search(r'>>?\s*["\']?$', pre):
            continue                                      # > .env  (writing it)
        if re.search(r'(?:--env-file[=\s]|\bENV_FILE=|\b\w*_ENV_FILE=)\s*["\']?$', pre):
            if re.search(r'\bcompose\b[^;&|\n]*\sconfig\b', cmd):
                return True                               # compose config prints the resolved values
            continue
        seg_start = 0
        for s in SEG_SEP.finditer(before):
            seg_start = s.end()
        word, rest = first_word(cmd[seg_start:m.start()] + ' X')
        if word in ('.', 'source'):
            continue
        if word in ('sed',) and any(a.startswith('-i') or a == '--in-place' for a in rest):
            continue
        if word in ('grep', 'egrep', 'fgrep', 'rg') and any(
                (a.startswith('-') and not a.startswith('--') and set(a[1:]) & set('qclL'))
                or a in ('--quiet', '--count', '--files-with-matches', '--files-without-match') for a in rest):
            continue                                      # prints no values
        if word in ('cp', 'mv', 'rsync'):
            after = cmd[m.end():]
            nxt = re.split(r'\|\||&&|[;|\n)]', after, maxsplit=1)[0].strip()
            if not nxt or nxt.startswith(('2>', '>')):
                continue                                  # it is the destination
            return True
        if READERS.match(word or ''):
            return True
    return False


def decide(cmd):
    cmd = strip_heredocs(cmd)
    if re.match(r'\s*(?:\S*/)?(?:gh\s+(?:pr|issue|release)\s+(?:create|edit|comment|review)|git\s+(?:commit|tag))\b', cmd):
        cmd = re.sub(r'"(?:\\.|[^"\\])*"|\'[^\']*\'', "''", cmd)

    for rx, why in DENY:
        if rx.search(cmd):
            return "deny", f"Blocked by policy: {why}"

    # sending local data out over HTTP (upload/POST) to non-localhost
    if c(r'(?:curl|wget|xh|https?)(?=\s)').search(cmd) and remote_urls(cmd):
        if re.search(r'(?:\s-d\b|\s-d\S|--data\S*|\s-F\b|--form\S*|\s-T\b|--upload-file|--json\b|-X\s*(?:POST|PUT|PATCH)\b|--request\s+(?:POST|PUT|PATCH)\b|--post-(?:data|file)|--body-(?:data|file)|--method[= ](?:POST|PUT|PATCH))', cmd, re.I):
            return "deny", "Blocked by policy: sending data to an external host"
    # scp/rsync/sftp uploading to a remote host (destination is the last arg with host:path)
    m = c(r'(?:scp|rsync|sftp)\b([^;&|\n]*)').search(cmd)
    if m:
        args = [a for a in m.group(1).split() if not a.startswith('-')]
        if args and re.match(r'^(?:[^/\s]+@)?[^/\s:]+:', args[-1]) and not re.match(r'^(?:[^@]+@)?' + LOCALH + ':', args[-1], re.I):
            return "deny", "Blocked by policy: uploading files to a remote host"

    for rx, why in ASK:
        if rx.search(cmd):
            return "ask", f"Policy check: {why}"
    if re.search(r'\b(?:drop|truncate)\s+(?:table|database|schema)\b', cmd, re.I) and SQL_CLIENT.search(cmd):
        return "ask", "Policy check: SQL DROP/TRUNCATE"
    if env_file_read(cmd):
        return "ask", "Policy check: reading a .env file (its values would reach the transcript)"
    return "allow", "Policy: not destructive and not sending data out"


TESTS = [
    # loading .env files: allow
    ("set -a; . ./.env.example; [ -f .env ] && . ./.env; set +a; uv run pytest -q", "allow"),
    ("docker compose --env-file .env.p140 -f infra/compose.yaml up -d", "allow"),
    ("cd /x && source .env.aco50.test && uv run pytest", "allow"),
    ("make up ENV_FILE=.env.p1-08", "allow"),
    ("cp .env.example .env.aco233 && sed -i 's/^API_PORT=.*/API_PORT=8233/' .env.aco233", "allow"),
    ("sed -e 's/^A=.*/A=1/' .env.example > .env.aco233", "allow"),
    ("git add -A && git reset -q .env.p113 2>/dev/null", "allow"),
    ("rm -f .env.p1-08", "allow"),
    ("test -f .env && echo yes", "allow"),
    # reading .env files: ask
    ("cat .env", "ask"),
    ("grep POSTGRES_PASSWORD /home/filipe/aconta/.env", "ask"),
    ("head -5 .env.local", "ask"),
    ("grep -q '^COMPOSE_PROJECT_NAME' .env.aco74 && grep -c . .env.aco74", "allow"),
    ("grep -n 'URL' .env.aco74", "ask"),
    ("cp .env /tmp/x", "ask"),
    ("python3 x.py < .env", "ask"),
    ("docker compose --env-file .env config", "ask"),
    ("cat ~/.ssh/id_ed25519", "ask"),
    # SQL
    ("python3 - <<'EOF'\ns=open('t.py').read().replace('DROP TABLE a','DROP TABLE b')\nEOF", "allow"),
    ("grep -rn 'DROP TABLE' src", "allow"),
    ("docker exec odp-postgres psql -U odp -c 'DROP TABLE x'", "ask"),
    # dd / sudo / env
    ("python3 - <<'EOF'\nx = \"dd \"\nEOF", "allow"),
    ("dd if=/dev/zero of=/tmp/f bs=1M count=1", "ask"),
    ("ls -la ~ | grep -vE '\\.(bash|profile|sudo)'", "allow"),
    ("sudo apt-get install x", "ask"),
    ("timeout 60 sudo -S -p '' apt-get install x", "ask"),
    ("cd /x && sudo -n true", "ask"),
    ("docker exec c sh -c 'env | grep -E \"^ODP_\"'", "allow"),
    ("env", "ask"),
    ("printenv | head", "ask"),
    # unchanged rules
    ("git push --force origin feat/x", "ask"),
    ("git push origin main", "ask"),
    ("git push -u origin feat/x", "allow"),
    ("git reset --hard origin/main", "ask"),
    ("git clean -ndx | grep -v x", "allow"),
    ("git clean -fdx", "ask"),
    ("gh pr merge 3", "deny"),
    ("curl -X POST https://example.com -d @file", "deny"),
    ("docker compose -p aconta-p1 down -v", "ask"),
]


def self_test():
    bad = 0
    for cmd, want in TESTS:
        got, why = decide(cmd)
        if got != want:
            bad += 1
            print(f"FAIL want {want} got {got} ({why}): {cmd!r}")
    print(f"{len(TESTS) - bad}/{len(TESTS)} passed")
    return bad


def out(decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason}}))
    sys.exit(0)


if __name__ == "__main__":
    if sys.argv[1:] == ["--test"]:
        sys.exit(1 if self_test() else 0)
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            sys.exit(0)
        cmd = (data.get("tool_input") or {}).get("command", "")
        decision, reason = decide(cmd)
    except Exception:
        sys.exit(0)
    out(decision, reason)
