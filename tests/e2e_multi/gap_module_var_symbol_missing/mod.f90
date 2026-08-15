! gap_module_var_symbol_missing — a pure-data MODULE (no CONTAINS procedures)
! converted to C++ loses the definitions of its module variables, so any other
! unit referencing those variables fails to link with
!   undefined reference to `__<mod>_MOD_<var>'
!
! Source: benchmarks/MYSTRAN/Source/Modules/SuperLU_STUF.f90
!   MODULE SuperLU_STUF
!     USE PENTIUM_II_KIND, ONLY : LONG, DBL_LONG
!     INTEGER(LONG)     :: SLU_INFO
!     INTEGER(DBL_LONG) :: SLU_FACTORS
!   END MODULE SuperLU_STUF
! Prod cycle: Modules/SuperLU_STUF   Failure: BUILD_FAIL
!   /usr/bin/ld: REDUCE_F_AO.f90.o: undefined reference to
!     `__superlu_stuf_MOD_slu_factors' / `__superlu_stuf_MOD_slu_info'
!
! Root cause: lower_to_cppir.py `_lower_one_file` takes the early-return branch
! (`if not extern_blocks and not file_constructors`) when a source file
! contains only declarations that lower to no callable functions.  A MODULE
! with only data (no CONTAINS) lower to zero functions, so `extern_blocks` is
! empty.  The module's global variables were appended to `file_level_static_vars`
! by `_lower_module_body`, but that list is only merged into `global_vars`
! AFTER the early return — so the module variables' symbols (`SLU_INFO`,
! `SLU_FACTORS`) are never emitted.  The generated .cpp/.h are empty; the
! Fortran-mangled symbols are neither defined nor declared → link failure.
!
! deepf2c:   FAIL (link: undefined reference to __m2_MOD_slu_info / _slu_factors)
! Fortran:   PASS (prints PASS)
module m2
  implicit none
  integer :: slu_info
  integer(8) :: slu_factors
end module m2
