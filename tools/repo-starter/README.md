# repo-starter

Creates a new project repo with the agent workflow and the epics framework in place: agent rules, risk file, checks, templates, labels, milestones, epics and first issues. It does not change repos that already exist.

```bash
python3 tools/repo-starter/repo_starter.py risk answers.toml                    # the Hi list and its approval code
python3 tools/repo-starter/repo_starter.py new answers.toml --dir ~/code/name   # write the files locally
python3 tools/repo-starter/repo_starter.py publish answers.toml --dir ~/code/name        # list what GitHub would get
python3 tools/repo-starter/repo_starter.py publish answers.toml --dir ~/code/name --yes  # create it
```

`example.toml` shows every key. Keep real answers files outside this repo: it is public, and a private project's issues are not.

## The Hi list comes first

Filipe agrees what is Hi risk before any file is written.

1. Read the project's brief and draft the Hi areas: what could go wrong, why nobody would notice, and which files it lives in. `agent-ci` and `secrets` are always there.
2. Ask him up to five questions, each with a suggested answer: what is costly or impossible to undo; what could be wrong for weeks unnoticed; whose data, money, health or legal position it touches; what reaches real users or other repos on merge; what every release card should show him.
3. Revise the list and show real examples of Hi, Med and Lo changes until they look right to him.
4. Run `risk` and set `approved` and `code`. Only his yes sets them, and it covers `[batch]` too, which turns on level 3. An edited list has another code, and `new` and `publish` refuse it.

A file no rule covers is Med. Labelling pull requests from `risk.yml` is not part of this tool.

## What it promises

- `new` writes only into an empty folder. A second run changes nothing.
- `publish` writes nothing without `--yes`. A run that stops halfway can be repeated: it adds only what is missing.
- Once the first commit is on `main`, a repeat does one thing: it protects `main` when a stopped run had not. It never changes a protection that exists, or any later work.
- A repo it did not start, one with the other visibility, and a folder that differs from the answers are refused.
- Files and issue text are scanned for secrets first, by `tools/check_repo.py`'s patterns and by `gitleaks` too when it is installed. A finding names the file and line, never the value.

`publish --yes` pushes the first commit to `main`. That is the only push to `main` an agent may cause, and only after Filipe's yes to the preview. `bash-policy.py` does not see it, because the push runs inside the script.

## Checks in the new repo

One job, `ci`, runs `tools/check_repo.py`: the risk file is valid, no secret is committed, and no scheduled job can start on a weekday from 9:00 to 18:00 in São Paulo. `pr-text` is the epics framework's check. Add test steps to `ci` with the first code. To use a self-hosted runner in a private repo, register one for it and set the repository variable `CI_RUNS_ON`.

Tests: `python3 -m unittest discover -s tools/repo-starter`.
