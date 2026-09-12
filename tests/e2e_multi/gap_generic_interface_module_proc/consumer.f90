! gap_generic_interface_module_proc — a NAMED generic interface over a module
! procedure, called through the generic name.
!
!   interface gen
!     module procedure gi
!   end interface
!   k = gen(j) + 1
!
! Fortran resolves `gen` to the specific `gi` and calls __gm_MOD_gi.
! deepf2c emitted the generic name VERBATIM (`gen(j)`), which is not a symbol
! that exists at all — the generated C++ does not link.
subroutine s(j, k)
  use gm
  implicit none
  integer, intent(in) :: j
  integer, intent(out) :: k
  interface gen
    module procedure gi
  end interface
  k = gen(j) + 1
end subroutine s
