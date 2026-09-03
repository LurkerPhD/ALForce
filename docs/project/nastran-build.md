# NASTRAN-95 Build

> Parent: [`../architecture.md`](../architecture.md)

## Build Modes

### Pure Fortran (Manual)

```bash
./scripts_v2/build_nastran_manual.sh -r -b /path/to/build
```

Outputs `bin/nastran` — all Fortran, zero C++ contamination.

### Mixed Fortran/C++ (EDD Loop)

```bash
pypy3 scripts_v2/edd_loop.py resume -c f2c_nastran95.json -a edd
```

Incrementally replaces `.f` with `.cpp` files, one at a time.
State tracked in `f2c_state.json`.

> **NASTRAN-95 conversion is COMPLETE** (all 1846 stems PASS in `f2c_state.json`).
> From now on the standard regression command is:
>
> ```bash
> python3 scripts_v2/edd_loop.py resume --mode release 
> ```
>
> `--resume` continues from the saved all-PASS state (validates the full mixed
> build + benchmark); `--mode release` builds the release configuration
> (matches the production benchmark baseline). Do not use `--fresh`/`--reset`
> for routine regression — they wipe/re-mark state and force a full re-conversion.


### Single-File C++ Test

```bash
pypy3 .github/skills/nastran95-build/scripts/build_nastran95.py --f2c-state f2c_state.json
```

## Benchmark

```bash
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py -x <nastran_binary>
```

- 132 test cases (T and D series)
- Must show `PASS: 129, FAIL: 0` (3 SKIP allowed)
- Compare against baseline `.out` files

## Flag Reference

### gfortran Flags

```
-g -w -fno-range-check -fno-automatic -fcray-pointer
-fallow-argument-mismatch -fallow-invalid-boz
```

### C++ Flags

```
-std=c++17 -O0 -g -fcf-protection=none
```

## Pollution Verification

Use `scripts_v2/build_nastran_manual.sh` for zero-contamination builds.
Never write ad-hoc g++ commands or manually swap `.o` files.
