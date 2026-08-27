!     gap_char2d_substr_assign - source: benchmarks/MYSTRAN/Source/LK1/L1A/LOADE.f90
!     production cycle: LK1/L1A/LOADE   failure: BUILD_FAIL
!
!     Root cause: deepf2c lowers substring assignment to an element of a
!     two-dimensional CHARACTER array (OU4_PART_MAT_NAMES(I,1)(1:)=' ')
!     to a call expression `ou4_part_mat_names(i, 1).write_substr(...)`.
!     In the cross-file module layout the array is emitted in the module
!     header as a flat C array (extern f2c::fstring<16> ...[33*5]) which
!     has no operator(), so the call expression does not compile:
!       error: expression cannot be used as a function
!     1-D character arrays (ACT_OU4_MYSTRAN_NAMES(I)(1:)) lower to
!     arr[(i)-1].write_substr(...) and compile fine — only the 2-D case
!     with an element substring assignment breaks.
!
!     Minimal repro: module GAP_CHAR2D_MOD declares
!       CHARACTER(16) :: OU4_PART_MAT_NAMES(33,5)
!       CHARACTER(16) :: OU4_PART_VEC_NAMES(33,2)
!     and subroutine GAP_SUB assigns a substring of one element:
!       OU4_PART_MAT_NAMES(I,1)(1:) = ' '
!     After cross-file conversion subs.cpp emits
!       ou4_part_mat_names(i, 1).write_substr(...)
!     against a flat extern array -> compile error.
!
!     Fortran:   PASS (compiles and runs, prints PASS)
!     deepf2c:   FAIL (BUILD_FAIL - expression cannot be used as a function)
!
      MODULE GAP_CHAR2D_MOD
        IMPLICIT NONE
        CHARACTER(16) :: OU4_PART_MAT_NAMES(33, 5)
        CHARACTER(16) :: OU4_PART_VEC_NAMES(33, 2)
      END MODULE GAP_CHAR2D_MOD
