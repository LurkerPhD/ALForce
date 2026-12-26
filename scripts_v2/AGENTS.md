# AGENTS.md — the harness (`scripts_v2/`)

Rules for changing, and for using, the flow engines. Repo-wide guidelines are in
[`../AGENTS.md`](../AGENTS.md); everything here is additional.

The operating procedure for each loop (EDD's per-stem clean-transaction cycle,
its invariants, commit scoping, `config.json` templates) is
[`../docs/project/workflows.md`](../docs/project/workflows.md). Change the flow
there first, then the code.

## Scripts you run from this directory

```bash
python3 scripts_v2/test.py run                    # full regression, all 4 configs
python3 scripts_v2/test.py run <test_name>        # one case
python3 scripts_v2/test.py run --filter <substr>  # by name
python3 scripts_v2/test.py run -i 4               # 4-byte integers only
python3 scripts_v2/test.py run -i 8               # 8-byte integers only
python3 scripts_v2/test.py report                 # summarize saved results

python3 scripts_v2/run_pipeline.py <path>         # convert Fortran → C++
python3 scripts_v2/edd_loop.py resume -c <config>.json
python3 scripts_v2/edd_loop.py stop -c <config>.json
python3 scripts_v2/tdd_loop.py                    # backend from config.json["agent"]
python3 scripts_v2/find_bad_apples.py -c <config>.json
python3 scripts_v2/corpus_perf.py -c <config>.json [--profile simple|detailed]
python3 scripts_v2/corpus_perf.py --history [--corpus <name>] [--limit N]
python3 ALCorpora/bench.py plan <benchmark-dir>   # check the acceptance plan
python3 ALCorpora/bench.py cases <benchmark-dir>  # list discovered case IDs

# Temporal orchestration & domain-store CLI (scripts_v2/alforce_cli.py)
python3 scripts_v2/alforce_cli.py server up|down|status   # temporal + worker + monitor + mcp stack
python3 scripts_v2/alforce_cli.py worker [--daemon]
python3 scripts_v2/alforce_cli.py monitor [--daemon|--once]
python3 scripts_v2/alforce_cli.py mcp [--daemon]
python3 scripts_v2/alforce_cli.py run <edd|tdd|fix|bisect> -c <config>.json
python3 scripts_v2/alforce_cli.py resume <edd|tdd|fix|bisect> -c <config>.json
python3 scripts_v2/alforce_cli.py stop            # graceful stop at next unit boundary (exit 76)
python3 scripts_v2/alforce_cli.py abort           # cancel active unit, salvage patch, revert
python3 scripts_v2/alforce_cli.py status [--json] # one-shot snapshot from state.db
python3 scripts_v2/alforce_cli.py watch           # live read-only Rich dashboard
python3 scripts_v2/alforce_cli.py issues add|list|show|update|close  # parallel issue tracker
python3 scripts_v2/alforce_cli.py db check
python3 scripts_v2/alforce_cli.py db init          # new DB only, after an authorized reset
```

`edd_loop.py`, `tdd_loop.py`, and `find_bad_apples.py` are thin Temporal clients
driving `EddWorkflow`, `TddWorkflow`, and `BisectWorkflow` by default (CPython
3.12 `python3`; `pypy3` is not used). `-i 4` selects the 4-byte integer config
only. Parallelism has no switch — `test.py` always uses every logical core.

Full flag reference for every script:
[`../docs/reference/scripts.md`](../docs/reference/scripts.md).

## DO NOT REIMPLEMENT

**Never write an ad-hoc build/run script.** These tools handle the edge cases,
flag combinations and error recovery that a hand-rolled loop gets wrong. In
particular, all test verification — single case or subset — MUST go through
`test.py`; a self-made batch convert/compile/diff loop is forbidden.

**`rebuild_from_archive.py` is the ONLY supported way to build a version that is
not the current tree.** Three traps it exists to prevent — each was learned from
a silent failure, and each produces a *plausible but wrong* binary:

* **`--cpp-candidates` only takes effect WITH `--f2c-state`.** Given alone,
  `main()` takes the pure-Fortran path and produces a pure-Fortran binary with no
  error.
* **The generated tree must be in subdirectory layout, not flat**, or every stem
  logs "*.cpp not found" and silently falls back to Fortran.
