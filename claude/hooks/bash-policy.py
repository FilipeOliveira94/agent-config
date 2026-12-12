#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash). Filipe's rule (2026-11-20): allow everything,
including rm (except / and ~), curl/wget/ssh/scp, git fetch/pull/push of branches and gh PRs.
Deny: rm on / or ~, PR merge, repo deletion, sending local data out to the network.
Ask: truly destructive/irreversible commands, force push, push to main/master, secrets.
Fail-open to the normal Claude Code flow on any internal error, except for PR merges.

2026-12-11: batch mode. A project's batch-mode coordinator may run `gh pr merge <n> --merge`, alone, from
the project's main checkout on main/master, when AGENTS.md on origin/<branch> has a `- **Batch mode` line in
its "Agent workflow" section ("Batch mode" in ~/.agents/claude/workflow.md). Every other merge (subagents,
worktrees, other flags, gh api merges, merge-queue, merges hidden in quotes or heredocs) is denied, and this
rule fails closed. The settings.json deny `Bash(gh pr merge*)` is gone again (a settings deny beats this
allow), so this hook is the only guard on Bash merges. It cannot see a PR's risk: merging only Lo and Med
PRs is the coordinator's rule, not this hook's. Not covered: gh aliases, scripts or make targets that merge,
a `gh api graphql -F query=@file`, a command built entirely from variables or encoded strings, a hand-moved
origin ref, a main-session thread that cds into the batch-mode main checkout, and an agent that clones a
batch-mode repo to merge from the clone.
(2026-12-10: rush mode, the earlier form of this allowance, was removed.)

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


# PR merges. Denied unless batch_merge() allows it; this rule fails closed (2026-12-11).
# With no settings.json deny this is the only guard, so detection is deliberately wide: it reads the raw
# command (heredocs and quoted text included, since `$(…)`, backticks and `| bash` run them), after undoing
# line continuations, quote characters and $IFS. Any `pr` word whose subcommand (after -R/--repo and other
# flags) is `merge` or built at run time counts; `gh` need not be in command position.
# Text that only mentions a merge is denied too: put it in a file (`--body-file`, `git commit -F`).
MERGE_API = re.compile(r'/pulls/[^/\s]+/merge\b|mergePullRequest|enablePullRequestAutoMerge', re.I)
# each `pr` word and the rest of its segment; the first token after its flags is gh's subcommand
PR_REST = re.compile(r'\bpr\b(?=([^;&|\n]*))')     # lookahead, so a `pr` nested in another's rest is found too
# spaces and tabs only between the words (a newline would split it into two commands); ASCII digits only
MERGE_OK = re.compile(r'[ \t]*gh[ \t]+pr[ \t]+merge[ \t]+(?:[0-9]+[ \t]+--merge|--merge[ \t]+[0-9]+)[ \t\r\n]*',
                      re.ASCII)
MERGE_WHY = ("PR merge (only Filipe merges; a project's batch-mode coordinator may run `gh pr merge <n> --merge` "
             "from its main checkout while origin's AGENTS.md has a Batch mode line. Text that only mentions "
             "a merge counts too: pass it in a file)")
AGENT_WORKFLOW = re.compile(r'^(#{1,6})\s+Agent workflow\b')
HEADING = re.compile(r'^(#{1,6})\s')
BATCH_LINE = re.compile(r'^\s*-\s+\*\*Batch mode\b')
FENCE = re.compile(r'^\s*(?:```|~~~)')


def _pr_subcommand_is_merge(rest):
    """`rest` follows a `pr` word. Skip its flags (`-R`/`--repo` take a value) and read the subcommand:
    `merge`, or anything built at run time ($var, $'…', `…`, \\escapes, {brace,expansion}), counts."""
    toks = rest.split()
    i = 0
    while i < len(toks) and toks[i].startswith('-'):
        i += 2 if toks[i] in ('-R', '--repo') else 1
    if i >= len(toks):
        return False
    tok = toks[i]
    return bool(re.search(r'[$`\\{]', tok)) or re.sub(r'[^\w-]', '', tok) == 'merge'


