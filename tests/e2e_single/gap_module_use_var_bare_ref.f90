! gap_module_use_var_bare_ref — module-scope USE-ONLY variables referenced
! from a CONTAINS child via host association are emitted as BARE identifiers
! (no declaration, no F2C_ABI_MODULE mapping) in the generated C++.
!
! Source: benchmarks/MYSTRAN/Source/Modules/MYSTRAN_LAPACK_EXT/MYSTRAN_LAPACK_EXT.f90
!   MODULE MYSTRAN_LAPACK_EXT
!     USE IOUNT1, ONLY : ERR, F06          <- module-scope USE-ONLY
!     USE SCONTR, ONLY : FATAL_ERR, SOL_NAME
!     CONTAINS
!       SUBROUTINE ...                      <- children reference ERR/F06/...
!         WRITE(ERR,9901) ...
! Prod cycle: MYSTRAN_LAPACK_EXT  Failure: BUILD_FAIL
!   MYSTRAN_LAPACK_EXT.cpp: 'err'/'f06'/'sol_name'/'fatal_err' not declared
!   (g++: "did you mean 'erf'?" — the bare name collides with nothing, it is
!   simply undeclared).  A PROGRAM-level USE is lowered correctly to
!   `auto &err = F2C_ABI_MODULE(iount1, err);`, so the bug is specific to
!   module-scope USE variables used inside CONTAINS procedures.
!
! The reference generator (deepf2c) produces for the child subroutine:
!   f2c::write(err), "positive";          <- err undeclared -> BUILD_FAIL
! while the C++ runtime header declares the mangled symbol
!   extern f2c_i4 F2C_ABI_MODULE(iount1, err);
! A correct lowering would bind `auto &err = F2C_ABI_MODULE(iount1, err);`.

      module gap_iount1
      implicit none
      integer :: err = 6
      integer :: f06 = 6
      end module gap_iount1

      module gap_lib
      use gap_iount1, only : err, f06
      implicit none
      contains

      subroutine s1(x)
      real(8) :: x
      if (x > 0.0d0) then
         write(err,*) 'positive'
         write(f06,*) 'positive'
      else
         write(err,*) 'nonpositive'
      end if
      end subroutine s1

      end module gap_lib

      program p
      use gap_lib
      call s1(1.0d0)
      call s1(-1.0d0)
      end program p
