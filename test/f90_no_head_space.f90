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
