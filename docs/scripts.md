# DeepF2C — Script Reference

> **Audience**: anyone invoking a deepf2c tool. Flag/usage tables for every
> script. The **rules** about using these tools live in
> `AGENTS.md → 🛠 Script Reference`; this file is the reference detail they link to.

## `config.json` Templates

`config.json` encodes the EDD flow:

| Key | Used by | Purpose |
|-----|---------|---------|
| `prompt.error_to_test` | `edd_loop.py --fix` (Phase 1) | Agent-only: investigate prod failure, produce minimal test case, commit |
| `prompt.error_to_test_baseline` | `edd_loop.py --fix` (Phase 1, baseline) | Agent-only: triage mixed-build failure with no attributable stem → locate culprit → produce test case |
| `prompt.tdd` | `scripts_v2/tdd_loop.py` / `deepf2c-tdd` | Inner loop TDD: run regression, fix src/, commit |
| `agent` | `agent_runner.py` | Agent profile array: `[{"name": "...", "args": [...]}, ...]`. `args` is the full command (first element = executable, `{prompt}` placeholder) |

The `error_to_test` template is used in the first phase of the `--fix` pipeline.
It is narrowly scoped to error-to-test extraction only — no `src/` changes, no TDD.
The `nastran` key has been removed (previously used by the old monolithic prompt).

Agent selection is configured once in `config.json["agent"]` — a list of named profiles (`opencode1`, `opencode2`, ...), each with a full command line in `args` (`{prompt}` is substituted by `agent_runner.py`). Scripts take an optional `--agent <profile>` flag; when omitted, the first profile is used.

## `scripts_v2/test.py` — Regression test suite

**Purpose:** Build Fortran + run deepf2c pipeline + build C++ + compare outputs via CTest.  
**Usage:** `python3 scripts_v2/test.py list|run|update|report [options]`
| Subcommand | Effect |
|------|--------|
| `list` | List discovered tests |
| `run [names...]` | Run selected tests (default: all) and save results |
| `update` | Run all configs and reconcile `todo_v2.yml` |
| `report` | Summarize saved results |
| `run --fc gfortran` | Filter by Fortran compiler (default: both ifort+gfortran) |
| `run -i 4` / `run -i 8` | Filter by integer size (default: both i4+i8) |
| `run --filter STR` | Only tests whose name contains STR |
| `run -j N` | Parallel jobs (default: 16) |
| `run --kind KIND` | Only run tests of one kind |
| `run -v` | Verbose output |
**Important:** `BLACKLIST` → do **NOT** touch. Results are saved in `tests/cache/results/`.

## `scripts_v2/tdd_loop.py` — Iterative test-driven repair loop

**Purpose:** Read `todo_v2.yml`, invoke the agent (profile from `config.json["agent"]` or `--agent`) to fix each item, run full regression via `scripts_v2/test.py run`, commit fix.
**Usage:** `python3 scripts_v2/tdd_loop.py [--agent PROFILE] [--entry ID] [--max-iterations N] [-j N]`
| Flag | Effect |
|------|--------|
| `--agent` | Agent profile name from `config.json["agent"]` (default: first profile) |
| `--entry ID` | Focus on one open entry |
| `--commit ID` | Manually record a verified commit |
| `--reopen ID` | Reopen a skipped entry |
| `--max-iterations N` | Global entry limit (default 100) |
| `-j N` | Parallel build jobs (default 16) |
**Flow:** Read `todo_v2.yml` → call agent to fix → run `python3 scripts_v2/test.py run` (all 4 configs) → commit src/ on PASS → repeat until empty.

## `scripts_v2/util/agent_runner.py` — Unified agent interface

**Purpose:** Build and run the agent command from `config.json["agent"]` profiles. Each profile's `args` is the full command (first element = executable, `{prompt}` = prompt text, `{continue}` = `--continue` when resuming a session). Used internally by `scripts_v2/tdd_loop.py`, `scripts_v2/edd_loop.py`, and `scripts_v2/test.py`.
**Usage (as library):** `from agent_runner import run_agent; run_agent(prompt)` — profile from `config.json`; `run_agent(prompt, agent="opencode2")` selects a profile.
**Also callable directly:** `python3 scripts_v2/util/agent_runner.py "prompt" [--agent opencode1]`

## `src/pipeline.py` — deepf2c transpiler pipeline

**Purpose:** Convert Fortran `.f` → C++ `.cpp`/`.h` through 9 pipeline stages.  
**Usage:** `python3 scripts_v2/run_pipeline.py <paths...> [options]`
| Flag | Effect |
|------|--------|
| `--config JSON` | Project config with `protocol`, `target_dir` |
| `--single FILE` | Single file mode (parent dir = project root) |
| `--int8` / `--real8` / `--fno-automatic` | Fortran flags |
| `--step S` / `--from-step S` / `--to-step S` | Run subset of stages |
| `--force / -f` | Re-run even if step already done |
| `--status` | Show current pipeline progress |
| `--clean` | Clean intermediate files |
**Pipeline stages:** discover → survey → preproc → parse → fallback → analyze → transform → generate → package  
**Generated C++ goes to:** `.f2c_output/` (or `--output-dir`).

## `scripts_v2/build_nastran_manual.sh` — Pure-Fortran NASTRAN build (bash)