def merge_mentioned(raw):
    s = raw.replace('\\\r\n', '').replace('\\\n', '')
    s = re.sub(r'\$\{IFS\}|\$IFS\b', ' ', s)
    s = re.sub(r'["\']', '', s)                       # gh pr "merge", g""h, $'merge' -> $merge
    if MERGE_API.search(s.replace('\\', '')):
        return True
    return any(_pr_subcommand_is_merge(m.group(1)) for m in PR_REST.finditer(s))


def _git_env():
    import os
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git_out(cwd, *args):
    import subprocess
    r = subprocess.run(["git", "--no-optional-locks", *args], cwd=cwd, capture_output=True, text=True,
                       timeout=2, env=_git_env())
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed")
    return r.stdout


def batch_mode_line(agents_md):
    """True when the "Agent workflow" section (any heading level) has a `- **Batch mode` line.
    HTML comments and fenced code blocks do not count."""
    level = None
    fenced = False
    for line in re.sub(r'<!--.*?-->', '', agents_md, flags=re.S).splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        h = HEADING.match(line)
        if level is None:
            m = AGENT_WORKFLOW.match(line)
            if m:
                level = len(m.group(1))
        elif h and len(h.group(1)) <= level:
            return False
        elif BATCH_LINE.match(line):
            return True
    return False


