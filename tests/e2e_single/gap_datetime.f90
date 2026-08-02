program gap_datetime
!
! Test: DATE_AND_TIME intrinsic subroutine
! NASTRAN-95: conmsg.f calls date_and_time
!
character(len=12) :: date, time, zone
integer :: values(8)
!
! DATE_AND_TIME is non-deterministic (time-dependent).
! Just verify the call compiles and runs without error.
call date_and_time(date, time, zone, values)
!
if (date(1:1) == ' ') then
    write(*, '(a)') 'FAIL: date not set'
else
    write(*, '(a)') 'date_and_time OK'
end if
!
end program gap_datetime
