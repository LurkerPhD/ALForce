subroutine gap_fill3(n, k, kmode)
  use gap_ev3_mod
  implicit none
  integer, intent(in) :: n, k, kmode
  integer :: i, j
  logical :: ok
  allocate(p3(1))
  allocate(p3(1)%m3(n, n, n))
  allocate(a3(n, n, n))
  ! Fill the kmode-th 2-D plane of the member array with known values.
  do j = 1, n
    do i = 1, n
      p3(1)%m3(i, kmode, j) = dble(i) * 10.0d0 + dble(j)
    end do
  end do
  ! Copy a whole plane: the MIDDLE index is a scalar (rank 3 -> rank 2 on
  ! both sides).  The scalar sits at dim 2, not the last dim, so a fix that
  ! only rank-reduces a trailing scalar subscript would fail here.
  a3(1:n, k, 1:n) = p3(1)%m3(1:n, kmode, 1:n)
  ok = (a3(1, k, 1) == 11.0d0 .and. a3(n, k, n) == dble(n) * 10.0d0 + dble(n))
  if (ok) then
    write(*, *) 'PASS'
  else
    write(*, *) 'FAIL'
  end if
end subroutine gap_fill3
