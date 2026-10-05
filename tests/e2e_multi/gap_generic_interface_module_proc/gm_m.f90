! gap_generic_interface_module_proc — the module that defines both the generic
! interface and the specific procedure it names.
!
!   interface gen
!     module procedure gi
!   end interface
!
! Fortran resolves a call through `gen` to the specific `gi` and links it as
! __gm_MOD_gi (verified against gfortran).  alforce emitted the generic name
! VERBATIM at the call site, which is not a symbol that exists at all — the
! generated C++ did not compile:
!
!   consumer.cpp:18:9: error: 'gen' was not declared in this scope
module gm
  implicit none
  interface gen
    module procedure gi
  end interface
contains
  integer function gi(j)
    integer, intent(in) :: j
    gi = j + 1
  end function gi
end module gm
