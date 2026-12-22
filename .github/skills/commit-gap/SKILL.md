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

- Only for **standalone manual** gap extraction outside `alforce_cli.py run edd` / `FixWorkflow` (in automated flows, `u_et_commit_gap` handles git commits exclusively)

## Inputs (explicit paths required)

| Input | Meaning |
|-------|---------|
| `stem` | Test stem used in the commit subject, e.g. `gap: <stem>` |
| `paths` | Explicit gap test paths to verify and stage |
| `description` | (optional) Short failure summary appended to the subject, e.g. `gap: <stem> — <description>` |
| `author` | (optional) Overrides `user.name` for this commit, e.g. `lurker/claude` |

## Procedure

1. **Inspect** — `git status --porcelain -- <paths>` to confirm which explicitly authorized test files exist under `tests/`.
2. **Verify each test individually (read-only diagnostic)** — run `python3 scripts_v2/test.py run --no-sync <name>` (plus Fortran reference check) so candidate inspection does not mutate cached results or enqueue rows in `.alforce/state.db`. (Omit `--no-sync` only when you intentionally want to update the formal queue/cache.) Classify each candidate into three buckets:
   - **Committable (valid repro)**: passes Fortran reference baseline and actually FAILs on current `src/`.
   - **Non-reproducing (PASS)**: passes on current `src/` (does not prove file ownership or safe deletion).
   - **Invalid baseline (FORTRAN_FAIL)**: broken Fortran baseline.
3. **Commit ONLY the authorized committable set (never unstage unrelated files)** —
   - Stage with `git add -- <committable paths>` and commit strictly those paths using `git commit --only ... -- <committable paths>` so any unrelated staged changes remain untouched.
   - **Never delete files/directories by default** (`non-reproducing` or `invalid-baseline` paths must be reported cleanly; only remove a path when you created it in the same standalone session and removing it is explicitly authorized).
   - Subject: `gap: <stem>` (optionally `gap: <stem> — <description>`).
   - **The commit message MUST be in English** — both subject and body.
   - When `author` is provided, use `git -c user.name=<author> commit --only -m "..." -- <committable paths>`.
4. **No-op handling** — if nothing in the authorized `committable` set applies, do NOT create an
    empty commit; report the three bucket lists (`committable`, `non-reproducing`, `invalid-baseline`) and stop.

## Example

```bash
# new test gap_foo.f currently PASSes on src/ → report under non-reproducing (do not delete by default)
python3 scripts_v2/test.py run --no-sync gap_foo   # → PASS

# new test gap_bar.f FAILs → commit ONLY that explicit path
python3 scripts_v2/test.py run --no-sync gap_bar   # → FAIL (BUILD_FAIL / DIFF / ...)
git add -- tests/e2e_single/gap_bar.f
git commit --only -m "gap: bar — <failure reason>" -- tests/e2e_single/gap_bar.f
```

## Constraints

- **Verification before commit** — never commit without first running
  `python3 scripts_v2/test.py run --no-sync <name>` for each candidate test;
  only FAILing tests are committable. Omit `--no-sync` only when intentionally
  syncing the formal queue in `.alforce/state.db`.
- **Preserve others' staging and files** — never run `git reset` on unrelated
  staged entries and never delete existing directories by default.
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
