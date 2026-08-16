! gap_internal_proc_use_module_var — external (unconverted) module defining
! an intrinsic-typed variable, imported by the converted subroutine via
! `USE <mod>, ONLY: <var>`.
!
! The module stays native Fortran in the mixed build, mirroring SCONTR.f03 in
! the MYSTRAN pipeline (it is never converted).
!
! Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK.f03
!   USE SCONTR, ONLY : NDOFL, NTERM_KLL, ...
!   (internal procedure EST_NUM_EIGENS_BANDED references NDOFL via host
!    association)
! Prod cycle: EIG_LANCZOS_ARPACK  Failure: BUILD_FAIL
!   EIG_LANCZOS_ARPACK.cpp:71:31: error: 'ndofl' was not declared in this scope
!   (inside the lambda that lowers internal subroutine EST_NUM_EIGENS_BANDED)
!
! Root cause: an internal procedure (CONTAINS subroutine, lowered to a C++
! lambda) that references a USE-imported module variable via host association
! emits the variable as a BARE name (`ndofl`) instead of `F2C_ABI_MODULE(mymod,
! ndofl)`.  The host body itself correctly emits the F2C_ABI_MODULE-qualified
! reference; only the internal-procedure lambda loses the qualification.
module mymod
  implicit none
  integer :: ndofl
end module mymod
