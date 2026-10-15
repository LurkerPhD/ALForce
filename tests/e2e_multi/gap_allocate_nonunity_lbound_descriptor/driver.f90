! gap_allocate_nonunity_lbound_descriptor — native Fortran entry point.
! NROW1 is 3, not 1: a default-1 lower bound misaddresses every element.
! NROW1 is then 0, i.e. BELOW the default 1: that is the direction in which
! moving the lower bound without the upper one makes the extent — and so
! SIZE — too LARGE, and the whole-array assignment in consume runs off the
! end of the block.
program driver
  implicit none
  integer :: ok
  call consume(3, 7, ok)
  if (ok == 3) then
    write(6,*) 'PASS 3:7'
  else
    write(6,*) 'FAIL 3:7 ', ok
  end if
  call consume(0, 9, ok)
  if (ok == 3) then
    write(6,*) 'PASS 0:9'
  else
    write(6,*) 'FAIL 0:9 ', ok
  end if
end program driver
