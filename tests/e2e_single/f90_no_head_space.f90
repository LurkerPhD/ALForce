! F2C_EXPECT_EXIT 1 -- this program is a computed-goto test: b=1 < 3, so it
! takes the `stop 1` branch.  Exiting 1 is the assertion (the branch was
! reached); it is a deliberate `stop`, not a crash.
subroutine myprint(a)
integer a
print*, a
end

program main
implicit none
integer b
b = 1
call myprint(b)
if (b < 3)then
goto 10
else
goto 20
endif
10 print*,"b<3"
stop 1
20 print*,"b>=3"
stop 2
end program main
