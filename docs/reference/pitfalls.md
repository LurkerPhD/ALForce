# Common Pitfalls

## False Failures

| Symptom | Fix |
|---------|-----|
| **Stale Fortran cache** → false DIFF on previously passing test | `python3 scripts_v2/test.py run <name>` |
| **Forgetting `todo_v2.yml`** | Run `python3 scripts_v2/test.py update` after each PASS |

## Type Issues

| Symptom | Fix |
|---------|-----|
| `f2c_logical` size mismatch under `--int8` | Use `f2c_logical_t` for ABI-sensitive code |
| `f2c_complex` narrowing warning under `REAL8` | Add `static_cast<f2c_r4>` in intrinsics |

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
