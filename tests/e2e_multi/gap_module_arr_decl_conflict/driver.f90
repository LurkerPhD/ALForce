program driver
  use mod, only: grid, ep
  implicit none
  call sub
  if (grid(1,1) == 10 .and. grid(2,1) == 20 .and. ep%a == 7) then
     print *, 'PASS: grid(1,1)=', grid(1,1), 'ep=', ep%a, ep%b
  else
     print *, 'FAIL: grid(1,1)=', grid(1,1), 'ep=', ep%a, ep%b
  end if
end program driver
