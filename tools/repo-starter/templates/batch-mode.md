# Batch mode

$date: batch mode is on at level 3, by Filipe's decision. The rules are "Batch mode" and "Level 3" in `~/.agents/claude/workflow.md`; this file only narrows them.

## What runs without Filipe

Plans, reviews and merges, at every risk and size. He settles the brief, reviews the finished product and approves each install or release.

## Why that is safe here

$safe

## This repo's lane

- One dev thread at a time, each from an up-to-date `main`.
- The coordinator starts the next issue only after the previous pull request has merged: dependencies first, then the lowest issue number.
- The required checks are `ci` and `pr-text`.

## Ending it

A docs pull request removes the "Batch mode" line from `AGENTS.md` and moves this file to `docs/history/`.
