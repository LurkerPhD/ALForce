# AGENTS.md

ALForce is a Fortran→C++17 transpiler (`src/alforce/`) with a Temporal/SQLite orchestration harness (`scripts_v2/`), header-only C++ runtime (`src/alforce/runtime/`), and test suites (`tests/`).

## Core Verification Commands

- Transpiler unit tests: `python3 -m pytest tests/unit -q`
- Transpiler static gates: `ruff check src/ tests/`, `PYTHONPATH=src lint-imports`, `mypy src/`
- Conversion / runtime tests: `python3 scripts_v2/test.py run --no-sync <name>`
- Harness gates: `python3 scripts_v2/util/check_watch_presentation_only.py`, `python3 scripts_v2/util/check_harness_invariants.py`, `ruff check scripts_v2/`, `python3 -m pytest scripts_v2/tests/ -q`

## Irreducible Rules

1. **Knowledge base:** Before editing `src/` on Fortran syntax, types, intrinsics, I/O, ABI, or IR/pass architecture, call `search_kb("刀盾", "<query>")` (state `"KB unavailable"` at that call site if unreachable).
2. **Root cause, not proxy:** Fix the semantic authority layer (`src/`), never generated C++ and never an ad-hoc special case; start `src/` fixes from a minimal failing test case committed separately (`gap:` in `tests/` → `fix:` in `src/`).
3. **Evidence only:** Every claim requires a test, reproduction, or measurement; retract disproved claims out loud; never open with reflex agreement.
4. **Never relax constraints:** Do not loosen timeouts, PASS criteria, `-falign-functions=64`, localized aliasing protection (`common_ref`/`alias_view`/`farrs_view`/`F2C_MAY_ALIAS`/assumed-rank `raw_memcpy`), upstream `-fno-strict-aliasing` preservation in `keep` whitelists, or `tests/blacklist.json` without explicit author approval.
5. **Harness boundaries:** `.alforce/state.db` is the single authority (never repair production rows with ad-hoc SQL); keep `edd/projection.py` read-only and `edd/watch.py` presentation-only; use `test.py` and `rebuild_from_archive.py` instead of hand-rolled loops.

*(Layer imports, pass `requires`/`produces`, one-Pass-per-file, AST purge, ABI/runtime string guards, runtime `-Werror`, shrink pointer stability, scratch debris, commit language/prefixes, single-commit FF merges, and harness invariants are enforced mechanically by `.githooks/`, `scripts_v2/util/check_*.py`, and `tests/`.)*
