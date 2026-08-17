program driver
  use mod, only: isolid, te, ep
  implicit none
  call sub
  if (isolid(1) == 42 .and. te(1,1) == 3.5d0 .and. ep%a == 7) then
     print *, 'PASS: isolid=', isolid(1), 'te=', te(1,1), 'ep=', ep%a, ep%b
  else
     print *, 'FAIL: isolid=', isolid(1), 'te=', te(1,1), 'ep=', ep%a, ep%b
  end if
end program driver
