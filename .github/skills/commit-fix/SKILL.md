---
name: commit-fix
description: 'Commit a alforce TDD fix after regression passes. Stages the fix paths and commits with an English `fix: <stem>` message. Trigger words: commit fix, tdd fix commit, commit tdd fix, 提交修复, 提交 fix.'
argument-hint: 'stem + paths [+ author] — stage and commit the passed TDD fix (English message)'
user-invocable: true
---

# commit-fix — Commit a TDD Fix

> **NOT for automated `TddWorkflow` runs.** Inside `alforce_cli.py run tdd` / `tdd_loop.py`, the script (`u_tdd_commit_src`) commits `src/` after regression passes; agents must only output `tdd_log/<entry_id>_report.json` and leave git writes to orchestration. Use this skill **only** for standalone, explicitly authorized manual commits.

> Commits a alforce fix that has **already passed regression**. This skill only
> performs git operations — it never modifies source or test files.

## When to Use

- After a standalone manual fix passes `scripts_v2/test.py run` and you are explicitly authorized to commit it manually

## Inputs (explicit paths required)

| Input | Meaning |
|-------|---------|
| `stem` | Test stem used in the commit subject, e.g. `fix: <stem>` |
| `paths` | Explicit file paths to stage & commit (`src/...` for code fix; test repairs must be committed separately) |
| `author` | (optional) Overrides `user.name` for this commit, e.g. `lurker/claude` |

## Procedure

1. **Inspect** — `git status --porcelain` and `git diff --name-only` to verify exact changes under explicit `paths`. Do NOT mix `src/` and `tests/` in one commit.
2. **Authority check (mandatory gate)** — a TDD fix is only committable when it
   changed the authoritative structure for the failure (single source of
   truth), not a per-instance side path:
   - Read the fix's root cause (`tdd_log/` report or the diff itself) and name
     the authority: the layer/structure that defines the behavior (HIR
     representation, ABI rule, symbol table, intrinsics.py / type_mapping.py,
     emitter rule, runtime header).
   - The staged diff MUST include that authority file, OR the commit body must
     explicitly explain why the authority could not be touched.
   - A diff that only touches readers/special-case branches while the authority
     is untouched is a symptom fix — reject it and send it back to the TDD
     loop.
3. **Commit only explicit paths (preserve unrelated staging)** — use `git add -- <paths>` followed by `git commit --only ... -- <paths>` so any unrelated files already staged by another writer stay intact. **Never run `git reset` on unrelated staged paths.**
   - Subject: `fix: <stem>` (optionally append a short description:
     `fix: <stem> — <short description>`).
   - Body: state the authority changed and any proxy hypotheses rejected.
   - **The commit message MUST be in English** — both subject and body. No
     Chinese in commit messages (repo hard rule).
   - When `author` is provided, use `git -c user.name=<author> commit --only -m "..." -- <paths>`.
4. **No-op handling** — if nothing changed under `paths`, do NOT create an
   empty commit; report `no changes to commit` and stop.

## Constraints

- **Git operations only** — never modify files.
- **Do not stage or commit anything outside `paths`.**
- **Do not run `git push`.**
- **Commit message in English only** (subject and body).
- **Temp-file constraint** — any temporary file (scripts, logs, debug output,
  intermediates) may only be written under `.gitignore`-covered directories
  (e.g. `/tmp/opencode`, `build_*/`, `tests/cache/`); never under a directory
  that `.gitignore` does not cover.
- **No `.mod` artifacts** — never stage or commit `.mod` files (Fortran compiler
  artifacts). Confirm `git status` shows none in the staged set before committing.
