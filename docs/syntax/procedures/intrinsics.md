# Intrinsic Functions — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 29 specs

## 1. Overview

Fortran intrinsics are built-in functions. DeepF2C maps them to `f2c::` runtime calls
or C++ standard library calls.

## 2. Intrinsic Map

| Category | Fortran | C++ |
|----------|---------|-----|
| **Math** | `ABS`, `SQRT`, `EXP`, `LOG`, `SIN`, `COS`, `TAN` | `std::abs`, `std::sqrt`, `std::exp`, ... |
| | `ASIN`, `ACOS`, `ATAN`, `ATAN2`, `SINH`, `COSH`, `TANH` | `std::asin`, `std::acos`, `std::atan2`, ... |
| | `MOD`, `SIGN`, `DIM` | `a % b`, `f2c::sign`, `f2c::dim` |
| **Double** | `DABS`, `DSQRT`, `DEXP`, `DSIN`, `DCOS`, `DTAN` | `std::abs`, `std::sqrt`, `std::exp`, `std::sin`, ... |
| | `DMOD`, `DSIGN`, `DDIM` | `std::fmod`, `f2c::sign`, `f2c::dim` |
| **Complex** | `CABS`, `CSQRT`, `CEXP`, `CCOS`, `CSIN`, `CONJG`, `CMPLX` | See [`types/complex.md`](../types/complex.md#intrinsics) |
| **Type Conv** | `INT`, `REAL`, `DBLE`, `CMPLX`, `DCMPLX`, `ICHAR`, `CHAR`, `AINT`, `ANINT`, `NINT` | `static_cast<>`, `f2c_complex{..}`, etc. |
| **String** | `LEN`, `INDEX`, `LGE`, `LGT`, `LLE`, `LLT` | `f2c::len`, `f2c::index`, `std::string::compare` |
| **Array** | `SIZE`, `SHAPE`, `LBOUND`, `UBOUND`, `MAXVAL`, `MINVAL`, `SUM`, `PRODUCT`, `MATMUL`, `DOT_PRODUCT`, `TRANSPOSE`, `PACK`, `UNPACK`, `RESHAPE`, `SPREAD`, `EOSHIFT`, `CSHIFT`, `MAXLOC`, `MINLOC`, `ANY`, `ALL`, `COUNT` | `f2c::size`, `f2c::shape`, etc. |
| **System** | `ETIME`, `DTIME`, `DATE_AND_TIME`, `SYSTEM_CLOCK`, `CPU_TIME` | `f2c::etime`, `f2c::dtime`, etc. |
| **Misc** | `TRANSFER`, `HUGE`, `TINY`, `EPSILON`, `PRECISION`, `RADIX`, `RANGE`, `EXPONENT`, `FRACTION`, `NEAREST`, `RRSPACING`, `SPACING`, `SCALE`, `SET_EXPONENT`, `SELECTED_INT_KIND`, `SELECTED_REAL_KIND`, `KIND`, `MERGE`, `NULL`, `PRESENT`, `ASSOCIATED`, `ALLOCATED`, `MOVE_ALLOC` | `f2c::transfer`, `f2c::huge`, etc. |

## 3. Disambiguation

### User-Defined vs Intrinsic
When user defines `FUNCTION SQRT(X)`, the user version shadows the intrinsic.
Parser marks intrinsic as shadowed.

### Generic vs Specific
`SIN` (generic) vs `DSIN` (specific double). Both map to `std::sin` with overloads.

## 4. Compiler Differences

### ETIME
ifort: `ETIME(VALUES, TARRAY)` with time array. gfortran: `ETIME(VALUES)`.
F2C_ETIME_HAS_TARRAY macro used for conditional compilation.

### HUGE
ifort returns `HUGE(0)` (all bits set). gfortran returns `HUGE(0)` (largest value).
Acknowledged difference.
