---
name: nastran95-test
description: 'Run NASTRAN-95 built-in test cases and compare against local baselines. Use when: verifying the NASTRAN-95 binary produces correct results, regression testing after code changes, generating or updating test baselines.'
argument-hint: '[all|d01011a|--gen-baseline]'
---

# NASTRAN-95 Test Runner

Runs NASTRAN-95 on all built-in `.inp` test cases and compares against
**locally-generated baselines** (not the SUN Solaris `demoout/` files).

All generated files stay under `build_test/nastran_fort/`.

## Why Local Baselines?

The `.out` files in `benchmarks/NASTRAN-95/demoout/` were generated on
**SUN Solaris with a proprietary Fortran compiler (1995)**. Their output
format (ECHO sections, platform banners, page headers) differs structurally
from gfortran/Linux output — even when computational results match.

This runner uses **local baselines** generated from our own build:

| Directory | Purpose |
|-----------|---------|
| `build_test/nastran_fort/baselines/` | Our reference outputs (generated once) |
| `build_test/nastran_fort/test_results/` | Current run outputs + diffs |

Use `--demoout` if you want to compare against the original SUN Solaris
references (expect lots of format-only diffs).

## Quick Run

```bash
# Default: local baselines first, demoout/ fallback
pypy3 .github/skills/nastran95-test/run_tests.py

# Force demoout/ comparison (SUN Solaris refs — expect format diffs)
pypy3 .github/skills/nastran95-test/run_tests.py --demoout

# Generate local baselines (do this once after building)
pypy3 .github/skills/nastran95-test/run_tests.py --gen-baseline -j8

# Single test
pypy3 .github/skills/nastran95-test/run_tests.py d01011a
```

## Test Sources

| Directory | Contents |
|-----------|----------|
| `benchmarks/NASTRAN-95/test/` | 3 simple tests: bar, beam, beam_hex |
| `benchmarks/NASTRAN-95/inp/` | ~130 demo tests (d-series + t-series) |

## Test Types

| Extension | Type |
|-----------|------|
| `.inp` | Standard NASTRAN input deck — run directly via `testrunner.sh` |
| `.sh` | Shell wrapper — sets extra env vars (e.g., `SOF1`) before calling `testrunner.sh` |

## Output Layout

All results go into `build_test/nastran_fort/test_results/`:

```
build_test/nastran_fort/test_results/
├── d01011a/
│   ├── d01011a.inp -> ...     # symlink to input
│   ├── d01011a.out            # NASTRAN output (FT06)
│   ├── d01011a.log            # NASTRAN log
│   ├── d01011a.diff           # unified diff (if DIFF)
│   └── ...                    # other output files
├── summary.txt                # PASS/FAIL/DIFF summary
└── baselines/                 # local baselines (separate dir)
```

## Comparison Strategy

**Reference priority** (default mode):
1. `build_test/nastran_fort/baselines/<name>.out` — local baseline (if exists)
2. `benchmarks/NASTRAN-95/demoout/<name>.out` — SUN Solaris reference (fallback)

Use `--demoout` to force comparison against demoout/ only.

**Stripping**: Before comparison, both reference and actual output have
banner lines, page headers, timestamps, and timing constants removed.
This eliminates non-deterministic differences between runs.

### Status Codes

| Status | Meaning |
|--------|---------|
| **PASS** | Stripped output matches reference byte-for-byte |
| **DIFF(baseline)** | Output differs from local baseline — investigate |
| **DIFF(demoout)** | Output differs from SUN Solaris ref — format differences expected |
| **FAIL** | Binary crashed or exited nonzero |
| **NO_REF** | No reference file exists for this test |
| **BASELINED** | Baseline saved (`--gen-baseline` mode) |

### Re-baselining

After intentional output changes (e.g., compiler upgrade, code fix):

```bash
pypy3 .github/skills/nastran95-test/run_tests.py --gen-baseline
```

This overwrites all baselines. Commit the `baselines/` directory for team sharing.

## Known Considerations

- **SOF tests** (`.sh` files): Require `.sof` files in `benchmarks/NASTRAN-95/inp/`
  (e.g., `windmill.sof`, `truss.sof`). Set via `SOF1` env var.
- **Some `.inp` files** in `inp/Makefile.am` are listed without corresponding
  `.out` in `demoout/` — those are skipped with a warning.
- **Large outputs** may take several seconds per test. Use `-j` for parallel runs.

## Workflow

```
nastran95-build (compile) → nastran95-test (verify) → nastran95-convert (future)
```
