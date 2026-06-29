program gap_datetime
!
! Test: DATE_AND_TIME intrinsic subroutine
! NASTRAN-95: conmsg.f calls date_and_time
!
character(len=12) :: date, time, zone
integer :: values(8)
!
call date_and_time(date, time, zone, values)
!
write(*, '(a)') date
write(*, '(a)') time
write(*, '(a)') zone
write(*, '(8i6)') (values(i), i=1,8)
!
end program gap_datetime
