module gap_module_type_def_without_colons
  implicit none

  type point
    integer :: x
    integer :: y
  end type point

end module gap_module_type_def_without_colons

program main
  use gap_module_type_def_without_colons
  type(point) :: p

  p%x = 3
  p%y = 4
  print '(2(i0,1x))', p%x, p%y
end program main
