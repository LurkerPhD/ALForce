# Build-Flag Markers, 4-Config Fortran Baseline, and Legality Criteria

## Build-Flag Markers — Align the Case With Test-Suite Flags

Some Fortran constructs only fail (or only pass) under specific compiler flags.
The test suite (`scripts_v2/flow/flow_cmake.cmake:387`, `tests/cmake/alforce_test.cmake`)
applies **per-test markers** declared as header comments in the `.f` file.
**Decide marker needs at extraction time** — a DIFF caused by a missing flag is NOT
an alforce bug and cannot be fixed in `src/` later.

### Supported markers

| Marker comment | Effect |
|----------------|--------|
| `C NEEDS_FNO_AUTOMATIC` | Fortran compile adds `-fno-automatic` (gfortran) / `-save` (ifort); alforce pipeline adds `--fno-automatic` |
| `C NEEDS_NO_PREPROCESS` | `Fortran_PREPROCESS OFF` (Hollerith constants spanning continuations) |
| `C NEEDS_FIXED_FORMAT` | `-ffixed-form` / `-fixed` (.f90 files using fixed-format features) |
| `C NEEDS_NO_IMPLICIT_SAVE` | `-fautomatic` override (PURE + `-fno-automatic` incompatible) |
| `C NEEDS_NO_INIT_ZERO` | Omit zero-initialization flags (`-finit-local-zero` / `-zero`) when testing explicit uninitialized/NAN semantics |
| `C NEEDS_FNO_INLINE` | Per-file `-fno-inline` on gfortran (for existing alias-violating reference cases) |
| `C NEEDS_BOUNDS_CHECK` | Per-file `-fbounds-check` on gfortran |

### The `-fno-automatic` trap (most common cause of false DIFFs)

The extraction helper `scripts_v2/util/verify_gap.sh` compiles the Fortran
reference with a **global** `-fno-automatic` (FFLAGS line 14), but the test
suite's `FORT_BASE` does **not** include it (removed in commit 71fbdc21;
now per-test via markers). `-fno-automatic` makes local storage static and
**zero-initialized**; without it, uninitialized locals / EQUIVALENCE groups
are stack garbage (UB).

So a case whose Fortran reference **reads uninitialized storage** behaves
differently between verify_gap.sh and the suite:

- verify_gap.sh: reference outputs deterministic zeros → looks PASS
- suite (no marker): reference outputs random garbage → permanent DIFF
  that no `src/` fix can remove (see `gap_equiv_scalar_array_overlay`)

**Must add `C NEEDS_FNO_AUTOMATIC` when the case depends on zero-initialized
storage:** uninitialized local variables/arrays being read, EQUIVALENCE group
storage read before any write, or implicit SAVE accumulation across calls.

**Detection:** compile the reduced Fortran twice (with and without
`-fno-automatic`) and run both. If outputs differ → the case depends on the
flag → add the marker. Verify the suite's actual flags by reading
`tests/cmake/alforce_test.cmake` before finalizing the case.

### Verification must use the suite, not `verify_gap.sh`

`verify_gap.sh` is diagnostic only — its flags differ from the suite. The
final FAIL check for a new case must run through the same entry the suite uses:

```bash
python3 scripts_v2/test.py run --no-sync --filter <name> 2>&1 | grep -E 'FAIL|DIFF'
```

If the suite shows PASS (or an irreproducible DIFF), re-check the markers
before concluding the case is invalid.

### 4-Config Fortran Baseline (mandatory for e2e)

A legal e2e case's Fortran reference must behave identically under **all 4
suite configs** (`gfortran`/`ifort` × `i4`/`i8`): compile + run cleanly, exit 0,
self-check prints PASS, and **stderr must be empty** (no compiler-runtime
diagnostics such as gfortran's `Note: ... IEEE_DENORMAL`). The suite diff
harness (`scripts_v2/util/f2c_diff.py`) appends stderr to the reference
output, so any stderr noise becomes a permanent 1-line DIFF that no `src/`
fix can remove.

Verify with the suite's exact flags (`tests/cmake/alforce_test.cmake`
`FORT_BASE`, plus marker flags, `-J /tmp/f2c_mod_$$` when modules are used,
and `-i8`/`-fdefault-integer-8`):

