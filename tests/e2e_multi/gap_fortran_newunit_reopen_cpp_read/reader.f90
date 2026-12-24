subroutine read_sk_header(u, dr, ngrid, nshells)
  implicit none
  integer, intent(in) :: u
  real(8), intent(out) :: dr
  integer, intent(out) :: ngrid, nshells

  dr = 0.0d0
  ngrid = 0
  nshells = 0
  read(u, *) dr, ngrid, nshells
end subroutine read_sk_header
