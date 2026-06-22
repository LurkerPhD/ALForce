---
name: nastran-debug
description: 'Automated debug workflow for NASTRAN-95 C++ conversion. Given a target (e.g. mis/a42a8), builds the C++ binary, runs the verification benchmark, finds the first FAIL, and either fixes build issues directly or creates a minimal gap test + fixes the deepf2c converter. Trigger words: debug nastran, nastran cpp debug, f2c nastran debug, nastran benchmark fail.'
argument-hint: '<target> — e.g. mis/a42a8 or mds/alg or bd/semdbd. Runs build → benchmark → debug → fix pipeline.'
user-invocable: true
---

# NASTRAN-95 Debug — Automated C++ Conversion Debugging

> Build a C++ NASTRAN binary from one converted file, run the verification benchmark, find the first FAIL, and automatically diagnose/fix the issue.

## When to Use

- **Debug a specific converted file** that fails in the C++ NASTRAN build
- **Create minimal gap tests** from NASTRAN source files for deepf2c development
- **Fix deepf2c generator or runtime bugs** exposed by NASTRAN-95 files
- **Compare C++ vs Fortran** behavior on a specific test case

## How It Works

### Workflow

```
1. Build C++ binary with one target converted
       ↓
2. Run verification benchmark
       ↓
3. Find first FAIL test case
       ↓
4. If build error → fix directly
   If benchmark FAIL → compare C++ vs Fortran output
       ↓
5. Extract minimal test case → tests/gap_*.f
       ↓
6. Fix deepf2c (generator / runtime / parser)
       ↓
7. Verify fix with run.py on gap test
```

### Step-by-step

**Phase 1 — Build C++ binary**

```bash
pypy3 .github/skills/nastran95-build-cpp/scripts/build_nastran95_cpp.py \
  -t <target> --fallback-after-test
```

This converts the target file via deepf2c pipeline, generates Makefiles with the `.cpp` replacing the `.f`, builds MIS/BD/MDS, and produces `build_nastran/nastran_cpp/bin/nastran`.

Build logs go to `build_nastran/nastran_cpp/f2c_log/<stem>.log`.
If the build fails, fix the Makefile or C++ compile error directly.

**Phase 2 — Run benchmark**

```bash
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py \
  --build-dir build_nastran/nastran_cpp
```

Or run a single test:

```bash
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py \
  --build-dir build_nastran/nastran_cpp --test <TEST_NAME>
```

Benchmark results go to `build_nastran/nastran_cpp/f2c_log/<stem>_test.log`.

**Phase 3 — Diagnose FAIL**

If the benchmark has FAIL cases, take the first one and:

1. **Run both versions on the failing test** (Fortran reference is at `build_nastran/nastran_fort/bin/nastran`):
   ```bash
   # Set up environment
   NASTRANHOME=benchmarks/NASTRAN-95
   TD=/tmp/nastran_debug
   rm -rf "$TD"/{fort,cpp}
   
   # Fortran run
   for variant in fort cpp; do
     mkdir -p "$TD/$variant"
     cp "$NASTRANHOME/bin/nastran.nml" "$TD/$variant/"
     for f in "benchmarks/NASTRAN-95/verification/$TEST/"*; do
       [ "${f##*.}" = "out" ] && continue
       cp "$f" "$TD/$variant/"
     done
     cd "$TD/$variant"
     NASTRANHOME="$NASTRANHOME" NASTRANCFG="$TD/$variant/nastran.nml" \
       timeout 120 build_nastran/nastran_${variant}/bin/nastran *.inp \
       > "$TD/${variant}_stdout.txt" 2>&1
   done
   
   # Compare
   diff "$TD/fort/"*.out "$TD/cpp/"*.out
   ```

3. **If C++ crashes** → use GDB to find the crash location:
   ```bash
   cd "$TD/cpp"
   NASTRANHOME="$NASTRANHOME" NASTRANCFG="$TD/cpp/nastran.nml" \
     gdb -batch -ex "run *.inp" -ex "bt 20" \
     build_nastran/nastran_cpp/bin/nastran
   ```

