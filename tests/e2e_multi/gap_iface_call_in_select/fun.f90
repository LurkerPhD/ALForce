! gap_iface_call_in_select — a call appearing ONLY inside a SELECT CASE
! selector must still get its fallback forward declaration in the generated
! header.  Round-20 audit (group C, finding 1): collect_func_calls walked a
! narrower expression/statement set than the other two HIR walkers, so a call
! reached only through a SELECT CASE selector produced no extern declaration
! and the generated .cpp failed to compile ('selefun_' was not declared).
real function selefun(i)
  integer :: i
  selefun = real(i)
end function
