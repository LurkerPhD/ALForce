# NASTRAN-95 Build

> Parent: [`../architecture.md`](../architecture/README.md)

## Build Modes

### Pure Fortran (Manual)

```bash
./scripts_v2/build_nastran_manual.sh -r -b /path/to/build
```

Outputs `bin/nastran` — all Fortran, zero C++ contamination.

### Mixed Fortran/C++ (EDD Loop)

```bash
python3 scripts_v2/edd_loop.py resume -c f2c_nastran95.json -a edd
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
python3 scripts_v2/edd/generic_builder.py -c f2c_nastran95.json --f2c-state f2c_state.json
```

## Benchmark

```bash
python3 -m scripts_v2.edd.bench_cli build_nastran -x <nastran_binary>
```

- 132 cases (T and D series), discovered from `verification/` minus `Archive`
- Must show `FAIL: 0` with `TOTAL: 132` — the count is what the plan discovers,
  not a pinned literal.  A case the plan cannot run is REFUSED, not skipped.
- 19 of the cases are members of restart chains; the plan declares them
- Compared against the origin, which the reference build produced through the
  same plan; the volatile lines and the tolerance come from the corpus's
  declaration in `ALCorpora/benchmark/012-NASTRAN-95/verification_plan.json`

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
