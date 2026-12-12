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
python3 scripts_v2/test.py update                 # run + regenerate todo_v2.yml
python3 scripts_v2/test.py report                 # summarize saved results

python3 scripts_v2/run_pipeline.py <path>         # convert Fortran → C++
python3 scripts_v2/edd_loop.py resume -c <config>.json
python3 scripts_v2/edd_loop.py stop -c <config>.json
python3 scripts_v2/tdd_loop.py                    # backend from config.json["agent"]
python3 scripts_v2/find_bad_apples.py -c <config>.json
python3 -m scripts_v2.edd.bench_cli <corpus>      # a corpus's acceptance plan
                                                  #   --case ID | --list | -x <exe>

# Temporal orchestration & domain-store CLI (scripts_v2/alforce_cli.py)
python3 scripts_v2/alforce_cli.py server up|down|status
python3 scripts_v2/alforce_cli.py worker
python3 scripts_v2/alforce_cli.py run <edd|tdd|fix|bisect> -c <config>.json
python3 scripts_v2/alforce_cli.py resume <edd|tdd|fix|bisect> -c <config>.json
python3 scripts_v2/alforce_cli.py stop            # graceful stop at next unit boundary (exit 76)
python3 scripts_v2/alforce_cli.py abort           # cancel active unit, salvage patch, revert
python3 scripts_v2/alforce_cli.py status [--json] # one-shot snapshot from state.db
python3 scripts_v2/alforce_cli.py watch           # live read-only Rich dashboard
python3 scripts_v2/alforce_cli.py db import|export|check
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
test build_*/cpp_candidates/<stem>.cpp -nt src/passes/pipeline_def.py && echo current || echo stale
ls -lt build_*/cpp_candidates/_pipeline_done
```

If `edd_loop.py` triggered a rebuild (you'll see "alforce .py modified → purging
cpp_candidates"), it already handled the update. When investigating a BUILD_FAIL
or a DIFF, check timestamps before speculating about version mismatches.

**`<repo>/.alforce/state.db` (SQLite, WAL) is the single source of truth for
all non-git harness state** (stem statuses, todo entries, fix attempts,
unit checkpoints, and event stream). `todo_v2.yml` and `<target>/f2c_state.json`
are **read-only atomic exports** generated from `state.db` for human, agent,
and external-tool consumption — never edit them directly and never assume edits
to them are read back. Use `python3 scripts_v2/alforce_cli.py db check` to
verify consistency, `db export` to regenerate exports, or `edd_loop.py reset`
to reset a corpus.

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
