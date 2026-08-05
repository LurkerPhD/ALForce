---
name: commit-gap
description: 'Commit a verified gap test case to tests/ after extract-edd-gap verification passes. Stages only the new test paths and commits with an English `gap: <stem>` message. Trigger words: commit gap, commit test case, gap commit, 提交案例, 提交 gap, 提交测试案例.'
argument-hint: 'stem + paths [+ description] [+ author] — stage and commit the verified gap test case (English message)'
user-invocable: true
---

# commit-gap — Commit a Gap Test Case

> Commits a **verified** gap test case (produced by `extract-edd-gap` /
> `extract-f2c-gap`) into `tests/`. This skill only performs git operations —
> it never modifies files.

## When to Use

- After the gap test case passes verification and must be committed
- Replaces the script-level `git commit` for gap test cases in the EDD loop

## Inputs (passed by the caller in the prompt)

| Input | Meaning |
|-------|---------|
| `stem` | Test stem used in the commit subject, e.g. `gap: <stem>` |
| `paths` | New test paths to stage — single-file tests by path, multi-file tests by directory (pulls in `CMakeLists.txt`, `f2c_convert.txt`, and all `.f` files together) |
| `description` | (optional) Short failure summary appended to the subject, e.g. `gap: <stem> — <description>` |
| `author` | (optional) Overrides `user.name` for this commit, e.g. `lurker/opencode` |

## Procedure

1. **Inspect** — `git status --porcelain` to see the new test files under
   `tests/` and confirm only the intended paths exist.
2. **Stage** — `git add -- <paths>`.
3. **Verify staged set** — check `git status`; if anything outside the given
   test paths is staged, unstage it with `git reset -- <path>`.
4. **Commit** —
   - Subject: `gap: <stem>` (optionally `gap: <stem> — <description>`).
   - **The commit message MUST be in English** — both subject and body. No
     Chinese in commit messages (repo hard rule).
   - When `author` is provided, use `git -c user.name=<author> commit -m "..."`.
5. **No-op handling** — if nothing changed under `paths`, do NOT create an
   empty commit; report `no changes to commit` and stop.

## Constraints

- **Git operations only** — never modify files.
- **Do not stage or commit anything outside the given test paths.**
- **Do not run `git push`.**
- **Commit message in English only** (subject and body).
