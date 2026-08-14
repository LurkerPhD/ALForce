program gap_array_section_colon_first
  implicit none
  real :: a(3, 3)
  real :: b(3)
  integer :: i

  call fill_and_copy(a, b)

  print '(3(f4.1,1x))', (b(i), i=1,3)

contains

  subroutine fill_and_copy(a, b)
    real, intent(inout) :: a(3, 3)
    real, intent(out) :: b(3)

    a = 0.0
    a(:, 1) = 1.0
    b = a(:, 1)
  end subroutine fill_and_copy

end program gap_array_section_colon_first
