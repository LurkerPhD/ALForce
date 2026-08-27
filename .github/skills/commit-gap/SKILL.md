---
name: commit-gap
description: 'Commit a verified gap test case to tests/ after edd-error-to-test verification passes. Stages only the new test paths and commits with an English `gap: <stem>` message. Trigger words: commit gap, commit test case, gap commit, 提交案例, 提交 gap, 提交测试案例.'
argument-hint: 'stem + paths [+ description] [+ author] — stage and commit the verified gap test case (English message)'
user-invocable: true
---

# commit-gap — Commit a Gap Test Case

> ⚠️ **NOT for the EDD loop / TDD loop.** Inside those flows the script
> commits gap tests itself (`et_commit` for extraction, `commit_gap_variant`
> for TDD discriminating variants), always with a `{user}/{agent}` author,
> and **the agent must not run any git write command** — an agent-committed
> test becomes a tracked file, `et_collect_tests` only collects untracked
> files, so the extraction loop retries forever. Use this skill only for
> **manual / standalone** gap extraction outside those flows.

> Commits a gap test case (produced by `edd-error-to-test` / `f2c-error-to-test`)
> into `tests/`. **Gate: only test cases that actually FAIL on the current
> `src/` are committed** — a test that already PASSes is dead weight and is
> discarded instead. Exceptions require explicit user instruction to
> force-commit.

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

1. **Inspect** — `git status --porcelain` to see the new/modified test files
   under `tests/` and confirm which paths exist.
2. **Verify each test individually** — for every newly added or modified test
   under `tests/`, run `python3 run.py <name>` (one test per run) and record
   the result. This is the gate for what gets committed:
   - **Only failing tests are worth committing.** A test that already PASSes
     on the current `src/` provides no gap to fix — it is dead weight and
     MUST NOT be committed.
   - Tests that currently PASS are **discarded** (see step 4) — unless the
     user explicitly instructed to force-commit a specific case.
3. **Filter the commit set** — keep only the `paths` whose verification
   actually FAILED (conversion error, build failure, or output DIFF). Drop
   every test that passed.
4. **Discard the useless cases** — remove the passing (non-committable) test
   files entirely so the working tree stays clean:
   - Single-file tests: `git rm -f -- <path>` (or `rm` if still untracked).
   - Multi-file tests: remove the whole directory.
   - Never keep an uncommitted passing test behind — it will confuse the next
     EDD cycle and the `tests/` clean-tree invariant.
5. **Stage** — `git add -- <kept paths>` (only the verified-failing tests).
6. **Verify staged set** — check `git status`; if anything outside the kept
   test paths is staged, unstage it with `git reset -- <path>`.
7. **Commit** —
   - Subject: `gap: <stem>` (optionally `gap: <stem> — <description>`).
   - **The commit message MUST be in English** — both subject and body. No
     Chinese in commit messages (repo hard rule).
   - When `author` is provided, use `git -c user.name=<author> commit -m "..."`.
8. **No-op handling** — if nothing changed under the kept `paths`, do NOT create an
    empty commit; report `no changes to commit` and stop.

## Example

```bash
# new test gap_foo.f currently PASSes on src/ → worthless, discard
python3 run.py gap_foo          # → PASS
rm tests/e2e_single/gap_foo.f   # discard

# new test gap_bar.f FAILs → worth committing
python3 run.py gap_bar          # → FAIL (BUILD_FAIL / DIFF / ...)
git add tests/e2e_single/gap_bar.f
git commit -m "gap: bar — <failure reason>"
```

## Constraints

- **Verification before commit** — never commit without first running
  `python3 run.py <name>` for each candidate test; only FAILing tests are
  committed, PASSing tests are discarded (unless force-committed by the user).
- **Never modify test files** — verification and commit only; fixing the test
  is out of scope (that is the TDD phase).
- **Do not stage or commit anything outside the given test paths.**
- **Do not run `git push`.**
- **Commit message in English only** (subject and body).
- **Temp-file constraint** — any temporary file (scripts, logs, debug output,
  intermediates) may only be written under `.gitignore`-covered directories
  (e.g. `/tmp/opencode`, `build_*/`, `tests/cache/`); never under a directory
  that `.gitignore` does not cover.
- **No `.mod` artifacts** — `.mod` files are Fortran compiler artifacts, never
  part of a test case. Confirm `git status` shows no `.mod` under the staged
  paths; if a `.mod` is tracked, untrack it with `git rm --cached -- <path>`
  and delete the working copy. Never `git add` a `.mod` file (directory-style
  `git add <dir>` silently pulls them in — check first).
