! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / ipcp-array-2.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): stdout differs (2 lines)
!
! ASSERTION CHANGED (local, by the author's instruction): the upstream case
! filled `a` and `c` with `random_number` and `print`ed the weighted sum, so
! every run produced a different pair of numbers and the comparison was a
! coin flip decided by the comparator's 5% tolerance.  The fill is now
! DETERMINISTIC — `a(i,j) = 100*i + j` — and the two sums are asserted
! EXACTLY.  Nothing about what the case tests has moved: `bar` still forwards
! an assumed-shape 2-D array to `foo`, the two calls still pass DIFFERENT
! shapes (4x3 then 3x4), and the loop nest still weights by `i*j`, so a wrong
! `size(a,1)` / `size(a,2)` still changes both values.  What is gone is the
! dependence on a random draw.
!
! Measured expectation (both reference compilers agree exactly):
!   a(4,3) filled 100*i+j  ->  b = 18140.0
!   c(3,4) filled 100*i+j  ->  b = 14180.0
! Both are integers well below 2**24, so real(4) represents every partial sum
! exactly and the comparison needs no tolerance.
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-O3 -fno-inline -fwhole-program -fdump-ipa-cp-details -fdump-tree-lversion-details" }

module x
  implicit none
contains
  subroutine foo(a, b)
    real :: a(:,:)
    real :: b
    integer :: i,j
    b = 0.
    do j=1,size(a,2)
       do i=1,size(a,1)
          b = b + a(i,j) * i * j
       end do
    end do
  end subroutine foo

  subroutine bar(a, b)
    real :: a(:,:)
    real :: b
    call foo (a,b)
  end subroutine bar

end module x

program main
  use x
  implicit none
  integer :: i, j
  real, dimension(4,3) :: a
  real, dimension(3,4) :: c
  real :: b

! Deterministic fill.  A pattern that depends on BOTH subscripts is what
! makes the weighted sum sensitive to each extent: `a(i,j) = 100*i + j`
! moved to the 3x4 array gives a different total (14180 vs 18140), so
! swapping or truncating either `size()` in `foo` still fails.
  do j = 1, 3
     do i = 1, 4
        a(i,j) = 100*i + j
     end do
  end do
  call bar(a,b)
  print *,b
  if (b /= 18140.0) stop 1

  do j = 1, 4
     do i = 1, 3
        c(i,j) = 100*i + j
     end do
  end do
  call bar(c,b)
  print *,b
  if (b /= 14180.0) stop 2

end program main

! { dg-final { scan-ipa-dump "op assert_expr 1" "cp" } }
! { dg-final { scan-tree-dump-not "versioned this loop for when certain strides are 1" "lversion" } }
