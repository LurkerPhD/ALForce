! gap_converted_extension_synth_vtab_deferred_order — native (unconverted) Fortran module.
! Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90
!         (abstract mchrg_model_type with mixed concrete and deferred bindings;
!          eeq.f90 converted to eeq.cpp while type.F90 stays native gfortran)
! Prod cycle: build/_deps/multicharge-src/src/multicharge/model/eeq.f90
!   (CRASHED: native multicharge_model_type::solve calls self%update through the
!    class vtable slot that the synthetic vtable filled with get_coulomb_derivs)
!
! The parent has two concrete bindings (solve, local) and three DEFERRED ones
! (update, get_x, get_y).  gfortran's own vtable order for the base type is
! [get_y, solve, local, update, get_x] when an extension supplies all
! bindings; the two concrete slots (solve=1, local=2) are the only ones
! visible in this native abstract type's vtable, so the deferred slots are
! NOT uniquely determined by the address matching alone.
module native_base_mod
   implicit none
   private
   public :: base_t, run_dispatch

   type, abstract :: base_t
      integer :: value = 0
   contains
      procedure :: solve => solve_impl
      procedure :: local => local_impl
      procedure(iface), deferred :: update
      procedure(iface), deferred :: get_x
      procedure(iface), deferred :: get_y
   end type base_t

   abstract interface
      subroutine iface(self, out)
         import :: base_t
         class(base_t), intent(in) :: self
         integer, intent(out) :: out
      end subroutine iface
   end interface

contains

   subroutine solve_impl(self, out)
      class(base_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 1
   end subroutine solve_impl

   subroutine local_impl(self, out)
      class(base_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 2
   end subroutine local_impl

   subroutine run_dispatch(self, out)
      class(base_t), intent(in) :: self
      integer, intent(out) :: out
      call self%update(out)
   end subroutine run_dispatch

end module native_base_mod
