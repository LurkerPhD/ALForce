# AGENTS.md — test cases (`tests/`)

Rules for adding and maintaining reproduction cases. Repo-wide guidelines are in
[`../AGENTS.md`](../AGENTS.md); everything here is additional.

## TDD: no `src/` change without a failing case

**All ALForce modifications must originate from actual runtime errors encountered
in real use. Every fix starts with a minimal, committed test case.**

Before modifying ANY file under `src/`:

1. **Find the failure in actual use** — a build error, runtime crash, or DIFF from
   a real project's incremental conversion.
2. **Isolate a minimal test case** under `tests/` that meets ALL of:
   - ✅ Fortran version builds and runs correctly with gfortran/ifort, exits without error
   - ✅ Uses stdout/screen output to demonstrate whether the functionality is correct
   - ✅ Current ALForce fails on conversion, build, run, or DIFF for this case
   - ✅ The test can be a single `.f` file or a multi-file directory, as needed
3. **Commit the failing test case alone** — `git add tests/<name>.* && git commit -m "gap: <description>"`
4. **Only then modify `src/`** — changes must be limited to making the newly-added
   test PASS. Before committing the fix, run the semantic-authority check in
   [`src/AGENTS.md`](../src/AGENTS.md): the fix must read from the structure that
   defines the behavior, not a proxy that merely agrees with the test. Never
   directly modify the external project files that triggered the discovery.
5. **Full regression** — `python3 scripts_v2/test.py run` must show 0 FAIL, 0 new DIFF.
6. **Commit the fix separately** from the test case.

**Rationale:** This ensures every fix is general, verifiable, and prevents
regressions. Without a committed test, a "fix" is just speculation.

### A case must be able to tell right from wrong

A case that cannot distinguish a correct fix from an incorrect one is not a case:

- **A read-only case cannot test an association.** If the semantics being pinned
  are "writes through this name reach that storage", the case must WRITE and then
  check the target. A copy and an association produce identical output under
  reads alone, so a read-only case passes for both and pins nothing.
- **A case whose only observable is "the run got further" pins nothing.** Assert
  the value the construct must produce, not that execution reached the next line.
- **A check that cannot fail is not a check.** Verify a new assertion fails
  before the fix and passes after.

### Runtime performance fixes: `gap` -> `fix` via `tests/perf/`

Runtime efficiency issues follow the exact same two-commit `gap:` → `fix:`
workflow as correctness bugs, except the minimal reproduction is a standalone
Fortran micro-benchmark under `tests/perf/perf_<name>.f`:

1. **Locate the hotspot and isolate it in `tests/perf/perf_<name>.f`** (plus
   any companion runtime/unit probe under `tests/` if concurrency or invariants
   need pinning). Measure it with `python3 scripts_v2/test_perf.py` and confirm
   it reproduces the bottleneck in the same direction and magnitude **before**
   any `src/` edit.
2. **Commit the reproduction alone** — `gap: perf_<name> — <reason>` touching
   only `tests/perf/perf_<name>.f` (and companion `tests/` probes), recording
   the baseline `wall|cyc` ratio.
3. **Only then modify `src/`**, verify the micro-benchmark improvement via
   `scripts_v2/test_perf.py`, pass the full 4-config regression
   (`python3 scripts_v2/test.py run`, `0 FAIL, 0 DIFF`), and verify the
   full-corpus ABAB ratio via `scripts_v2/corpus_perf.py`.
4. **Commit the fix separately** — `fix: perf_<name> — <reason>` touching only
   `src/` files.

### One commit, one layer

A single commit must never mix test cases and `src/` fixes:

- `gap: <stem> — <reason>` — only `tests/gap_{stem}*` files
- `fix: <stem> — <reason>` — only `src/` files
- `gap: perf_<name> — <reason>` — only `tests/perf/perf_<name>.f` (and companion `tests/` probes)
- `fix: perf_<name> — <reason>` — only `src/` files

## Running tests

All test verification — single case or subset — MUST go through `test.py`. Never
write a self-made batch convert/compile/diff loop. Manual compile-and-run of
generated code is allowed only as an intermediate diagnostic, never as the
regression gate.

```bash
python3 scripts_v2/test.py run                     # all 4 configs
python3 scripts_v2/test.py run <test_name>         # one case
python3 scripts_v2/test.py run --filter <substr>   # by name
python3 scripts_v2/test.py run -i 4                # 4-byte integers only
python3 scripts_v2/test.py run -i 8                # 8-byte integers only
python3 scripts_v2/test.py report                  # summarize saved results (run syncs state.db)
python3 scripts_v2/test.py report                  # summarize saved results

python3 -m pytest tests/unit -q                    # unit tests (never cached)
```

`-i 4` selects the 4-byte integer config only; parallelism has no switch —
`test.py` always uses every logical core. Default C++ compiler is **g++**. Cached
Fortran outputs live at `tests/cache/<name>_{FC}_{mode}.txt`.

The test system's mechanics — CMake registration, the three targets per case, the
diff algorithm, the four configurations, the cache — are in
[`../docs/testing.md`](../docs/testing.md). Full flag reference:
[`../docs/reference/scripts.md`](../docs/reference/scripts.md).

## Two rules that are not mechanical

- **Unit tests are never cached.** A unit verdict is a statement about `src/` right
  now; holding over a stored PASS on a `.py` file is a held-over result, not a
  measurement.
- **A case's class is decided by what it ASSERTS, not by how it runs.** Two cases
  exercising the same mechanism answer different questions if they assert
  different things.

## Never relax the acceptance criteria

- Do not relax timeout thresholds (`--timeout`, `--max-test-time`, benchmark timeouts).
- Do not weaken PASS criteria — accepting TIMEOUT or DIFF as "good enough" is a
  relaxation.
- Do not change test or benchmark infrastructure parameters without explicit
  authorization from the author.
- A corpus's acceptance plan must always show `FAIL: 0`, with `TOTAL` equal to the
  number of cases the plan DISCOVERS — never a pinned literal, and never a case
  silently skipped because it could not be run.
- If a constraint seems overly strict, **ask the author** rather than assuming it
  can be relaxed.

## Do not touch

- **`gap_*.f` are known-unsupported patterns** — do not fix them.
- **`tests/blacklist.json` — never modify.** The user controls it exclusively: do
  not edit, comment/uncomment, or add/remove entries.

## Report what is true, not what pleases

The root [`AGENTS.md`](../AGENTS.md) §3 states this in full. It matters most
here, because a verdict is the thing everyone downstream trusts:

- **Never open with agreement, and never soften a finding** to match what the
  reader appears to want. "It would go green if the criterion were looser" is a
  finding to report, never a change to make on your own initiative.
- **A stem whose reference build failed has no valid golden.** Say that, with
  the reference's own exit status as evidence — do not quietly reclassify it as
  a pass, and do not reclassify our failure as its consequence.
- A later measurement beats an earlier statement: retract the old one out loud.