4. **Classify the bug**:

| Symptom | Root Cause | Fix Location |
|---------|-----------|--------------|
| SIGSEGV in `sprintf`/`snprintf` | A format + wrong type in `sprintf_builder` | `src/runtime/write.h` |
| Round-trip data lost in `read_str` | A format + float not handled in `read_builder` | `src/runtime/io.h` |
| `int` as variable name (C++ keyword) | `_safe_ident()` missing in parameter decl | `src/codegen/generator.py` |
| COMMON block wrong values | Case-sensitive key or wrong offset | `src/semantic/analyzer.py` |
| Link error: undefined C++ symbols | Missing `-lstdc++` | Makefile generator |
| Compile error in generated C++ | Generator bug (e.g. wrong type, missing include) | `src/codegen/generator.py` |
| Parse error | Unsupported syntax | `src/parser/parser.py` or `src/lexer/lexer.py` |

**Phase 4 — Create minimal test case**

Extract a standalone Fortran test that reproduces the issue:

- File: `tests/gap_<description>.f`
- Must compile and run correctly with `gfortran` and `ifort`
- Add reference output: `tests/gap_<description>_gfortran.txt` and `tests/gap_<description>_ifort.txt`
- Run: `pypy3 run.py gap_<description> --int8 --real8` — should show FAIL (gap tests are known failures)

**Phase 5 — Fix and verify**

- If deepf2c runtime fix: modify `src/runtime/*.h`, rebuild, re-test
- If deepf2c generator fix: modify `src/codegen/generator.py` or `src/steps/step6_generate.py`
- If deepf2c parser fix: modify `src/parser/parser.py` or `src/lexer/lexer.py`
- Verify: `pypy3 run.py gap_<description> --int8 --real8`
- Full regression: `pypy3 run.py --real8 --int8 --clean`

### Output Files

| File | Content |
|------|---------|
| `build_nastran/nastran_cpp/f2c_log/<stem>.log` | Full C++ build output |
| `build_nastran/nastran_cpp/f2c_log/<stem>_test.log` | Full benchmark output |
| `tests/gap_<desc>.f` | Minimal test case |
| `tests/gap_<desc>_{gfortran,ifort}.txt` | Reference output |

### Benchmark Timeout Guidelines

Pure Fortran NASTRAN runs all 132 verification tests in **<10 seconds**. C++ builds should be comparable.

The build script automatically enforces:
- **Per-test timeout**: 60s (any test hanging beyond this → TIMEOUT → fallback)
- **Per-test max time**: 30s (any test taking >30s → SLOW → fallback)

When a test is marked TIMEOUT or SLOW in the build summary (`_summary.txt`), it means the C++ conversion introduced a performance regression. Debug steps:
TIMEOUT is a fallback.

1. **Is it reproducible?** Run the benchmark on just that test:
   ```bash
   pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py \
     --build-dir build_nastran/nastran_cpp --test <TEST_NAME> --verbose
   ```

2. **Compare with Fortran**: Run the same test with the Fortran binary:
   ```bash
   pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py \
     --build-dir build_nastran/nastran_fort --test <TEST_NAME> --verbose
   ```

3. **Root cause investigation**: If the C++ version is significantly slower:
   - Check if the generated code has infinite loops or excessive I/O
   - Profile with `perf` or `gdb` to find the hot spot
   - Create a minimal gap test that reproduces the slowdown
   - Fix in `deepf2c/runtime/` or `deepf2c/codegen/generator.py`

4. **Fallback**: The build script automatically reverts to the `.f` file. No manual cleanup needed.

## Related Skills

- `nastran95-build-cpp` — C++ conversion and build (Phase 1 of this workflow)
- `nastran95-benchmark` — Verification benchmark runner (Phase 2)
- `nastran95-build-fort` — Fortran reference build (Phase 3 comparison)
- `extract-f2c-gap` — Create minimal gap tests from failing deepf2c files
