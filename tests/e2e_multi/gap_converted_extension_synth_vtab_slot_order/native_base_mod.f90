! gap_converted_extension_synth_vtab_slot_order — native (unconverted) Fortran module.
! Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90
!         + multicharge/charge.f90 (get_charges dispatching mchrg_model%local_charge)
! Prod cycle: test/unit/test_dftd4.f90 ("Hessian charge failure", CRASHED SIGSEGV in
!   native eeq::update reached from get_charges' `call mchrg_model%local_charge`)
!
! The abstract base type declares FOUR type-bound procedures.  gfortran lays the
! vtable slots out in its own internal order, not in declaration order, while
! alforce's synthetic vtable lists them in declaration order.
module native_base_mod
   implicit none
   private
   public :: base_t, run_dispatch

   type, abstract :: base_t
      integer :: value = 0
   contains
      procedure(iface_a), deferred :: zeta
      procedure :: alpha => alpha_impl
      procedure :: mid => mid_impl
      procedure(iface_b), deferred :: beta
   end type base_t

   abstract interface
      subroutine iface_a(self, out)
         import :: base_t
         class(base_t), intent(in) :: self
         integer, intent(out) :: out
      end subroutine iface_a
      subroutine iface_b(self, out)
         import :: base_t
         class(base_t), intent(in) :: self
         integer, intent(out) :: out
      end subroutine iface_b
   end interface

contains

   subroutine alpha_impl(self, out)
      class(base_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 1
   end subroutine alpha_impl

   subroutine mid_impl(self, out)
      class(base_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 2
   end subroutine mid_impl

   subroutine run_dispatch(self, out)
      class(base_t), intent(in) :: self
      integer, intent(out) :: out
      call self%alpha(out)
   end subroutine run_dispatch

end module native_base_mod
