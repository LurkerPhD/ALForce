subroutine read_matrix(u, vals, ios)
  implicit none
  integer, intent(in) :: u
  real(8), intent(out) :: vals(2, 2)
  integer, intent(out) :: ios

  vals = 0.0d0
  read(u, *, iostat=ios) vals
end subroutine read_matrix
