! ASSOCIATE merged with IF / DO bodies, plus ENDASSOCIATE (single token) and
! a construct name, and a multi-selector header.
program gap_associate_control_flow
  implicit none
  integer :: n = 0, i
  real :: a = 1.5, b = 2.5
outer: associate (x => a, y => b)
    if (x < y) then
      associate (z => x)
        z = z + y
      end associate
    else
      x = y
    end if
    do i = 1, 3
      n = n + i
    end do
  endassociate outer
  print '(F5.1,1X,F5.1,1X,I0)', a, b, n
end program gap_associate_control_flow
