# Quick Reference

## Test Runner

```bash
pypy3 run.py <name>              # Single test in diff mode
pypy3 run.py --filter common     # Filter by name pattern
pypy3 run.py --run fort <name>   # Build Fortran, run, save output
pypy3 run.py --run f2c  <name>   # Fortran → C++ conversion only
pypy3 run.py --run cpp  <name>   # Convert → build → run C++
pypy3 run.py --run diff <name>   # Compare C++ vs cached Fortran
pypy3 run.py --int8              # 8-byte integer & real flags
pypy3 run.py --fc gfortran       # Use gfortran instead of ifort
pypy3 run.py -j4 -k              # Parallel build, continue on failure
pypy3 run.py --clean             # Wipe build dir before building
pypy3 run.py                     # Full regression — do NOT pass -j
```

## Pipeline

```bash
pypy3 run_pipeline.py path/to/source.f
pypy3 run_pipeline.py src/ --to-step parse
```

## NASTRAN-95

```bash
./scripts/build_nastran_fort.sh -r -b /path/to/build
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py --build-dir <dir>
pypy3 .github/skills/f2c-workaholic/scripts/workaholic.py -c f2c_nastran95.json -a siege
```

## Utilities

```bash
pypy3 upd_todo.py                # Generate todo.md from build logs
```

## Critical Rules Checklist

- [ ] Full regression passes (`python3 run.py && python3 run.py --int8`)
- [ ] `f2c_state.json` NOT modified manually
- [ ] `run_blacklist.json` NOT modified
- [ ] NASTRAN benchmark shows `PASS: 129, FAIL: 0`
- [ ] Commit message includes `Co-authored-by: Copilot <...>`
