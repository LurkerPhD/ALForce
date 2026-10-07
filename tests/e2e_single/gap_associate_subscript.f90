! ASSOCIATE selector that is an array element, and an associate name used
! as an array base (`ngs(i)` with `ngs => obj%cell`) — a subscript of the
! selector.  The self-alias `(v => v)` must resolve to the outer v.
program gap_associate_subscript
  implicit none
  type :: box
    integer :: cell(3)
  end type box
  type(box) :: obj
  integer :: v(3), i
  v = 0
  obj%cell = 0
  associate (e => v(2))
    do i = 1, 3
      e = e + i
    end do
  end associate
  associate (c => obj%cell)
    c(1) = 7
    c(3) = 9
  end associate
  associate (v => v)
    v(1) = v(1) + 1
  end associate
  print '(5(I0,1X))', v(1), v(2), v(3), obj%cell(1), obj%cell(3)
end program gap_associate_subscript
