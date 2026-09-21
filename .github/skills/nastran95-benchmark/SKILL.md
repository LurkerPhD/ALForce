---
name: nastran95-benchmark
description: 'Run the NASTRAN-95 verification benchmark suite. Compares NASTRAN output against baseline (.out) files with fuzzy numerical matching. Trigger words: benchmark, nastran test, verification, nastran benchmark, run tests.'
argument-hint: '[--test PATTERN] [--build-dir PATH] [--update-baselines] [--verbose] [--keep-temps] [--timeout N] — Run NASTRAN verification tests'
user-invocable: true
---

# NASTRAN-95 Benchmark — Verification Test Suite

> Run all verification test cases through a pre-built NASTRAN executable and compare results with baseline (.out) files, ignoring platform-specific output, timestamps, and other non-essential differences.

## When to Use

- **Verify** that a NASTRAN build produces correct results
- **Regression test** after modifying Fortran source or build configuration
- **Accept new baselines** after intentional output changes
- **Run a single test** or a wildcard pattern for focused debugging
- **CI/CD pipeline** — non-interactive test execution

## How It Works

The script does **not** build NASTRAN — build separately first (`scripts_v2/edd/generic_builder.py`, driven by the corpus's protocol). It:

1. Discovers test cases under `benchmarks/NASTRAN-95/verification/`
2. Runs each test through the `nastran` executable
3. Filters output through **platform-agnostic regex patterns** (strips timestamps, page headers, system info)
4. Performs **fuzzy numerical comparison** against baseline `.out` files
5. Reports PASS/FAIL per test, with detailed diff output saved to `results/`

### Output Filtering

Lines matching any of these patterns are excluded from comparison:

| Pattern | Example |
|---------|---------|
| Page headers | `/ 95 X86_64 Windows_NT NASTRAN / ... / PAGE` |
| Date stamps | `DATE:  M/D/YY` |
| End time | `END TIME: HH:MM:SS` |
| Wall clock time | `TOTAL WALL CLOCK TIME` |
| User info messages | `USER INFORMATION MESSAGE 3028` |
| Warning messages | `USER WARNING MESSAGE ...` |
| RESTART records | `RESTART ... NASTRAN,` |
| System info | `COMPUTER SYSTEMS`, `SYSTEM RELEASE` |
| Whitespace-only lines | `^\s*$` |

### Fuzzy Numerical Matching

Two lines are considered equal when all floating-point numbers match within:
- **Absolute tolerance**: `|gen - base| <= 0.5` (for near-zero values)
- **Relative tolerance**: `|gen - base| / max(|base|, |gen|) <= 0.05`

The structure (position of numbers vs text) must also match — this catches misplaced columns.

## Usage

```bash
# Location
cd /path/to/deepf2c

# Build NASTRAN first (benchmark does NOT build)
pypy3 scripts_v2/edd/generic_builder.py --config f2c_nastran95.json -b build_nastran/origin_release --clean

# Full benchmark run
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py

# Single test
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py --test D01-00-0A

# Wildcard pattern
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py --test D01-*

# Update baselines (accept current output as new reference)
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py --update-baselines

# Verbose diff output
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py --verbose
```

### CLI Options

| Option | Short | Default | Description |
|--------|-------|---------|-------------|
| `--build-dir PATH` | `-b` | `build_test/nastran_fort/` | Directory containing `bin/nastran` |
| `--test PATTERN` | `-t` | all tests | Run specific test(s) by name/pattern (e.g. `D01-00-0A`, `D01-*`) |
| `--update-baselines` | | off | Accept current output as new baselines (overwrites `.out` files) |
| `--verbose` | `-v` | off | Show detailed diff output and keep work directories |
| `--keep-temps` | | off | Keep temporary working directories |
| `--timeout N` | | 300 | Timeout per test in seconds |

## Test Discovery

Tests are found under `benchmarks/NASTRAN-95/verification/`. Each test directory contains:

| File | Required | Description |
|------|----------|-------------|
| `{test_name}.inp` | ✅ Yes | NASTRAN input file (lowercase, no dashes) |
| Other files | ❌ No | `RSCARDS`, `COS*`, `.optp`, `.dic`, `.sof*` — copied to work dir |

The bundled `verification/` tree holds **inputs only** — golden `.out` files
are never read from it.  Golden outputs must be supplied via `--baseline`
(e.g. `--baseline build_nastran/origin`, the generated pure-Fortran goldens).

### Blacklist

Tests in `BLACKLIST` are skipped unless explicitly requested with `--test`:

| Test | Reason |
|------|--------|
| `D03-03-1A` | (blacklisted) |
| `D12-01-1A` | (blacklisted) |
| `T00-00-1A` | (blacklisted) |

### Restart Chains

Some tests depend on SOF databases built by prerequisite tests. The chain runner runs prerequisites in order in a shared directory, passing `.sof1` files between steps:

```python
TEST_DEPENDENCIES = {
    'D02-02-2A': ['D02-02-1A'],
    'D02-02-3A': ['D02-02-1A', 'D02-02-2A'],
    ...
}
```

## Output

Results are saved to `{build_dir}/results/`:

```
results/
├── summary.txt              ← Overall summary (PASS/FAIL/SKIP counts)
├── D01-00-0A/
│   ├── d010000a.out         ← Generated output
│   ├── baseline.out         ← Symlink to reference
│   ├── d010000a.inp →       ← Symlink to input
│   └── compare.txt          ← Side-by-side diff
└── ...
```

Exit code is 0 if all tests pass, 1 if any test fails.

## Requirements

- **Pre-built NASTRAN executable** at `{build_dir}/bin/nastran` (build first — `generic_builder.py`)
- **Python 3.8+** (prefer `pypy3` for speed)
- **NASTRAN-95 source tree** with `verification/` directory

## Troubleshooting

| Symptom | Likely Cause | Fix |
|---------|-------------|-----|
| `NASTRAN executable not found` | NASTRAN not built yet | Build it first (`generic_builder.py`) |
| Test FAIL with many diffs | Baseline outdated | Run with `--update-baselines` after verifying correctness |
| Test TIMEOUT | Test takes too long | Increase `--timeout` (e.g. `--timeout 600`) |
| Test SKIP (blacklist) | Test on blacklist | Run with `--test <name>` to force |
| Test SKIP (no baseline) | Missing `.out` file | Run with `--update-baselines` to create baseline |
| Warning: `UNABLE TO OPEN` file | Missing RSCARDS/etc. | Check test directory for required support files |

### Diagnosing DIFFs — `find_bad_apples.py`

When the mixed build shows benchmark DIFFs, a PASS-marked stem's `.cpp` may be
the culprit. `scripts_v2/find_bad_apples.py` BFS-bisects the PASS stems in
`f2c_state.json` to find exactly which ones produce DIFF when compiled as C++.

```bash
# Bisect the current PASS stems
python3 scripts_v2/find_bad_apples.py

# Start from ALL stems as C++, then bisect on failure
python3 scripts_v2/find_bad_apples.py --all-cpp

# Finer batch granularity per level
python3 scripts_v2/find_bad_apples.py --batches 8

# Resume an interrupted bisect from its log directory
python3 scripts_v2/find_bad_apples.py --resume build_nastran/bisect_logs/20260805_131917

# Custom build dir
python3 scripts_v2/find_bad_apples.py --build-dir build_nastran
```

How it works:

- **Level by level** — split the suspect stems into `--batches` groups; build
  each group's stems as C++ (the rest as Fortran) and run the benchmark.
- **Clean set only grows** — a batch with 0 DIFF is merged into the clean set;
  a failing batch is split further. Batches of size ≤ 2 are tested one stem at
  a time to pin the exact bad stem.
- **Checkpointed** — `Ctrl-C` saves state under
  `build_nastran/bisect_logs/<ts>/checkpoint.json`; resume with `--resume`.
- **Output** — on completion it rewrites `f2c_state.json`: clean stems → `PASS`,
  bad stems → `TODO`. Build+benchmark logs per attempt live in the bisect log dir.

Prerequisites:

- `build_nastran/f2c_state.json` with the current stem status
- `build_nastran/origin/` — generated pure-Fortran golden `.out` files (created
  by `edd_loop.py`; `find_bad_apples.py` passes it as `--baseline`, never the
  bundled `verification/` goldens)

## Related Skills

- `scripts_v2/edd/generic_builder.py` — Build a corpus from its protocol (prerequisite)
- `nastran95-debug` — Debug Fortran 77 compilation errors
- `f2c-error-to-test` — Extract minimal failing test cases from NASTRAN source

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