**Purpose:** Build NASTRAN-95 from pure Fortran sources using explicit gfortran commands.  
**Usage:** `./scripts_v2/build_nastran_manual.sh [-r] [-c] [-b DIR]`
| Flag | Effect |
|------|--------|
| `-r / --release` | `-O2` build |
| `-c / --clean` | Remove build dir before starting |
| `-b / --build-dir DIR` | Output path (default: `build_nastran/manual_build`) |
**Output:** `<build_dir>/bin/nastran`  
**Flags:** `gfortran -g -w -fno-range-check -fno-automatic -fcray-pointer -fallow-argument-mismatch -fallow-invalid-boz` (debug) / add `-O2 ...` (release).

## `scripts_v2/edd/generic_builder.py` — Fortran & mixed Fortran/C++ build (Python)

**Path:** `scripts_v2/edd/generic_builder.py`
**Purpose:** ONE build for every corpus. A corpus is described by a private
PROTOCOL (a compile-database superset) plus the deployment facts a protocol
cannot carry, so this module knows nothing about the corpus beyond that data.
`edd_loop.py` reaches it through the seam (`scripts_v2/edd/builder_seam.py`),
which returns it for any config that declares a `protocol`. The three
per-corpus builders it replaced (`build_lapack.py`, `build_mystran.py`,
`build_nastran95.py`) are deleted.
**Usage:** `python3 scripts_v2/edd/generic_builder.py [-b DIR] [-j N] [--clean] [--mode debug|release] [--f2c-state PATH]`
| Key function | What it does |
|-------------|--------------|
| `_build_mixed(build_dir, f2c_state, jobs, fflags, cxxflags, clean, incremental, cpp_candidates_dir)` | Builds through `src/flat_cmake.py`: the stems whose state is PASS/WIP compile from their `.cpp` in `cpp_candidates/`, the rest from Fortran; produces the corpus's `binary_name`. |
| `_build_fort(build_dir, ...)` | Pure Fortran build. |
**Critical detail:** The build is generated from the protocol, so the set of compiled units is the corpus's declaration, not a directory scan.

## `benchmark.py` — NASTRAN Verification Benchmark

**Path:** `.github/skills/nastran95-benchmark/scripts/benchmark.py`  
**Purpose:** Run NASTRAN test cases, compare output vs baseline with fuzzy numerical matching.  
**Usage:** `python3 .github/skills/nastran95-benchmark/scripts/benchmark.py -x NASTRAN_EXE [-t TEST] [--timeout N] [--max-test-time N]`
| Flag | Effect |
|------|--------|
| `-x / --nastran-exe PATH` | Path to the NASTRAN binary (required) |
| `--test / -t PAT` | Test name or glob |
| `--timeout N` | Per-test timeout (default: 300) |
| `--max-test-time N` | Auto-fail after N wall-clock seconds |
| `--verbose / -v` | Show detailed diff |
| `--keep-temps` | Don't clean working directories |
**Architecture:**
- `find_tests(pattern)` → discovers tests from `verification/<name>/` subdirectories
- `run_nastran(inp_file, nastran_exe, work_dir, timeout)` → runs NASTRAN, returns `{ok, elapsed, reason, stderr, outputs}`
- `_compare_outputs(gen_text, base_text, rtol)` → tokenizes, normalizes floats, compares
- **BLACKLIST** → do NOT touch. User controls it.
- **Scratch** → `benchmarks/NASTRAN-95/scratch/`; cleaned before each test.
- **Restart chains** → `TEST_DEPENDENCIES` dict for tests needing prior `.sof1` files.
- Baseline `.out` files live in `verification/<name>/<stem>.out`.

## `edd_loop.py` — Production-Driven Incremental Replacement Engine

**Path:** `scripts_v2/edd_loop.py`
**Purpose:** A project-level automation tool driven by **real production codebases** (e.g. NASTRAN-95). Calls deepf2c externally to incrementally replace Fortran sources in a target project with their C++ translations, one file at a time. Each replacement is verified via build + benchmark before advancing. Primary action: `prod` (1-by-1 incremental replacement). The initial bulk `f2c` conversion is handled by the `convert` skill.
**Usage:** `python3 scripts_v2/edd_loop.py resume -c cfg.json [--fix] [flags]`
| Flag | Effect |
|------|--------|
| `--config / -c JSON` | Project config (required) |
| `--action / -a f2c\|prod` | Pipeline action(s) |
| `--reset` | Reset ALL stems to TODO |
| `--resume` | Resume from saved state |
| `--retry` | Reset non-PASS to TODO → resume. Implies `--resume`. |
| `--fresh` | Wipe target dir clean |
| `--keep-going / -k` | Continue after failures |
| `--fix` | Auto-fix failures on FAIL/DIFF/TIMEOUT via agent |
| `--agent` | Agent profile name from `config.json["agent"]` (default: first profile) |
| `--incremental / -i` | Preserve `.o` files |
| `--strategy clean\|overwrite\|rotate` | Build strategy (default: overwrite) |
**EDD loop flow:**
1. Read `f2c_state.json` from target dir
2. Build baseline (current PASS stems as C++, rest as Fortran) + benchmark
3. If baseline FAIL → abort
4. Pick next TODO stem → deepf2c → build → benchmark
5. If PASS → update state; if FAIL → mark as BUILD_FAIL/DIFF/TIMEOUT etc.
6. Repeat until all stems processed
**Critical:** `f2c_state.json` is the SYSTEM STATE — do NOT manually edit. `edd_loop.py` is the only valid updater.
