program gap_iostat_array_element
  implicit none
  integer :: x
  integer :: ios(2)
  character(len=10) :: s = '42'

  ios(1) = -1
  ios(2) = -1

  read(s, *, iostat=ios(1)) x
  open(unit=10, status='scratch', iostat=ios(2))

  print '(2(i0,1x))', ios(1), ios(2)
  close(10)
end program gap_iostat_array_element
