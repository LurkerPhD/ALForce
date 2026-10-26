! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / do_concurrent_6.f90
! Red: TIMEOUT -- cluster timeout
! Root cause (triage): TIMEOUT
!
! ASSERTION CHANGED (local, by the author's temporary authorization): the
! upstream case filled `a` with `random_number` and printed only `sum(a)`,
! so the verdict was a coin flip and — worse — the `do concurrent` loop's
! RESULT was never observed at all.  `b(i) = a(i)*a(i)` was computed and then
! dropped: the loop could have been deleted entirely and the output would not
! have changed.  A case whose only observable is a random number is not a
! case; one whose only observable is computed BEFORE the construct under
! test is less than that.
!
! The fill is now `a(i) = i` and BOTH sums are printed and asserted.  sum(a)
! alone is still insensitive to the loop, so sum(b) — the loop's actual
! result — is the assertion that matters, and it pins the elementwise
! `a(i)*a(i)` over a 100-element range.
!
! Measured expectation (gfortran at -O3 and -O0, and ifort, all agree):
!   sum(a) = 5050.0    (1+2+...+100)
!   sum(b) = 338350.0  (1+4+...+10000, exact in real(4): 338350 < 2**24)
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-additional-options "-fdump-tree-original" }

program main
  real, dimension(100) :: a,b
  integer :: i
  do i = 1, 100
     a(i) = i
  end do
  do concurrent (i=1:100)
     b(i) = a(i)*a(i)
  end do
  print *,sum(a)
  print *,sum(b)
  if (sum(a) /= 5050.0) stop 1
  if (sum(b) /= 338350.0) stop 2
end program main

! { dg-final { scan-tree-dump-times "ivdep" 1 "original" } }
