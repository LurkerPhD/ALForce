! gap_native_module_chained_param — a native (unconverted) module whose
! PARAMETER is defined in terms of ANOTHER PARAMETER in the same module:
!
!   integer, parameter :: base  = 2
!   integer, parameter :: total = base * 21
!
! Deepf2c inlines a named constant at every use site (Fortran emits no link
! symbol for one), so TOTAL must fold to 42 in the converted unit.  Folding a
! chained definition requires the module's own earlier constants as a value
! table, in declaration order.  Without that table the constant has no
! initializer, so the consumer treats it as an ordinary module variable and
! emits the mangled `F2C_ABI_MODULE(gap_chain_mod, total)` reference — a
! symbol that does not exist → BUILD_FAIL.
!
! Mirrors LAPACK's la_constants (seps = sulp * 0.5_sp, dsafmax = done /
! dsafmin, ...), which stays native in the ARPACK deck.
module gap_chain_mod
  implicit none
  integer, parameter :: base  = 2
  integer, parameter :: total = base * 21
  integer, parameter :: half  = total / 2
end module gap_chain_mod