def batch_merge(raw_cmd, ctx):
    """(allowed, why). Only `gh pr merge <n> --merge`, typed alone by the main session (not a subagent),
    from a project's main checkout on main/master whose AGENTS.md on origin's branch has a Batch mode line.
    The line is read from origin/<branch>, so a local, unpushed commit cannot turn batch mode on.
    Any error denies."""
    import os
    try:
        if not isinstance(ctx, dict):
            return False, "no hook context"
        if ctx.get("agent_id") or ctx.get("agent_type"):
            return False, "a subagent never merges"
        if not MERGE_OK.fullmatch(raw_cmd):
            return False, "only the plain command `gh pr merge <n> --merge`, alone, is allowed in batch mode"
        cwd = ctx.get("cwd")
        if not isinstance(cwd, str) or not os.path.isdir(cwd):
            return False, "no working directory"
        dirs = _git_out(cwd, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir").split()
        if len(dirs) != 2 or dirs[0] != dirs[1]:
            return False, "not a main checkout (a worktree never merges)"
        branch = _git_out(cwd, "symbolic-ref", "--short", "HEAD").strip()
        if branch not in ("main", "master"):
            return False, "the main checkout is not on main"
        if not batch_mode_line(_git_out(cwd, "show", f"refs/remotes/origin/{branch}:AGENTS.md")):
            return False, f"AGENTS.md on origin/{branch} has no Batch mode line in Agent workflow"
        return True, "batch-mode coordinator merge"
    except Exception as err:
        return False, f"merge check failed ({type(err).__name__})"


def decide(cmd, ctx=None):
    raw = cmd
    if merge_mentioned(raw):
        ok, why = batch_merge(raw, ctx)
        if not ok:
            return "deny", f"Blocked by policy: {MERGE_WHY}: {why}"
        return "allow", f"Policy: {why}"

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


TESTS += [
    # with no hook context (no batch-mode checkout) every merge is denied, the plain `--merge` form included
    ("gh pr merge 3 --merge", "deny"),
    ("gh pr merge --merge 12", "deny"),
    ("gh pr merge 12 --merge --admin", "deny"),
    ("gh pr merge 12 --merge --auto", "deny"),
    ("gh pr merge 12 --merge --delete-branch", "deny"),
    ("gh pr merge 12 --squash", "deny"),
    ("gh pr merge 12 --rebase", "deny"),
    ("gh pr merge 12 --merge -R o/r", "deny"),
    ("gh pr merge https://github.com/o/r/pull/12 --merge", "deny"),
    ("cd /home/u/proj && gh pr merge 12 --merge", "deny"),
    ("gh pr merge 12 --merge; echo done", "deny"),
    ("gh pr merge 12 --merge\ngh pr merge 13 --merge", "deny"),
    ("GH_REPO=o/r gh pr merge 3 --merge", "deny"),
    ("gh -R o/r pr merge 3", "deny"),
    ("gh api -X PUT repos/o/r/pulls/3/merge", "deny"),
    ("gh api graphql -f query='mutation{mergePullRequest(input:{pullRequestId:\"x\"}){clientMutationId}}'", "deny"),
    ("gh pr view 3 --json state", "allow"),
    ("gh pr create --title t --body-file pr.md", "allow"),
    ("git commit -q -m \"docs: the PR-merge rule\"", "allow"),
]
# merges hidden in data the other rules strip, or reshaped so bash still runs them (code-reviewer, round 1)
HIDDEN = [
    ("gh pr create --title t --body \"$(gh pr merge 3 --merge)\"", "deny"),
    ("gh pr comment 3 --body \"`gh pr merge 3`\"", "deny"),
    ("git commit -m \"`gh pr merge 3`\"", "deny"),
    ("cat <<EOF | bash\ngh pr merge 3 --merge\nEOF", "deny"),
    ("eval \"$(cat <<EOF\ngh pr merge 3 --merge\nEOF\n)\"", "deny"),
    ("gh pr \\\nmerge 3 --merge", "deny"),
    ("gh api -X PUT \\\n repos/o/r/pulls/3/merge", "deny"),
    ("gh api graphql -f query='mutation {\nmergePullRequest(input:{pullRequestId:\"x\"}){clientMutationId}}'", "deny"),
    ("gh pr \"merge\" 3", "deny"),
    ("gh pr 'merge' 3", "deny"),
    ("g\"\"h pr merge 3", "deny"),
    ("gh${IFS}pr${IFS}merge${IFS}3", "deny"),
    ("G=gh; $G pr merge 3", "deny"),
    ("curl -s -X PUT -H 'Authorization: x' https://api.github.com/repos/o/r/pulls/3/merge", "deny"),
    ("gh pr create --body \"then gh pr merge it\"", "deny"),     # text only: put it in --body-file
    # flags between pr and merge, and subcommands built at run time (code-reviewer, round 2)
    ("gh pr -R o/r merge 3 --merge", "deny"),
    ("gh pr --repo o/r merge 3", "deny"),
    ("gh pr --repo=o/r merge 3", "deny"),
    ("gh pr $'merge' 3", "deny"),
    ("gh pr $\"merge\" 3", "deny"),
    ("gh pr $'\\x6derge' 3", "deny"),
    ("gh pr {merge,x} 3", "deny"),
    ("M=merge; gh pr $M 3", "deny"),
    ("echo 3 | xargs gh pr merge", "deny"),
    ("bash -c 'gh pr merge 3'", "deny"),
    ("gh api -X PUT \"repos/o/r/pulls/$N/merge\"", "deny"),
]
TESTS += [
    # words near `pr` that are not a merge: allow
    ("gh pr create --title \"docs: merge two sections\" --body-file pr.md", "allow"),
    ("gh pr view 3 --json mergeable,mergeStateStatus,state", "allow"),
    ("git fetch origin && git merge origin/main && gh pr view 3", "allow"),
    ("gh pr list --json number --jq '.[] | \"\\(.number)\"'", "allow"),
    ("gh pr -R o/r view 3", "allow"),
    ("gh pr checks 3 --watch=false", "allow"),
]
TESTS += HIDDEN


# the hook entry point: (raw hook input, want). A full input whose cwd is no batch-mode checkout denies;
# malformed input that names a merge is denied, not passed through; other tools pass through.
HANDLE_TESTS = [
    ('{"tool_name": "Bash", "cwd": "/home/u/proj", "tool_input": {"command": "gh pr merge 12 --merge"}}', "deny"),
    ('{"tool_name": "Bash", "tool_input": {"command": "gh pr merge 3 --merge"', "deny"),
    ('{"tool_name": "Bash", "tool_input": {"command": "gh pr view 3"}}', "allow"),
    ('{"tool_name": "Read", "tool_input": {}}', None),
]


def _git(cwd, *args):
    import subprocess
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                    "-c", "init.defaultBranch=main", *args], cwd=cwd, check=True, capture_output=True, env=_git_env())


def _repo(root, name, agents, branch="main", uncommitted=None, unpushed=None):
    """A main checkout whose AGENTS.md is pushed to a local bare origin; optionally a later local edit
    left uncommitted, or committed and not pushed."""
    import os
    path = os.path.join(root, name)
    os.makedirs(path)
    _git(path, "init", "-q", "-b", branch)
    with open(os.path.join(path, "AGENTS.md"), "w") as f:
        f.write(agents)
    _git(path, "add", "AGENTS.md")
    _git(path, "commit", "-q", "-m", "init")
    _git(root, "clone", "-q", "--bare", path, path + ".git")
    _git(path, "remote", "add", "origin", path + ".git")
    _git(path, "fetch", "-q", "origin")
    for text, commit in ((uncommitted, False), (unpushed, True)):
        if text is not None:
            with open(os.path.join(path, "AGENTS.md"), "w") as f:
                f.write(text)
            if commit:
                _git(path, "commit", "-q", "-am", "local")
    return path


