! A FORWARD GOTO that jumps over a statement which materializes a call
! argument temporary.
!
! Fortran has no lexical scoping: `GO TO 40` may jump forward over any
! statements, and the ones it skips simply do not execute.  C++ forbids the
! same jump when a DECLARATION WITH AN INITIALIZER lies between the goto and
! its label — "jump to label crosses initialization of ...".
!
! alforce materializes a call argument that is a compound expression into a
! named temporary so the value is evaluated once:
!
!     CALL ALG5((HSUP(J) + HSUP(J+1)) * 0.5, ...)
!       ->  auto _f2c_paren_1 = (hsup(j) + hsup(j + 1)) * 0.5f;
!
! Those `auto` declarations are emitted where the statement stands, so a
! forward GOTO over that statement produced a translation unit that cannot
! compile — NASTRAN-95's mis/alg04.f and mis/alg08.f failed this way, and
! the corpus build stopped at BUILD.
!
! The case is written so the jump is FORWARD over the temporary and the
! label is at subroutine scope (not inside a loop body, where C++ block
! scope would already allow it).  Both arms must run: the skipped one must
! not execute, the reached one must.
program goto_over_temp
  implicit none
  real :: a(3), b(3), c(3), x3
  integer :: j1
  a = 1.0
  b = 2.0
  c = 0.0
  x3 = -1.0
  j1 = 1
  goto 40
190 continue
  x3 = (a(j1) + b(j1)) * 0.5
  c(j1) = alg5((a(j1) + b(j1)) * 0.5, (b(j1) + c(j1)) * 0.5)
200 continue
  print '(A,F6.2)', 'skipped x3=', x3
40 continue
  print '(A,F6.2)', 'final x3=', x3
contains
  real function alg5(x, y)
    real, intent(in) :: x, y
    alg5 = x + y
  end function
end program
