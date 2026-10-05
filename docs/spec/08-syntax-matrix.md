# ALForce — Syntax Coverage Matrix

> Companion to `docs/syntax/` (per-feature detail) and `src/ast_nodes.py`
> (AST node inventory).  This matrix is the authoritative coverage summary.

Legend: ✅ implemented · ⚠️ partial · ❌ not implemented

## Program Units

| Construct | Status | Notes |
|-----------|--------|-------|
| PROGRAM | ✅ | |
| SUBROUTINE (external) | ✅ | |
| FUNCTION (external) | ✅ | return type, RESULT clause |
| MODULE | ✅ | module vars, procedure interface, USE |
| BLOCK DATA (named/unnamed) | ✅ | `__attribute__((constructor))` init |
| CONTAINS / internal procedures | ✅ | lowered to C++ lambdas |
| ENTRY | ✅ | expanded to separate functions with shared body |

## Declarations

| Construct | Status | Notes |
|-----------|--------|-------|
| Type declarations (INTEGER/REAL/…) | ✅ | incl. KIND widths (`*8`, `*16`) |
| CHARACTER | ✅ | `CHARACTER*(*)` assumed-length |
| DIMENSION | ✅ | symbolic dims resolved via PARAMETER |
| PARAMETER | ✅ | |
| COMMON (named/blank) | ✅ | declaration-order layout, largest-size merge |
| EQUIVALENCE | ✅ | union/reinterpret_cast storage |
| DATA | ✅ | repeat factors, implied-DO |
| SAVE | ✅ | → `static` |
| IMPLICIT / IMPLICIT NONE | ✅ | |
| EXTERNAL / INTRINSIC | ✅ | |
| ALLOCATABLE | ⚠️ | lowered; attribute not persisted on symbol |
| POINTER (F90) / TARGET | ✅ | |
| INTENT(IN/OUT/INOUT) | ⚠️ | parsed; attribute not persisted |
| OPTIONAL | ✅ | void* + inline deref |
| PUBLIC / PRIVATE | ⚠️ | parsed; PRIVATE visibility not enforced |
| PURE / ELEMENTAL / RECURSIVE | ⚠️ | ELEMENTAL persisted; PURE/RECURSIVE not |
| VOLATILE / ASYNCHRONOUS | ❌ | |
| BIND(C) | ❌ | |
| Cray `POINTER (ptr, pointee(d))` | ✅ | `is_cray_pointee` + fixup deref |
| Derived TYPE / STRUCTURE | ✅ | struct emission; SEQUENCE layout partial |

## Statements

| Construct | Status | Notes |
|-----------|--------|-------|
| Assignment (scalar/array) | ✅ | array slices → nested loops |
| Statement function `F(X)=…` | ✅ | → C++ lambda |
| CALL | ✅ | ABI wrapping, alternate returns |
| IF / ELSE IF / ELSE / ENDIF | ✅ | |
| Arithmetic IF | ✅ | 3-way branch |
| DO / DO WHILE / labeled DO | ✅ | |
| GOTO / computed GOTO | ✅ | |
| ASSIGN / assigned GOTO | ✅ | CppSwitch + label codes |
| SELECT CASE | ✅ | |
| CYCLE / EXIT | ✅ | |
| CONTINUE | ✅ | |
| RETURN | ✅ | alternate-return index |
| STOP / PAUSE | ✅ / ⚠️ | STOP ✅; PAUSE → runtime no-op |
| FORALL | ✅ | |
| WHERE / ELSEWHERE | ✅ | lowered to masks |
| ALLOCATE / DEALLOCATE | ✅ | |
| NULLIFY | ✅ | |
| Pointer assignment `p => x` | ✅ | |

## I/O

| Construct | Status | Notes |
|-----------|--------|-------|
| WRITE / PRINT | ✅ | list-directed, formatted, internal |
| READ | ✅ | END=, ERR=, IOSTAT= |
| OPEN / CLOSE / INQUIRE | ✅ | |
| REWIND / BACKSPACE | ✅ | |
| FORMAT | ✅ | runtime format lowering |
| NAMELIST | ✅ | |
| Implied-DO in I/O | ✅ | |

## Expressions

| Construct | Status | Notes |
|-----------|--------|-------|
| Arithmetic / comparison / logical ops | ✅ | `.EQ.` etc. |
| Character ops & intrinsics | ✅ | `//`, LEN, INDEX, … |
| Array constructors `(/ … /)` | ✅ | |
| Substrings `s(i:j)` | ✅ | |
| Member access `%` | ✅ | derived types |
| Intrinsics | ✅ | `src/intrinsics.py` mapping table |
| Generic interfaces / operator overload | ⚠️ | overload resolution partial |
| Cray `LOC()`, `MALLOC()` | ✅ | `&x`/`x.data()` and `f2c::malloc` |

## Error Recovery

| Behavior | Status |
|----------|--------|
| Parse-error sync (`skip_to_eol`) | ✅ |
| Unparseable file → fallback header + Fortran build | ✅ |
| Undeclared variable → implicit W001 | ⚠️ (warn, not hard error) |
