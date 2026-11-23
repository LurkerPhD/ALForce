# flow — the CMake-native test flow

`scripts_v2/test.py run` used to drive two independent staleness machines: CMake
decided when the Fortran reference was stale, and a content-fingerprint cache in
`scripts_v2/edd/runner.py` decided when a converted `.cpp` was stale. This
directory replaces both with **one dependency graph** that CMake/Ninja already
knows how to schedule.

```
<t>.f ─┬─> <t>_ref ────────────────────> gen/<t>/ref.txt        (golden)
       ├─> gen/<t>/<t>.cpp ─> <t>_cpp ─┐
       │                                 ├─> gen/<t>/verdict.txt
       └───────────── ref.txt ───────────┘   (run cpp, diff vs golden)
ctest <t>: assert verdict.txt == PASS
```

## The one idea: a verdict is a build artifact

Every test kind writes its outcome to `gen/<t>/verdict.txt` **during the build**:

| kind | producer of the verdict |
| --- | --- |
| e2e_single / e2e_multi | `verify.py` — run the C++ binary, diff against `ref.txt` |
| codegen_check / _multi | `make_verdict.py` — exit status of `f2c_check.py` |
| runtime | `make_verdict.py` — exit status of the probe |
| e2e_gen | `make_verdict.py` — exit status of the generator's own `check.py` |

A **unit** (pytest) test is deliberately NOT in this graph: a unit verdict is a
statement about `src/` right now, and a warm Ninja graph would prune it into a
held-over verdict. `edd.runner.run_all` — the one entry `test.py run` and the
edd/tdd gates call — runs the unit tests in-process via `_run_unit_test`, and
hands only the build tests to this flow.

The driver (`run.py`) therefore never *judges* anything: it builds, then reads the
artifacts. The full graph is configured once per compiler/width/test-root
combination; a subset run asks Ninja for only the selected per-test verdict
targets. It does not reconfigure CMake or change which tests the graph knows
about. A repeat run re-runs Ninja, which does nothing, and re-reads the same
files. That is the whole of "repeat `test.py run` does not re-run the Fortran
build/run".

## Why content-aware writing is the load-bearing trick

The transpiler always runs (`--force`), so it always rewrites its scratch output.
Ninja only looks at mtime. If the scratch `.cpp` were copied unconditionally,
every converted file's mtime would move and Ninja would rebuild the world on
every run.

`convert.py` closes that gap: it runs the pipeline into scratch, compares each
produced `.cpp`/`.h` **byte for byte** against what is already in `gen/`, and
copies only what differs. An unchanged result keeps its mtime, so Ninja prunes
the compile and the diff. `mtime` becomes a faithful proxy for `content` again,
and no fingerprint table is needed.

## What registers what

`CMakeLists.txt` globs every test kind and registers each through one function:

* `flow_add_e2e` — reference executable, conversion, C++ executable, golden, diff
* `flow_add_codegen_check` — conversion + a structural assertion
* `flow_add_runtime` — compile a probe; its exit status is the verdict
* `flow_convert` — the conversion edge, content-aware

An e2e source may have a sibling `<source>.branch` file containing additional
macro rows (`label|-DNAME[=VALUE] -DNAME(args)=replacement -UOTHER`). The flow
converts once, compiles that same generated C++ under every row, builds and runs
a matching Fortran reference per row, then aggregates all comparisons into the
stem's one verdict.
The sidecar participates in both configure and result fingerprints, so changing
the matrix cannot reuse a stale target graph or cached PASS.

`tests/cmake/alforce_test.cmake` includes the same `flow_cmake.cmake` module
this flow does, which provides the API the 297 `tests/e2e_multi/<name>/CMakeLists.txt`
directories call (`alforce_add_convert`, `alforce_setup`, `F2C_PROJ_ROOT`, …).
Those directories are unchanged, and — because the API is the flow's own
functions — a standalone project and the flow run the same engine rather than
two copies of it.

## Where the configuration lives

`run.py` maps the CLI's four configurations onto four build directories, and the
same directory names the original used (`build_test_v2_<i4|i8>_<fc>`), so on-disk
layout — reference binaries, `.mod` files, input samples — is unchanged.

An 8-byte configuration sets `INT8` **and** `REAL8` (the original runner turned
both on together): the reference is built with `-fdefault-integer-8
-fdefault-real-8`, so REAL(DOUBLE) stays 8 bytes and the conversion must agree.
The conversion gets both flags; the codegen **check** gets only `--int8`, which
is what the original passed and what selects its `CHECK` assertion variants.

## e2e_multi

Each `e2e_multi` directory builds its own targets and registers its own ctest.
To give those tests a verdict artifact without touching 297 files,
`flow_cmake.cmake` wraps each registered test at the end of the directory: it
runs **that test's own ctest invocation** at build time and records the result
in `gen/<t>/verdict.txt`. Running the test's ctest (rather than reconstructing
its command) is what keeps a bespoke checker, a stdin-fed case and a custom
working directory judged exactly as the directory meant.
