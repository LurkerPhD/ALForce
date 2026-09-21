# Common Pitfalls

## False Failures

| Symptom | Fix |
|---------|-----|
| **Stale Fortran cache** → false DIFF on previously passing test | `python3 scripts_v2/test.py run <name>` |
| **Forgetting `todo_v2.yml`** | Run `python3 scripts_v2/test.py update` after each PASS |

## Type Issues

| Symptom | Fix |
|---------|-----|
| `f2c_l4`/`f2c_l8` size mismatch | The width is now in the name; a bare `LOGICAL` resolves to the file's kind, so this only arises from hand-written code naming the wrong width |
| `f2c_c8` narrowing warning under `REAL8` | Add `static_cast<f2c_r4>` in intrinsics |

## Code Generation

| Symptom | Fix |
|---------|-----|
| C++ keyword collision (`short`, `class`, `delete`) | `_safe_ident()` — ensure it's called |
| 0-based indexing inconsistent with Fortran | Always `operator()`, never `operator[]` |
| Missing intrinsic mapping | Add to `FORTRAN_INTRINSIC_TO_C` table in `ast_nodes.py` |
| Template deduction `operator>(arr1d<T>, T)` fails | Use 2-param `template<T, S>` |

## COMMON Blocks

| Symptom | Fix |
|---------|-----|
| Wrong member binding at runtime | Sort members by offset; use `_f2c_comdata_init` guard |
| Cross-file offset mismatch | Sort members by offset within block |

## Control Flow

| Symptom | Fix |
|---------|-----|
| Assigned GOTO crosses for-loop init | Labels inside inline-DO bodies excluded |
| FORMAT label not found at runtime | Recursive collection for nested scopes |

## Python

| Symptom | Fix |
|---------|-----|
| PyPy3 `SyntaxError` on `str \| None` | Use `from __future__ import annotations` |
| PyPy3 `SyntaxError` on nested f-string | Extract to temp variable |

## Performance Measurement

| Symptom | Fix |
|---------|-----|
| Instructions flat (+<2%) but cycles up >10% and `stalled-cycles-frontend` up several× | Suspect **code layout**, not the change under test. Check the hot function's address phase: `nm <bin> \| awk '$3=="<sym>"{print $1}'`, then `% 64`. A hot function runs ~35% slower at one of the four 64-byte phases. Reproduce with `tests/perf/repro_code_alignment/`; fix with `--extra-cxx-flags=-falign-functions=64` (already the default via the corpus config's `policy_flags`) |
| A microbenchmark says "no difference" but the corpus regresses >5% | Microbenchmarks are **blind to layout** — the effect is a function of where code lands in the real binary. Verify on the corpus (archived binaries, same-session alternating A/B) |
| Two builds of the same revision differ in wall time by >1% | Check for layout drift before blaming the source change; the same "flat instructions / more cycles" signature applies |

**Do not conclude a negative from an unmeasured expectation.** A "this cannot
be the cause" claim needs the same evidence as a positive one: ruling out data
layout says nothing about *code* layout, and "it is a stall" does not exclude
"it is an alignment-induced stall" — it is the same phenomenon.