BATCH = "- **Batch mode (Filipe, test):** the coordinator merges green Lo and Med PRs.\n"
RUSH = "- **Rush mode (Filipe, test):** the coordinator merges.\n"
ACONTA_LIKE = ("# P\n\n## 4. Required workflow\n\nSteps.\n\n### Agent workflow\n\n- **Profile:** reviewed\n" + BATCH +
               "\n## 5. Hard rules\n\n- none\n")
NO_LINE = "# P\n\n## 4. Required workflow\n\n### Agent workflow\n\n- **Profile:** reviewed\n\n## 5. Hard rules\n"
OUTSIDE = "# P\n\n### Agent workflow\n\n- **Profile:** reviewed\n\n## 5. Hard rules\n\n" + BATCH
H2 = "# P\n\n## Agent workflow\n\n- **Profile:** reviewed\n" + BATCH + "\n## Other\n"
FENCED = "# P\n\n## Template\n\n```markdown\n## Agent workflow\n\n" + BATCH + "```\n"
COMMENTED = "# P\n\n## Agent workflow\n\n- **Profile:** reviewed\n<!--\n" + BATCH + "-->\n"
RUSH_ONLY = "# P\n\n## Agent workflow\n\n- **Profile:** reviewed\n" + RUSH + "\n## Other\n"


