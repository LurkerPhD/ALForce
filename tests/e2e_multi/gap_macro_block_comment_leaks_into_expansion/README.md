# gap_macro_block_comment_leaks_into_expansion

## The production failure

Corpus `023-prima` (PRIMA).  The failing stem in the loop was `c/cintrf.f90`,
reported as *no output from pipeline*.  `cintrf.f90` itself converts fine: it is
a module of three `bind(c)` abstract interfaces and nothing else.  The batch,
however, contains `fortran/common/consts.F90`, and the moment its conversion
fails, every unit that `USE`s `consts_mod` (all of `bobyqa`, `cobyla`,
`lincoa`, `newuoa`, `uobyqa`, the C wrappers, and `cintrf`'s consumers) is
refused with `[R3] unresolved module 'consts_mod'`.

`consts.F90` line 1 is `#include "ppf.h"`, and `ppf.h` line 161 is:

```c
#define PRIMA_MAX_HIST_MEM_MB 300  /* 1MB > 10^5*DOUBLE. 100 can be too small.*/
```

used by `consts.F90` as:

```fortran
integer, parameter :: MHM = PRIMA_MAX_HIST_MEM_MB * 10**6
```

## The bug

Translation phase 3 removes C block comments from the body of a macro
definition (C11 6.4/3; flang's `Preprocessing.md`: "old style C comments are
ignored in directives and **removed from the bodies of macro definitions**").
alforce keeps the comment text in the replacement list, so the macro expands to

```
300  /* 1MB > 10^5*DOUBLE. 100 can be too small.*/
```

and the prose is re-lexed as Fortran.  The `1` of `1MB` becomes an
`INTEGER_LIT` in a variable list (`unexpected token in variable list`), and
`10^5` / `100` become numeric tokens whose normalized spelling has no exact
contiguous source span (`numeric lexer value has an ambiguous normalized source
span`).  `main.F90` yields no `SourceProgram`, `main.cpp` comes out as a
fallback stub, and the C++ executable fails to build.

The same header also fails on the comment-free variant when it carries an
`#ifndef` include guard (`initializer is not constant across its guard`); the
case pins the comment-in-replacement-list variant because that is the exact
shape of the production header and the loop's failure.

## Why a directory, not a single file

`/*` may not appear in the `.f90` source itself: the EDD extraction gate
rejects any `.f90` containing `/*` (it breaks `gfortran -cpp`).  The real block
comment lives in the included C header, which is exactly where PRIMA has it.
`main.F90` therefore only carries `#include "ppf_like.h"`; the macro and its
block comment are in `inc/ppf_like.h`.  `gfortran -cpp` / `ifort -cpp` strip
the comment in translation phase 3, so the Fortran reference builds and runs:

```
MHM=300000000 N=300 SUM=45150
```

## Verified

- gfortran 15.2 and ifort 2021.4, i4 and i8: build, run, exit 0, correct stdout.
- `scripts_v2/test.py run --filter gap_macro_block_comment_leaks_into_expansion`:
  Fortran PASS, C++ FAIL on all four configs.
- Control: delete the `/* ... */`, re-convert — the file converts successfully,
  so the block comment is the single factor.
