# gap_block_call_drops_cross_file_header

A call to a module procedure whose **body lives in another file** (a
submodule) loses its header when the call sits inside a `BLOCK` construct.

## Files

| File | Role |
|---|---|
| `gap_mod.f90` | the MODULE: interface bodies for the generic `twice` (specific `twice_rk`) and the separate module subroutine `scale` |
| `gap_sub.f90` | the SUBMODULE: the bodies of `twice_rk` and `scale` |
| `consumer.f90` | the caller — calls both procedures **inside a `BLOCK` construct** |
| `driver.f90` | `PROGRAM` entry point, prints and self-checks |

All four files are converted to C++ (`f2c_convert.txt`); the reference
executable is the same four sources built by the Fortran compiler.

## Why multi-file

The ABI symbol a call resolves to (`__gap_mod_MOD_twice_rk`) is **declared in
the header of the file that defines the body** — `gap_sub.h`, not
`gap_mod.h`.  The defect is a missing `#include "gap_sub.h"` in the caller's
translation unit, which only manifests with the producer split across a
module and a submodule.

## Failure

```
consumer.cpp: In lambda function:
runtime/abi_mangle.h:36:38: error: '__gap_mod_MOD_twice_rk' was not declared in this scope
```

`consumer.cpp` includes only `gap_mod.h`.  Moving the two calls out of the
`BLOCK` makes it compile and run (measured), so the `BLOCK` construct — not
the submodule alone — is what decides the verdict: a call inside a `BLOCK`
carries the block's scope, and the per-scope call-dependency table in
`src/alforce/passes/name_export_plan.py` is never lifted to the enclosing
procedure's unit scope (the sibling variable-reference table walks parent
scopes and is unaffected).

## Source

Reduced from `benchmark/025-fftpack/fftpack/test/test_fftpack_parseval.f90`
(calls `fft`, whose body `fft_rk` lives in `src/fftpack_fft.f90`, inside
unnamed `BLOCK` constructs; this is the exact translation unit that failed
the 025-fftpack mixed build).
