subroutine gap_fill(n, idx, kmode)
  use gap_ev_mod
  implicit none
  integer, intent(in) :: n, idx, kmode
  integer :: i
  logical :: ok
  allocate(eigen_vec(n, n), eig_params(2))
  allocate(eig_params(1)%eigen_vec(n, n))
  do i = 1, n
    eig_params(1)%eigen_vec(i, kmode) = dble(i) * 10.0d0
  end do
  eigen_vec(1:n, idx) = eig_params(1)%eigen_vec(1:n, kmode)
  ok = (eigen_vec(1, idx) == 10.0d0 .and. eigen_vec(n, idx) == dble(n) * 10.0d0)
  if (ok) then
    write(*, *) 'PASS'
  else
    write(*, *) 'FAIL'
  end if
end subroutine gap_fill
