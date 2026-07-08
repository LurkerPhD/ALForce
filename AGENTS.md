# AGENTS.md — Behavioral Guidelines + DeepF2C Reference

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
- **Never touch the BLACKLIST.** The user controls it exclusively. Do not modify, comment/uncomment, or add/remove entries.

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

## 5. Fix the Root Cause, Not Symptoms

**Never fix generated C++ directly. DeepF2C is the only correct fix point.**

- Generated `.cpp` files may be modified **only for quick hypothesis validation** — never as the final solution.
- The permanent fix **must always** be in `src/` (lexer, parser, analyzer, codegen, or runtime headers).
- Reason: generated code is ephemeral; regenerating from the same source must reproduce the fix.

## 6. Evidence-Based Reasoning Only

**Do not speculate. Every claim must be backed by a test.**

- Before stating a root cause, run a test that reproduces it.
- Before claiming a fix works, run the test that confirms it.
- **After every code modification, verify it compiles and runs correctly before moving to the next task.** Never batch multiple changes without intermediate verification.
- **A symptom disappearing is NOT proof of a fix.** Changing compiler flags, adding sleeps, or other incidental changes can mask the symptom without addressing the root cause. Always verify that the fix actually resolves the underlying problem, not just its observable effects.
- "I think" is not acceptable — show output, logs, or test results.
- If you cannot test, say so explicitly and explain why.

## 6.5. Never Manually Edit `f2c_state.json`

**`f2c_state.json` is the system state — do NOT touch it.** Only `workaholic.py` (the siege process) may update this file.

Manual edits cause:
- Stale/Missing states → siege skips files or processes wrong ones
- Incorrect PASS markers → build failures from untested C++ files  
- Lost progress → previous successful conversions need re-validation

If `f2c_state.json` becomes corrupted, the only valid fix is to delete it and let workaholic.py regenerate from scratch with `--init`.

## 7. Never Change Compiler/Platform Flags Speculatively

**Compiler flags are a design constraint, not a knob to tweak.**

- Fortran compiler flags (`-O2`, `-g`, `-i8`, `-r8`, `-fno-automatic`, etc.) affect numerical output, page ordering, and ABI compatibility.
- Changing them without verifying the impact on ALL benchmark tests is forbidden.
- If a flag change seems necessary, first verify that the current flags work by running the full benchmark suite, then change and re-verify.
- Document the flag change with its justification and verification results.
- This rule applies equally to C++ compiler flags and linker flags.

## 8. No Hardcoded Special Cases

**Generic logic only. Never branch on specific variable names, block names, or file paths.**

- No `if x == 'zzzzzz'` or similar checks against specific Fortran identifiers.
- No `if filename == 'foo.f'` — the transpiler must work for any input.
- If a pattern seems to need a special case, generalize the logic instead.
- Exception: compiler/platform ABI differences (gfortran vs ifort) are legitimate — they reflect real external constraints.

## 8. Never Relax the Author's Design Constraints

**The author's intent and test criteria are inviolable.**

- Do not relax timeout thresholds (`--timeout`, `--max-test-time`, benchmark timeouts).
- Do not weaken PASS criteria (e.g., accepting TIMEOUT or DIFF as "good enough").
- Do not change benchmark or test infrastructure parameters without explicit authorization.
- NASTRAN benchmark must always show `PASS: 129, FAIL: 0` — no exceptions.
- If a constraint seems overly strict, ask the author rather than assuming it can be relaxed.

## 9. TDD-Driven: No Change Without a Failing Test Case

**All deepf2c modifications must originate from actual runtime errors encountered in real use. Every fix starts with a minimal, committed test case.**

Before modifying ANY file under `src/`:

1. **Find the failure in actual use** — a build error, runtime crash, or DIFF from a real project (e.g., NASTRAN-95 incremental conversion).
2. **Isolate a minimal test case** under `tests/` that meets ALL of:
   - ✅ Fortran version builds and runs correctly with gfortran/ifort, exits without error
   - ✅ Uses stdout/screen output to demonstrate whether the functionality is correct
   - ✅ Current deepf2c fails on conversion, build, run, or DIFF for this case
   - ✅ The test can be a single `.f` file or a multi-file directory, as needed
3. **Commit the failing test case alone** — `git add tests/<name>.* && git commit -m "gap: <description>"`
4. **Only then modify `src/`** — changes must be limited to making the newly-added test PASS. Never directly modify the external project files (NASTRAN-95, etc.) that triggered the discovery.
5. **Full regression** — `python3 run.py --int8` and `python3 run.py` must show 0 FAIL, 0 new DIFF.
6. **Commit the fix separately** from the test case.

**deepf2c development and external project engineering are decoupled.** The transpiler improves through isolated, reproducible test cases — not by patching generated code or tweaking external project sources.

**Rationale:** This ensures every fix is general, verifiable, and prevents regressions. Without a committed test, a "fix" is just speculation.

---

## 📚 Technical Reference (RAG)

| Layer | Doc | Content |
|-------|-----|---------|
| **Top** | [`docs/architecture.md`](docs/architecture.md) | Pipeline, source tree, test system |
| | [`docs/compatibility.md`](docs/compatibility.md) | ABI, compiler differences, type system |
| **Mid** | [`docs/codegen.md`](docs/codegen.md) | Code generation conventions |
| **Bottom** | [`docs/syntax/`](docs/syntax/) | Fortran syntax → C++ mappings (grouped by feature) |
| **Project** | [`docs/project/`](docs/project/) | NASTRAN-95 build, siege workflow |
| **Ref** | [`docs/reference/`](docs/reference/) | Quick reference, common pitfalls |

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
