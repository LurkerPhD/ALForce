! CSHIFT(ARRAY, SHIFT, DIM) with SHIFT an ARRAY: the standard gives SHIFT the
! shape of ARRAY with DIM removed (F2018 16.9.50), so for a rank-3 ARRAY and
! DIM=2 it is rank TWO — not the rank-one shape the runtime's per-slice
! overload used to require, which is only the rank-2 ARRAY case.  Each element
! of SHIFT is the shift of its own slice, in ARRAY ELEMENT ORDER (which for a
! column-major container is SHIFT's flat order at any rank).
!
! The SHIFT element type is INTEGER(1) here, so the widened path is what has
! to convert the values, and DIM=2 is not the default.
program cshift_shift_array_rank
  implicit none
  integer, parameter :: n1 = 2, n2 = 3, n3 = 4
  integer :: a(n1, n2, n3), b(n1, n2, n3)
  integer(kind=1) :: sh(n1, n3)
  integer :: i1, i2, i3

  do i3 = 1, n3
    do i2 = 1, n2
      do i1 = 1, n1
        a(i1, i2, i3) = i1 + 10 * i2 + 100 * i3
      end do
    end do
  end do
  sh(1, :) = (/ 1, -1, 2, 0 /)
  sh(2, :) = (/ 0, 1, -2, 3 /)

  b = cshift(a, sh, 2)
  do i3 = 1, n3
    do i2 = 1, n2
      do i1 = 1, n1
        write (*, '(4i6)') i1, i2, i3, b(i1, i2, i3)
      end do
    end do
  end do
end program
