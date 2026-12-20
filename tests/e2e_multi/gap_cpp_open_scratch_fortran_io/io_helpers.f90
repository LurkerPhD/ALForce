subroutine write_vals(iu, a, b, stat)
  implicit none
  integer, intent(in) :: iu, a, b
  integer, intent(out) :: stat

  write(iu, *, iostat=stat) a
  if (stat /= 0) return
  write(iu, *, iostat=stat) b
end subroutine write_vals

subroutine read_vals(iu, n, s, stat)
  implicit none
  integer, intent(in) :: iu
  integer, intent(out) :: n, s, stat
  integer :: x, ios

  n = 0
  s = 0
  stat = 0
  do
    read(iu, *, iostat=ios) x
    if (is_iostat_end(ios)) exit
    if (ios /= 0) then
      stat = ios
      exit
    end if
    n = n + 1
    s = s + x
  end do
end subroutine read_vals
