! gap_converted_extension_native_vtab_dispatch — native (unconverted) Fortran module.
! Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90
!         + src/multicharge/charge.f90 (get_charges)
! Prod cycle: test/unit/test_dftd4.f90 (CRASHED: SIGSEGV in
!   multicharge_charge::get_charges line 77 `call mchrg_model%local_charge(...)`)
!
! Defines an abstract type with a deferred type-bound procedure and a native
! subroutine that dispatches it on a class(base_t) dummy through the
! compiler's own class vtable.
module native_base_mod
   implicit none
   private
   public :: base_t, run_dispatch

   type, abstract :: base_t
      integer :: value = 0
   contains
      procedure(compute_iface), deferred :: compute
   end type base_t

   abstract interface
      subroutine compute_iface(self, out)
         import :: base_t
         class(base_t), intent(in) :: self
         integer, intent(out) :: out
      end subroutine compute_iface
   end interface

contains

   subroutine run_dispatch(self, out)
      class(base_t), intent(in) :: self
      integer, intent(out) :: out
      call self%compute(out)
   end subroutine run_dispatch

end module native_base_mod
