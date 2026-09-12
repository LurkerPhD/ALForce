! gap_iface_call_in_select — native Fortran entry point.
program driver
  real :: r
  call choose(3, r)
  if (abs(r - 1.0) < 1.0d-12) then
    print *, 'PASS: select-case call OK'
  else
    print *, 'FAIL: select-case call mismatch'
  end if
end program
