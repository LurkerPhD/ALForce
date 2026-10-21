! ------------------------------------------------------------------------
! A NESTED implied-DO used as an array VALUE: its leaves are one flat
! sequence (F2018 R771 concatenates an ac-value-list in the order written),
! so a value built from it has the LEAF element type and compares against an
! ordinary array of that type — never an array of generators.
! ------------------------------------------------------------------------

program nested_ido_value
  implicit none
  type :: inner
    integer :: v(2)
  end type inner
  type :: mid
    type(inner) :: a(2)
  end type mid
  type(mid) :: v(2)
  integer :: k, i, j

  do k = 1, 2
     do i = 1, 2
        v(k)%a(i)%v = [10*k + i, 10*k + i + 100]
     end do
  end do

  if (any ((/(((v(k)%a(i)%v(j), j = 1, 2), i = 1, 2), k = 1, 2)/) &
           /= [11, 111, 12, 112, 21, 121, 22, 122])) stop 1
  print *, (/(((v(k)%a(i)%v(j), j = 1, 2), i = 1, 2), k = 1, 2)/)
  print *, (/((v(1)%a(i)%v(j), j = 1, 2), i = 1, 2)/)
end program nested_ido_value
