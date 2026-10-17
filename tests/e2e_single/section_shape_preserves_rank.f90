! A SECTION's own rank and extents must survive into SHAPE / LBOUND / UBOUND.
!
! A section is an ARRAY, so these inquiries answer about the SECTION, not
! about the storage behind it.  Materializing the section into a flat rank-1
! array first (the materialization every VALUE-reading intrinsic needs) loses
! exactly the two facts these three inquiries exist to report: the RANK and
! the per-dimension EXTENTS.  Measured before the fix: `SHAPE(a(1:1,i:j:1))`
! emitted `f2c::shape(<section>.to_arr())` and answered `(0)` where gfortran
! answers `(1, 0)`.
!
! The zero EXTENT is the load-bearing case (F2018 16.9.168 gives an upper
! bound below the lower bound an extent of zero, not a negative one), and a
! scalar subscript must still drop a dimension, so the section's rank is the
! number of SUBSCRIPTED dimensions — not the parent array's rank.
program main
  implicit none
  integer :: i, j, res(3), r1(1)
  integer :: a(10, 10)
  integer :: b(2, 2)

  a = 0
  i = 10
  j = 1

  ! Extent 0 in the second dimension: SHAPE must still report rank 2.
  res(1:2) = shape(a(1:1, i:j:1))
  write(*, '(2I4)') res(1), res(2)

  ! A NEGATIVE stride's reversed range is still empty (10:1:-1 is 10 down to
  ! 1, so it is NOT empty) — use a reversed range that cannot hold anything.
  res(1:2) = shape(a(1:1, j:i:-1))
  write(*, '(2I4)') res(1), res(2)

  ! A strided section keeps its own extents.
  res(1:2) = shape(a(2:9:2, 1:4))
  write(*, '(2I4)') res(1), res(2)

  ! A scalar subscript DROPS a dimension, so the result is rank 1.
  r1 = shape(a(1:1, 3))
  write(*, '(I4)') r1(1)

  ! LBOUND of a section is 1 in every dimension, and UBOUND is the extent.
  b = 0
  res(1:2) = lbound(b(1:2, 1:2))
  write(*, '(2I4)') res(1), res(2)
  res(1:2) = ubound(b(1:2, 1:2))
  write(*, '(2I4)') res(1), res(2)
  res(1:3) = [ size(b(1:2, 1:1)), lbound(b(1:2, 1:1), 1), ubound(b(1:2, 1:1), 2) ]
  write(*, '(3I4)') res(1), res(2), res(3)
end program main
