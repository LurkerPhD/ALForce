# Incremental Conversion (EDD Loop) Workflow

> Parent: [`../architecture.md`](../architecture.md)
> Script: `scripts_v2/edd_loop.py`

## Overview

The edd loop iterates through `.cpp` files, replacing one `.f` with `.cpp` at a time,
building, running benchmarks, and updating `f2c_state.json`. This is a **production-driven**
development workflow — deepf2c improves by converting a real Fortran project (e.g. NASTRAN-95).

## State Machine

Each stem has a status in `f2c_state.json`:

```
TODO → WIP → PASS        (success path)
TODO → WIP → BUILD_FAIL  (compile error)
TODO → WIP → DIFF        (output mismatch)
TODO → WIP → CRASHED     (runtime crash)
TODO → F2C_FAIL          (pipeline conversion failed)
```

## The EDD Loop Cycle

1. **Baseline check** — if no WIP stems, do a full clean build to validate current state
2. **Pick next** — select first TODO or WIP stem
3. **Build** — compile with one more `.cpp` (WIP stem uses `.cpp`, others use as-is)
4. **Benchmark** — run full NASTRAN-95 test suite
5. **Update state** — mark stem as PASS/FAIL based on benchmark results
6. **Repeat** until all stems processed or user stops

## Key Rules

- **Never manually edit `f2c_state.json`** — only `edd_loop.py` updates it
- **Baseline must pass before edd loop proceeds** — if baseline fails, fix the issue first
- **`--fresh`** cleans build artifacts but preserves `f2c_state.json`
- **`--reset`** marks all stems as TODO
- **`--resume`** continues from saved state
- **`-k` (keep-going)** continues after failures
- **`--fix`** invokes AI to auto-fix failures
- **NASTRAN-95 is fully converted** — routine regression is
  `python3 scripts_v2/edd_loop.py --mode release --resume`
  (all-PASS state; do NOT `--fresh`/`--reset` for routine checks)
