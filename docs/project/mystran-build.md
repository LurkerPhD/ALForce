# MYSTRAN Build

> Parent: [`../architecture.md`](../architecture/README.md)

MYSTRAN is the next benchmark after NASTRAN-95. Its EDD plumbing mirrors
`nastran-build.md`: one `f2c_mystran.json` at the repo root, with all
generated state and artifacts under `build_mystran/`.

## Build Modes

### Pure Fortran (Manual)

```bash
python3 scripts_v2/edd/generic_builder.py -c f2c_mystran.json --clean
```

Outputs `build_mystran/bin/mystran` — all Fortran, zero C++ contamination.

### Mixed Fortran/C++ (EDD Loop)

```bash
python3 scripts_v2/edd_loop.py resume -c f2c_mystran.json
```

Incrementally replaces `.f`/`.f90` files with `.cpp` from
`build_mystran/cpp_candidates/`, one stem at a time.
State is tracked in `build_mystran/f2c_state.json`.

## Project Config

`f2c_mystran.json` points at every nested MYSTRAN source directory. The EDD
state keys use only the immediate parent directory (for example
`L1U/MKJCARD_08.f90`); the build overlay resolves globally-unique stems by
basename, so nested source trees work without changing the state schema.

## Benchmark

```bash
python3 -m scripts_v2.edd.bench_cli build_mystran \
  -x build_mystran/bin/mystran -b build_mystran/origin
```

- 485 cases, discovered from the corpus's own `cases.txt` (with its INCLUDE chain)
- Origin generated once, by running the reference build through the same plan
- Per-deck fuzzy `.out` comparison; the volatile lines and the tolerance are
  declared by the corpus in
  `ALCorpora/benchmark/013-MYSTRAN/verification_plan.json`

## Canonical Layout

```text
f2c_mystran.json
build_mystran/
├── cpp_candidates/   # converted .cpp/.h + _pipeline_done
├── f2c_state.json    # EDD stem state machine
├── origin/           # pure-Fortran golden .out files
├── curr/             # current mixed build
├── latest/           # latest successful mixed build
└── f2c_log/          # per-stem build+benchmark logs
```

## Flags

The build script mirrors the NASTRAN-95 debug/release split:

### gfortran Flags

```
-O0 -g -w -fno-range-check -fno-automatic
-fallow-argument-mismatch -fallow-invalid-boz
```

### C++ Flags

```
-std=c++17 -O0 -g -fcf-protection=none
```

## Pollution Verification

Use the pure-Fortran mode to build a zero-contamination MYSTRAN binary.
Never write ad-hoc g++/ninja commands or manually swap object files.
