# NASTRAN-95 Build

> Parent: [`../architecture.md`](../architecture.md)

## Build Modes

### Pure Fortran (Manual)

```bash
./scripts/build_nastran_fort.sh -r -b /path/to/build
```

Outputs `bin/nastran` — all Fortran, zero C++ contamination.

### Mixed Fortran/C++ (Siege)

```bash
pypy3 .github/skills/f2c-workaholic/scripts/workaholic.py -c f2c_nastran95.json -a siege
```

Incrementally replaces `.f` with `.cpp` files, one at a time.
State tracked in `f2c_state.json`.

### Single-File C++ Test

```bash
pypy3 .github/skills/nastran95-build/scripts/build_nastran95.py --f2c-state f2c_state.json
```

## Benchmark

```bash
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py --build-dir <dir>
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

Use `scripts/build_nastran_fort.sh` for zero-contamination builds.
Never write ad-hoc g++ commands or manually swap `.o` files.
