! gap_internal_do_loop_var_redecl — an internal procedure (CONTAINS
! subroutine, lowered to a C++ lambda) whose DO-loop induction variable is
! an explicitly declared INTEGER local emits BOTH the explicit declaration
! and a redundant loop-induction declaration, so g++ rejects the generated
! C++ with "redeclaration of 'f2c_integer ...'".
!
! Source: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90
!   (SUBROUTINE ELDT_PROC_FOR_RESTART, an internal procedure of LINK0)
! Prod cycle: LINK0  Failure: BUILD_FAIL
!   LINK0.cpp:122:21: error: redeclaration of 'f2c_integer ii'
!     (f2c_i4 ii = {0}; previously declared, then the DO loop emits a second
!      f2c_integer ii;)
!
! Fortran:  PASS (compiles + runs, prints 'PASS')
! alforce:  FAIL (g++ build error: redeclaration of 'f2c_integer jj')
program gap_internal_do_loop_var_redecl
  implicit none
  call compute_sum()
end program gap_internal_do_loop_var_redecl

subroutine compute_sum
  implicit none
  call inner()
contains
  subroutine inner
    implicit none
    integer :: jj, total
    total = 0
    do jj = 1, 4
       total = total + jj
    enddo
    if (total == 10) then
       print *, 'PASS'
    else
       print *, 'FAIL'
    endif
  end subroutine inner
end subroutine compute_sum
