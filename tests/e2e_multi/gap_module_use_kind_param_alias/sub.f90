! gap_module_use_kind_param_alias — converted subroutine USE-importing a
! kind parameter (LONG=8) and a mutable module variable (counter) from a
! CONVERTED module in another file (gap_kk_mod, defined in mod.f90).
!
! INTEGER(LONG) must resolve to an 8-byte integer and the KIND-suffixed
! literal 2_8**40 must be evaluated at 8 bytes (f2c::pow(f2c_i8(2), 40)) so
! the value 2**40 prints exactly; the module variable must be bound once as
! `auto &counter = F2C_ABI_MODULE(gap_kk_mod, counter);` and referenced
! through the alias.
!
! Before the fix the kind degraded to the default 4-byte integer, 2_8 was
! mis-lexed as 28 (int("2_8") treats '_' as a Python digit separator), and
! the LONG kind parameter itself was re-declared as a dangling
! `f2c_integer long_ = {0};` local.
subroutine bump()
  use gap_kk_mod, only: long, counter
  implicit none
  integer(long) :: i
  i = 2_8**40
  counter = counter + 1
  write(6, '(i20,1x,i4)') i, counter
end subroutine bump
