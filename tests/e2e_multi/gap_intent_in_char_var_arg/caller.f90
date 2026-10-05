! gap_intent_in_char_var_arg — caller.f90
!
! Mirrors benchmarks/MYSTRAN/Source/LK9/L92/CALC_ELEM_STRAINS.f90:
! a subroutine whose CHARACTER(1) dummies are INTENT(IN) and which
! forwards them to a sibling subroutine (ONE_D_STRAIN_OUTPUTS &
! friends there, GAP_CALLEE here).
!
! alforce FAIL: lowering types INTENT(IN) CHARACTER dummies as
! `const f2c::fstring<1>&`, and the call site passes write_ogel.data()
! / write_femap.data() — const char* — to the callee's generated
! `void*` parameter.  g++: 'invalid conversion from const void* to
! void* [-fpermissive]' (same error as CALC_ELEM_STRAINS.cpp:33).
subroutine gap_caller(size_allocated, num1, num_femap_rows, write_ogel, write_femap)
  implicit none
  integer, intent(in) :: size_allocated
  integer, intent(inout) :: num1
  integer, intent(in) :: num_femap_rows
  character(1), intent(in) :: write_ogel
  character(1), intent(in) :: write_femap
  call gap_callee(size_allocated, num1, num_femap_rows, write_ogel, write_femap)
  if (num1 == 1) then
    print *, 'GAP OK: NUM1=', num1
  else
    print *, 'GAP FAIL: NUM1=', num1
  end if
end subroutine gap_caller
