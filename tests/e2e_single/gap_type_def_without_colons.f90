program gap_type_def_without_colons
  implicit none

  type point
    integer :: x
    integer :: y
  end type point

  type(point) :: p

  p%x = 3
  p%y = 4
  print '(2(i0,1x))', p%x, p%y
end program gap_type_def_without_colons
