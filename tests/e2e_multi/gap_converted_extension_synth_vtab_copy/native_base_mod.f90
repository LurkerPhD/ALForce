! gap_converted_extension_synth_vtab_copy — native (unconverted) Fortran module.
! Models src/dftbp/dftbplus/qdepextpotgen.f90 + src/dftbp/api/api.F90:663:
! abstract base type stays native Fortran; a native procedure receives a
! class(base_t) actual from converted C++ code and executes
! `allocate(copy, source=src)`.
module native_base_mod
   implicit none
   private
   public :: base_t, clone_and_eval

   type, abstract :: base_t
   contains
      procedure(eval_iface), deferred :: eval
   end type base_t

   abstract interface
      subroutine eval_iface(self, out)
         import :: base_t
         class(base_t), intent(in) :: self
         integer, intent(out) :: out
      end subroutine eval_iface
   end interface

contains

   subroutine clone_and_eval(src, out)
      class(base_t), intent(in) :: src
      integer, intent(out) :: out
      class(base_t), allocatable :: copy

      allocate(copy, source=src)
      call copy%eval(out)
      deallocate(copy)
   end subroutine clone_and_eval

end module native_base_mod