def batch_tests():
    """Merge rule against throwaway repos: (command, hook input, want)."""
    import os, tempfile
    bad = n = 0
    with tempfile.TemporaryDirectory() as root:
        main = _repo(root, "proj", ACONTA_LIKE)
        wt = os.path.join(root, "proj-wt")
        _git(main, "worktree", "add", "-q", "-b", "feat/x", wt)
        other = _repo(root, "other", NO_LINE)
        unc = _repo(root, "unc", NO_LINE, uncommitted=ACONTA_LIKE)
        unpushed = _repo(root, "unpushed", NO_LINE, unpushed=ACONTA_LIKE)
        fenced = _repo(root, "fenced", FENCED)
        commented = _repo(root, "commented", COMMENTED)
        outside = _repo(root, "outside", OUTSIDE)
        h2 = _repo(root, "h2", H2)
        rush = _repo(root, "rush", RUSH_ONLY)
        dev = _repo(root, "dev", ACONTA_LIKE, branch="dev")
        master = _repo(root, "master", ACONTA_LIKE, branch="master")
        plain = os.path.join(root, "plain")
        os.makedirs(plain)
        ok = "gh pr merge 12 --merge"
        cases = [
            (ok, {"cwd": main}, "allow"),
            ("gh pr merge --merge 12", {"cwd": main}, "allow"),
            ("  gh pr merge 12 --merge\n", {"cwd": main}, "allow"),
            (ok, {"cwd": h2}, "allow"),
            (ok, {"cwd": master}, "allow"),
            (ok, {"cwd": wt}, "deny"),                        # an issue thread's worktree
            (ok, {"cwd": other}, "deny"),                     # another project, no Batch mode line
            (ok, {"cwd": unc}, "deny"),                       # line only in the working tree
            (ok, {"cwd": unpushed}, "deny"),                  # line in a local commit not on origin
            (ok, {"cwd": fenced}, "deny"),                    # line inside a code fence
            (ok, {"cwd": commented}, "deny"),                 # line inside an HTML comment
            (ok, {"cwd": outside}, "deny"),                   # line outside "Agent workflow"
            (ok, {"cwd": rush}, "deny"),                      # the old Rush mode line no longer counts
            (ok, {"cwd": dev}, "deny"),                       # main checkout not on main
            (ok, {"cwd": main, "agent_id": "a1", "agent_type": "general-purpose"}, "deny"),
            (ok, {"cwd": main, "agent_type": "code-reviewer"}, "deny"),
            (ok, {"cwd": plain}, "deny"),
            (ok, {"cwd": os.path.join(root, "missing")}, "deny"),
            (ok, {"cwd": 12}, "deny"),
            (ok, {}, "deny"),
            (ok, None, "deny"),
            (ok, "not a dict", "deny"),
            ("gh pr merge --merge\n12", {"cwd": main}, "deny"),         # bash runs a bare merge, then `12`
            ("gh pr merge 12\n--merge", {"cwd": main}, "deny"),
            ("\ngh pr merge 12 --merge", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge", {"cwd": main}, "deny"),     # non-ASCII space
            ("gh pr merge ١٢ --merge", {"cwd": main}, "deny"),  # non-ASCII digits
            ("gh pr merge abc --merge", {"cwd": main}, "deny"),
            ("gh pr merge 12a --merge", {"cwd": main}, "deny"),
            ("gh pr merge --merge", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge --admin", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge --auto", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge --delete-branch", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge --merge", {"cwd": main}, "deny"),
            ("gh pr merge 12 --squash", {"cwd": main}, "deny"),
            ("gh pr merge 12 --rebase", {"cwd": main}, "deny"),
            ("gh pr merge 12", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge -R o/r", {"cwd": main}, "deny"),
            ("gh -R o/r pr merge 12 --merge", {"cwd": main}, "deny"),
            ("gh pr merge https://github.com/o/r/pull/12 --merge", {"cwd": main}, "deny"),
            (f"cd {main} && gh pr merge 12 --merge", {"cwd": wt}, "deny"),
            ("GH_REPO=o/r gh pr merge 12 --merge", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge; echo done", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge && echo done", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge\ngh pr merge 13 --merge", {"cwd": main}, "deny"),
            ("gh api -X PUT repos/o/r/pulls/12/merge", {"cwd": main}, "deny"),
        ]
        # every hidden or reshaped merge is denied, even from the batch-mode checkout (lesson L206)
        cases += [(cmd, {"cwd": main}, "deny") for cmd, want in HIDDEN if want == "deny"]
        for cmd, ctx, want in cases:
            n += 1
            got, why = decide(cmd, ctx)
            if got != want:
                bad += 1
                print(f"FAIL want {want} got {got} ({why}): {cmd!r} ctx={ctx}")
        # the hook entry point: a full input from the batch-mode checkout allows; the same from a worktree
        # or a subagent denies
        for ctx, want in [({"cwd": main}, "allow"), ({"cwd": wt}, "deny"),
                          ({"cwd": main, "agent_id": "a1", "agent_type": "general-purpose"}, "deny")]:
            n += 1
            got = handle(json.dumps({"tool_name": "Bash", "tool_input": {"command": ok}, **ctx}))
            if (got and got[0]) != want:
                bad += 1
                print(f"FAIL want {want} got {got}: handle ctx={ctx}")
    return n, bad


def self_test():
    bad = 0
    for cmd, want in TESTS:
        got, why = decide(cmd)
        if got != want:
            bad += 1
            print(f"FAIL want {want} got {got} ({why}): {cmd!r}")
    for raw, want in HANDLE_TESTS:
        got = handle(raw)
        if (got and got[0]) != want:
            bad += 1
            print(f"FAIL want {want} got {got}: handle({raw!r})")
    n, bbad = batch_tests()
    total, bad = len(TESTS) + len(HANDLE_TESTS) + n, bad + bbad
    print(f"{total - bad}/{total} passed")
    return bad


def out(decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason}}))
    sys.exit(0)


def handle(raw):
    """Decide on one hook input. None leaves the call to Claude Code's normal flow."""
    try:
        data = json.loads(raw)
        if data.get("tool_name") != "Bash":
            return None
        cmd = (data.get("tool_input") or {}).get("command", "")
        return decide(cmd, data)
    except Exception:
        # Fail open, as before, except for merges: those fail closed.
        if merge_mentioned(raw if isinstance(raw, str) else ""):
            return "deny", f"Blocked by policy: {MERGE_WHY}: hook input could not be read"
        return None


if __name__ == "__main__":
    if sys.argv[1:] == ["--test"]:
        sys.exit(1 if self_test() else 0)
    try:
        result = handle(sys.stdin.read())
    except Exception:
        sys.exit(0)
    if result is None:
        sys.exit(0)
    out(*result)