* **A build outside the checkout must repoint its runtime include path** via
  `edd/generic_builder.py --project-root <dir>`, or it compiles against this
  checkout's `src/` and is not the archived binary.

Verify a rebuilt binary by size (~21MB C++ vs ~6MB Fortran) and
`nm -C | grep -c 'f2c::'` — never by "it built".

Usage: [`../docs/reference/scripts.md`](../docs/reference/scripts.md); the
archiving model: [`../docs/performance.md`](../docs/performance.md) §5.

## Never assume generated code is stale

**Check timestamps before claiming code is outdated.** The pipeline and the edd
loop regenerate `.cpp`/`.h` into `cpp_candidates/` whenever `src/` changes. If
`cpp_candidates/<stem>.cpp` is newer than everything in `src/`, the generated
code is current — do not suggest re-running the pipeline.

```bash
test build_*/cpp_candidates/<stem>.cpp -nt src/alforce/passes/pipeline_def.py && echo current || echo stale
ls -lt build_*/cpp_candidates/_pipeline_done
```

If `edd_loop.py` triggered a rebuild (you'll see "alforce .py modified → purging
cpp_candidates"), it already handled the update. When investigating a BUILD_FAIL
or a DIFF, check timestamps before speculating about version mismatches.

## Orchestration and dashboard invariants

Keep this file current when changing the harness. Update the workflow document
first for flow changes. In the same change, check the commands here against
CLI help and update the relevant tests and operating instructions.

- `<repo>/.alforce/state.db` is the authority for stems, todo entries, attempts,
  checkpoints, benchmark runs and events. Use Store transactions for writes.
  Never repair production rows with ad hoc SQL. Use `status`, `watch` and
  `db check` for inspection. After archiving an inactive database, use `db init`
  to bound crash backfill to commits after the new run’s starting HEAD. A normal `test.py run` syncs the todo table.
- Resolve the owning checkout on the CLI for run and resume so top-level
  workflow entry and exit records are always enabled. Carry the same explicit
  database path through child workflows, verification
  and recovery. Derive the default from the owning checkout. Temporary repos
  and test servers must have isolated stores and process lifetimes, including
  cleanup after abrupt test termination.
- For background production workflows, keep the 4-service stack running via
  `server up` (`temporal`, `worker --daemon`, `monitor --daemon`, and
  `mcp --daemon` on `http://127.0.0.1:7234/mcp`).
  The monitor persists deduplicated `alerts` in `state.db`, and the Supervisor
  consumes them through MCP (`get_health`, `get_alerts`, `get_workflow_status`,
  `get_agent_trace`, `get_agent_usage`, `get_productivity`,
  `get_incident_evidence`, `ack_alert`, `resolve_alert`, `get_issues`,
  `create_issue`, `update_issue`, `close_issue`, `stop_workflow`,
  `abort_workflow`). Confirm new commits, failure patterns and measured progress
  against logs. A live heartbeat or a Temporal completion alone cannot establish
  success. Audit the workflow exit and four configurations before advancing.
  Require both zero open entries and zero pending tests. Discovery without a
  result produces `pending`, never a dispatchable failure. Only measured results
  or explicit case registration may change this into a repair request. Monitor
  inspection must be detached and independent of worker or agent client
  lifetimes. Never commit or restart the worker during an agent unit.
- Keep each unit execution separate. Start with an insert and finish by its
  execution ID. Use completed rows for idempotency. Standalone TDD has global
  scope unless given a corpus. Use Claude unless explicitly directed otherwise.
- Normalize the corpus before building unit keys. Keep workflow decisions
  deterministic. Resolve configuration on the client or in activities.
  Persist parent identifiers, stage and outcome at the source.
- Recheck conversion failures against the current Store and generated product
  before spending an attempt and when extraction yields no test. A fallback
  stub is not a translation. Rescan after a stale request or reconversion.
  Reconcile a stale failure to TODO during the scan only when the current
  product and pipeline verdict agree. Never invent a gap case to satisfy extraction.
- Conversion exit checks must preserve stem rows and retry counts. Full
  regression must compare actual queue states, including newly broken tests,
  even when two updates have the same timestamp.
- On cancellation or crash, preserve staged and unstaged changes. Only restore
  tracked files clean at agent entry under the owning scope (`tests/` for
  extraction or test repair, `src/` for compiler fixes). Keep new files.
  If ownership or HEAD is uncertain, salvage only. Never reset the whole
  checkout. No orphan means no crash rollback.
- Strict 3-layer boundary for dashboard and workflow-tree data:
  - **Source of truth (`orch/` + `state.db`)**: All workflow and unit hierarchy
    (`parent_workflow_id`, `parent_unit_key`, slice/depth/outcome metadata in
    `result_json`) MUST originate in `orch/` and be persisted natively in
    `state.db`.
  - **Projection (`edd/projection.py`)**: Read-only queries and faithful tree
    assembly strictly from DB parent columns (`parent_workflow_id`,
    `parent_unit_key`). Never invent synthetic container nodes, re-parent
    heuristically, or reconstruct workflow-specific structure in projection.
  - **Presentation (`edd/watch.py`)**: Strictly a thin translation layer —
    format projected nodes and fields into UI text/layout verbatim. Never
    adjust tree structure (no synthesizing, re-parenting, reordering, or
    filtering nodes) and never inspect child units for business semantics.
  Show separate conversion, C++
  build and runtime bars per corpus. Exclude the baseline and never count
  the global todo queue as corpus progress. Invalidate prior build evidence
  when conversion restarts. Show the latest agent usage report with its
  timestamp and unit key. Claude reports at the end of a call. Do not treat
  it as live usage or add cumulative snapshots. Preserve missing values and
  distinguish them from zero. Use `status --json` field `latest_agent_usage`. Test parent and child control
  signals as well as unrelated workflows. Run the following before commit.

```bash
python3 scripts_v2/util/check_watch_presentation_only.py
python3 scripts_v2/util/check_harness_invariants.py
python3 scripts_v2/util/check_type_checking_runtime.py $(find scripts_v2 -name "*.py" | sort)
ruff check scripts_v2/
python3 -m pytest -q scripts_v2/tests/
```

## Efficiency

The acceptance line, the A/B measurement rules, the fixed `-falign-functions=64`
policy, and the archiving/replay model are all in
[`../docs/performance.md`](../docs/performance.md). Two obligations that are
easy to forget (they are stated in full there):

- **`all_pass` is a rolling tag, and moving it forward is an obligation.** Once a
  commit measures stably within `current / all_pass <= 1.02`, run
  `git tag -f all_pass <rev>`.
- **Never narrow the alignment policy** to named files, libraries or CMake
  targets. It applies to the whole program, including the pure-Fortran reference.

## Never change compiler/platform flags speculatively

**Compiler flags are a design constraint, not a knob to tweak.** They are set in
this directory (`DEFAULT_MODE_FLAGS` in `edd/generic_builder.py`, `policy_flags`
in each corpus config, `flow/flow_cmake.cmake`) and in `tests/CMakeLists.txt`.

- Fortran flags (`-O2`, `-g`, `-i8`, `-r8`, `-fno-automatic`, …) affect numerical
  output, page ordering and ABI compatibility.
- Changing any of them — Fortran, C++, or linker — without first verifying the
  impact on ALL benchmark tests is forbidden.
- If a change seems necessary: run the full benchmark suite on the current flags
  first, change, then re-verify. Document the change with both result sets.
- `-falign-functions=64` is fixed policy, not a tunable — see §Efficiency.

## Performance claims need a benchmark

A performance claim additionally requires an isolated micro-benchmark that
reproduces the effect with the same direction and roughly the same magnitude,
plus the full-corpus A/B confirming the fix moves the real number. A plausible
story about the code is not a cause (see root `AGENTS.md` §3).

## Report what is true, not what pleases

The root [`AGENTS.md`](../AGENTS.md) §3 states this in full. In this directory
it has a sharp edge, because the harness is where a number is produced:

- **A self-written build/run loop is not a measurement.** If a number did not
  come from `test.py` (or from `ninja -n` / a verdict file), say so when you
  report it, and never present it as the gate's answer.
- **Never open with agreement, and never soften a finding** to match what the
  reader appears to want — least of all about a flag, a threshold, or a
  verdict.
- A later measurement beats an earlier statement: retract the old one out
  loud.
