# ALForce — Script Reference

> **Audience**: anyone invoking a alforce tool. Flag/usage tables for every
> script. The **rules** about using these tools live in
> `AGENTS.md → 🛠 Script Reference`; this file is the reference detail they link to.

## `config.json` Templates

`config.json` encodes the EDD flow:

| Key | Used by | Purpose |
|-----|---------|---------|
| `prompt.error_to_test` | `edd_loop.py --fix` (Phase 1) | Agent-only: investigate prod failure, produce minimal test case, commit |
| `prompt.error_to_test_baseline` | `edd_loop.py --fix` (Phase 1, baseline) | Agent-only: triage mixed-build failure with no attributable stem → locate culprit → produce test case |
| `prompt.tdd` | `scripts_v2/tdd_loop.py` / `alforce-tdd` | Inner loop TDD: run regression, fix src/, commit |
| `agent` | `agent_runner.py` | Agent profile array: `[{"name": "...", "args": [...]}, ...]`. `args` is the full command (first element = executable, `{prompt}` placeholder) |

The `error_to_test` template is used in the first phase of the `--fix` pipeline.
It is narrowly scoped to error-to-test extraction only — no `src/` changes, no TDD.
The `nastran` key has been removed (previously used by the old monolithic prompt).

Agent selection is configured once in `config.json["agent"]` — a list of named profiles (`opencode1`, `opencode2`, ...), each with a full command line in `args` (`{prompt}` is substituted by `agent_runner.py`). Scripts take an optional `--agent <profile>` flag; when omitted, the first profile is used.

## `scripts_v2/test.py` — Regression test suite

**Purpose:** Build Fortran + run alforce pipeline + build C++ + compare outputs via CTest.  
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

## `src/pipeline.py` — alforce transpiler pipeline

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
| `_build_mixed(build_dir, f2c_state, jobs, fflags, cxxflags, clean, incremental, cpp_candidates_dir)` | Builds through `scripts_v2/flat_cmake.py`: the stems whose state is PASS/WIP compile from their `.cpp` in `cpp_candidates/`, the rest from Fortran; produces the corpus's `binary_name`. |
| `_build_fort(build_dir, ...)` | Pure Fortran build. |
**Critical detail:** The build is generated from the protocol, so the set of compiled units is the corpus's declaration, not a directory scan.

## `scripts_v2/edd/bench_cli.py` — run a corpus's acceptance plan

**Path:** `scripts_v2/edd/bench_cli.py`
**Purpose:** Run the verification a corpus declares for itself, and report the
verdict.  This replaces the three per-corpus benchmark programs
(`benchmark.py`, `benchmark_mystran.py`, `benchmark_lapack.py`): the facts they
hardcoded — how the corpus is run, what its inputs are, which lines are
volatile, how much numeric slack it allows, which cases restart from which —
are now DATA in the corpus's own plan.
**Usage:** `python3 -m scripts_v2.edd.bench_cli <build_dir> [--case ID] [--list] [-x EXE] [-b ORIGIN] [-j N]`

| Flag | Effect |
|------|--------|
| `build_dir` (positional) | The build tree holding `verification_plan.json` |
| `--case / -t ID` | Run only this case (repeatable). Its restart prerequisites are included automatically. |
| `--list` | Print the cases the plan discovers, and stop |
| `--exe / -x PATH` | The binary under test (default: `<build>/curr/bin/<product>`, then `<build>/bin/<product>`) |
| `--origin / -b PATH` | The golden origin (default: `<build>/origin_release`) |
| `--jobs / -j N` | Parallelism for a suite run (default: every logical core) |

**Exit status:** 0 when the plan's own summary is met, 1 when it is not, 2 on a
crash.  Callers that branch on the status — `isolate_stem_check.py`,
`build_nastran_manual.sh` — rely on this.

**The plan it reads** — `benchmark/<NNN>-<name>/verification_plan.json`, the
numbered corpus folder the plan is captured into (see the `onboard-project`
skill in the `ALCorpora` submodule, the PDD layer).  It sits BESIDE the
protocol and the checkout, which is what lets a corpus travel: the plan
spells the corpus's own paths `${CORPUS}/...` and the produced ones
`${TREE}/...`, and the config declares both roots, so a corpus copied
elsewhere reads its plan unchanged.  Untracked (`.gitignore` ignores
`benchmark/`) — the checkouts are large and regenerated by setup:

| Field | Meaning |
|-------|---------|
| `target` | `{kind: product, product: <name>}` (an executable) or `{kind: tree}` (a build tree) |
| `cases` | Where cases come from: `one_per_dir` / `case_list` / `build_system_tests` |
| `inputs` | What is staged into the case's work dir: `input_only` or `case_dir` |
| `staging` | The corpus's own preparation, a closed vocabulary of ops: `env`, `mkdir`, `symlink`, `substitute`, `alias` |
| `run` | `process` (argv template, accepted exit codes, per-case budget) or `suite` (the build system's runner) |
| `produced` | The artifacts this run writes, named against `{work}` |
| `golden` | `reference_run` (the reference instance run through THIS plan) or `none` (self-verifying, stamped) |
| `assertions` | `artifact`, `text_lockstep`, `self_report`, `metric`, `field_assertion` |
| `chains` | Restart chains: `order` (what precedes what) plus `carry` (which artifact is handed forward) |
| `summary` | `require_zero` and `require_min`. A plan with no `require_min` is REFUSED — a run with no checks behind it must not read as clean. |

**The mechanism it drives** — `alcorpora.verify.suite`: the only code that
turns a plan into a run.  The comparison primitives live in
`alcorpora.verify.compare` (with the corpus's rules passed in), and
`scripts_v2/util/f2c_diff.py` delegates to them.

**Corpus-side input.**  What a reference harness knows that the corpus tree
does not state machine-readably — restart chains, the preparation facts, the
volatile-line and tolerance declarations — is established during onboarding
and recorded IN the corpus's own plan and protocol (`prepare` ops, `chains`,
the assertion rules), not in a side file.  A corpus that needs a one-time
patch (a dependency revision, a build-system setting) carries it as a
`prepare` op in the protocol, each with its own `check` so it is applied at
most once.

## `edd_loop.py` — Production-Driven Incremental Replacement Engine

**Path:** `scripts_v2/edd_loop.py`
**Purpose:** A project-level automation tool driven by **real production codebases** (e.g. NASTRAN-95). Calls alforce externally to incrementally replace Fortran sources in a target project with their C++ translations, one file at a time. Each replacement is verified via build + benchmark before advancing. Primary action: `prod` (1-by-1 incremental replacement). The initial bulk `f2c` conversion is handled by the `convert` skill.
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
4. Pick next TODO stem → alforce → build → benchmark
5. If PASS → update state; if FAIL → mark as BUILD_FAIL/DIFF/TIMEOUT etc.
6. Repeat until all stems processed
**Critical:** `f2c_state.json` is the SYSTEM STATE — do NOT manually edit. `edd_loop.py` is the only valid updater.
