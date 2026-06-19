# CLAUDE.md — Behavioral Guidelines + DeepF2C Project

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them — don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it — don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

---

## Project: DeepF2C

See [`AGENTS.md`](AGENTS.md) for the complete project reference.

### Quick Reference

```bash
pypy3 run.py --real8 --int8 --clean   # Full regression (run before EVERY commit)
pypy3 run.py <name> --int8 --real8    # Single test
pypy3 run.py --run fort <name>        # Refresh Fortran cache (fixes false DIFFs)
pypy3 run.py --fc gfortran <name>     # Use gfortran instead of ifort
pypy3 run_pipeline.py path/to/source.f
```

### Critical Rules

| Rule | Detail |
|------|--------|
| **Never touch `run_blacklist.json`** | Managed exclusively by the project owner. |
| **PyPy3 = Python 3.9** | No `str \| None` (PEP 604), no nested f-string quotes (PEP 701). PEP 585 generics (`list[str]`) are fine. |
| **Always `--int8 --real8`** | Matches reference ifort configuration. |
| **Pre-commit triad** | Full regression + `PROGRESS.md` update + spec doc `docs/spec/NN-desc.md`. |
| **Commit message** | English, with `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>` |

### Common Pitfalls

| Pitfall | Symptom | Fix |
|---------|---------|-----|
| Stale Fortran cache | False DIFF on a previously passing test | `pypy3 run.py --run fort <name>` to refresh |
| `f2c_logical` size | ABI mismatch under `--int8` | `f2c_logical` is affected by `F2C_INTEGER_IS_I8` |
| Template deduction (1-param) | `operator>(arr1d<T>, T)` fails with mismatched types | Use 2-param `template<T, S>` |
| COMMON block order | Wrong member binding | Sort by offset; use `_f2c_comdata_init` guard |
| `operator[]` vs `operator()` | Generated code uses 0-based indexing | Use `operator()` (1-based, Fortran convention) |
| Missing intrinsic mapping | Intrinsic not in `FORTRAN_INTRINSIC_TO_C` table | Add to `ast_nodes.py` mapping |

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.