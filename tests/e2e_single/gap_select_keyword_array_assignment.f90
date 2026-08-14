program gap_select_keyword_array_assignment
  implicit none
  logical :: select(3)
  integer :: i

  call fill(select)
  print '(3(l1,1x))', (select(i), i=1,3)

contains

  subroutine fill(select)
    logical, intent(out) :: select(3)

    select = .false.
    select(1) = .true.
    select(2) = .true.
  end subroutine fill

end program gap_select_keyword_array_assignment