```bash
source /opt/intel/oneapi/setvars.sh 2>/dev/null  # ifort environment
GF="-std=legacy -fcray-pointer -fallow-argument-mismatch -fallow-invalid-boz -fdec -finit-character=32 -finit-local-zero -fPIE"
IF="-zero -fpscomp:general -assume:byterecl -w -fPIE"
mkdir -p /tmp/f2c_mod_$$
# Append per marker: NEEDS_FNO_AUTOMATIC -> gfortran -fno-automatic / ifort -save
for cfg in "gfortran $GF -fno-automatic -J /tmp/f2c_mod_$$" \
           "gfortran $GF -fno-automatic -fdefault-integer-8 -J /tmp/f2c_mod_$$" \
           "ifort $IF -save -module /tmp/f2c_mod_$$" \
           "ifort $IF -save -i8 -module /tmp/f2c_mod_$$"; do
    set -- $cfg; fc=$1; shift
    $fc "$@" tests/<name>.f -o /tmp/t_$fc 2>/tmp/build.log || { echo "BUILD FAIL: $cfg"; exit 1; }
    /tmp/t_$fc >/tmp/run.out 2>/tmp/run.err
    grep -q "PASS" /tmp/run.out || { echo "SELF-CHECK FAIL: $cfg"; exit 1; }
    [ -s /tmp/run.err ] && { echo "STDERR NOISE: $cfg — $(cat /tmp/run.err)"; exit 1; }
done
rm -rf /tmp/f2c_mod_$$
```

All 4 must pass. If one compiler family fails while the other passes, the
difference is **compiler float/runtime behavior, not alforce** — redesign the
case to be compiler-independent (see below), or (only for a **real-source**
compiler divergence, never a self-inflicted one) record it in `tests/blacklist.json`.

### Compiler float-environment traps (self-inflicted DIFFs)

Do **not** build a case whose verification depends on compiler float environment quirks:

- **Denormal values**: gfortran prints `Note: ... IEEE_DENORMAL` on stderr at
  exit (permanent harness DIFF); ifort `-O3` flushes denormals to zero (FTZ),
  flipping comparisons like `B .NE. 0.0` from true to false. A bit-pattern
  reinterpretation check (`EQUIVALENCE (I,XI)` then compare `B=XI` against 0)
  is compiler-dependent and thus **not a legal case**.
- **Use compiler-independent assertions** for the same semantics: e.g. verify
  storage sharing with two INTEGER members of one EQUIVALENCE group
  (`EQUIVALENCE (I,J)`, write `I`, check `J`) — stable on both compilers,
  both integer widths, no stderr.

The rule: **a legal e2e case must prove the alforce bug, not the compiler's
float environment.** If the case cannot be made compiler-independent, it is
not an alforce gap.

## What Is a Legal Minimal Test Case

Validity criteria are **format-specific**. Pick the format per the ladder in
[`SKILL.md`](../SKILL.md), then satisfy that format's criteria.

**e2e formats (`e2e_single` / `e2e_multi`)** — valid when ALL of:

| # | Criterion | Check |
|---|-----------|-------|
| 1 | Fortran compiles and runs under **all 4 suite configs** | `gfortran`/`ifort` × `i4`/`i8` each compile+run: exit 0, self-check PASS, **empty stderr** |
| 2 | Output visually indicates correctness | stdout includes a self-check: compare computed result against expected value, then print `"OK"`/`"FAIL"` or actual vs reference |
| 3 | alforce fails somewhere | `python3 scripts_v2/test.py run --no-sync --filter <name>` shows FAIL or DIFF |
| 4 | Standalone | Has `PROGRAM` entry point (or all needed modules in the directory) |
| 5 | Delivery | Automated mode: leave **untracked** under `tests/`; orchestration (`u_et_commit_gap`) commits. Agent runs NO git write command |

**codegen_check format** — valid when ALL of:

| # | Criterion | Check |
|---|-----------|-------|
| 1 | Declares `C CODEGEN_CHECK` | marker comment in the `.f` header |
| 2 | Encodes the EXPECTED behavior | at least one `C CHECK: <pattern>` that the **current** pipeline violates |
| 3 | alforce fails the check now | `python3 scripts_v2/test.py run --no-sync --filter <name>` shows FAIL |
| 4 | Provenance + root-cause comment | header traces back to the real source file |
| 5 | Delivery | Automated mode: leave **untracked**; orchestration commits. Agent runs NO git write command |

**unit test format** — valid when ALL of:

| # | Criterion | Check |
|---|-----------|-------|
| 1 | Runs alforce in-process, or imports the module under test | pytest (see `tests/unit/`) |
| 2 | Asserts the expected behavior | e.g. `assert bind.members == ['bov', 'mach', 'app']` |
| 3 | Fails against current `src/`, passes after the fix | `pytest tests/unit/test_<name>.py` |
| 4 | Provenance comment | traces back to the real source file |
| 5 | Delivery | Automated mode: leave **untracked**; orchestration commits. Agent runs NO git write command |

If the first attempt meets its format's criteria, **stop immediately and keep
the files untracked** in automated mode (do not refine it further or run git writes).
