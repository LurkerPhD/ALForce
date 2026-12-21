module io_getline_mod
  implicit none
contains

subroutine getline(unit, line, iostat)
  integer, intent(in) :: unit
  character(len=:), allocatable, intent(out) :: line
  integer, intent(out) :: iostat
  integer, parameter :: bufsize = 512
  character(len=bufsize) :: buffer
  integer :: sz, stat

  do
    read(unit, '(a)', advance='no', iostat=stat, size=sz) buffer
    if (stat > 0) exit
    if (allocated(line)) then
      line = line // buffer(:sz)
    else
      line = buffer(:sz)
    end if
    if (stat < 0) exit
  end do

  if (is_iostat_eor(stat)) then
    iostat = 0
  else
    iostat = stat
  end if
end subroutine getline

end module io_getline_mod
