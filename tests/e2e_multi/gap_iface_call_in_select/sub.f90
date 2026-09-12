! gap_iface_call_in_select — the converted unit.  Its ONLY call to the native
! function SELEFUN is the SELECT CASE selector.  If the fallback forward
! declaration for SELEFUN is not emitted, this file's generated .cpp does not
! compile ('selefun_' was not declared in this scope).
subroutine choose(i, r)
  real :: selefun
  integer, intent(in) :: i
  real, intent(out) :: r
  select case (int(selefun(i)))
  case (3)
    r = 1.0
  case default
    r = 0.0
  end select
end subroutine
