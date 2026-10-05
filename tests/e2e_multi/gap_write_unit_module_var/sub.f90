! gap_write_unit_module_var — a WRITE statement whose unit number is a
! USE ... ONLY imported module variable from an external (unconverted)
! module.  alforce emits the bare identifier (`err`) as the I/O unit instead
! of an ABI module reference (F2C_ABI_MODULE(...)), so the generated C++
! references an undeclared identifier and fails to compile.
!
! Source: benchmarks/MYSTRAN/Source/ARPACK/ARPACK_INFO_MSG.f90
!   USE IOUNT1, ONLY : WRT_ERR, ERR, F06
!   WRITE(ERR,702) ...
!   WRITE(F06,702) ...
! Prod cycle: ARPACK/ARPACK_INFO_MSG  Failure: BUILD_FAIL
!   ARPACK_INFO_MSG.cpp: error: 'err' was not declared in this scope
!   ARPACK_INFO_MSG.cpp: error: 'f06' was not declared in this scope
!
! Root cause: the WRITE unit-number lowering path emits the imported module
! variable as a bare identifier (`err`), while other references (assignment
! to FATAL_ERR) correctly lower to F2C_ABI_MODULE(iount1, ...).  With the
! module external, no local definition exists → undeclared identifier.
subroutine gap_write_msg()
  use gap_write_unit_mod, only: err
  implicit none
  write(err, *) 'hello from module unit'
end subroutine gap_write_msg
