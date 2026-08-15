! gap_module_var_symbol_missing — native Fortran entry point.  It only calls
! setvals (which lives in the converted sub.cpp) and does NOT `USE m2`, so the
! mixed build does not need m2.mod — the module is fully replaced by C++.
program driver
  implicit none
  call setvals
end program driver
