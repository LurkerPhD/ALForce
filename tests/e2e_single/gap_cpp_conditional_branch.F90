! CODEGEN_CHECK
! CHECK: HAS #ifdef F2C_TEST_MACRO
! CHECK: HAS #else
! CHECK: HAS #endif
! CHECK: HAS v = 42
! CHECK: HAS v = 7
!
! gap_cpp_conditional_branch — Fortran preprocessor conditionals must be
! inherited into the generated C++ so the C++ compiler performs the same
! branch cut.  ALForce currently drops the #ifdef/#else/#endif lines during
! parsing and converts BOTH branches flat (v = 42; v = 7), so the generated
! code has no preprocessor structure — the macro cannot select a branch.
!
! The fix inherits the preprocessor lines verbatim into the .cpp:
!   #ifdef F2C_TEST_MACRO
!     v = 42
!   #else
!     v = 7
!   #endif
! so the C++ build with the same macro state produces the same output as
! the Fortran build (gfortran: 7 without the macro, 42 with it).
program gap_cpp_conditional_branch
  integer :: v
#ifdef F2C_TEST_MACRO
  v = 42
#else
  v = 7
#endif
  print *, v
end program
