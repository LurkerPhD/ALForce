! gap_interface_optional_assumed_shape_alloc_actual.f90
! Source: benchmark/027-dftd4/dftd4/src/dftd4/disp.f90 + model/d4.f90
!   (dftd4 stem conversion cycle; failing suites dftd4/model/periodic)
! Failure: DIFF (optional assumed-shape out dummy receives a copied descriptor)
! Fortran:   PASS (all 4 configs)
! alforce:   FAIL
!
! Root cause (observed in generated C++): when a local ALLOCATABLE array
! actual is passed to an OPTIONAL assumed-shape dummy of a deferred
! type-bound procedure (call through a CLASS dummy), the call site builds a
! hoisted descriptor temporary:
!   f2c::array<f2c_r8, 1, f2c::abi> _f2c_arg_N_descriptor = {};
!   if (_f2c_arg_N_pres)
!       _f2c_arg_N_descriptor = f2c::array<...>::from_strides(...);
! The assignment `_descriptor = from_strides(...)` runs fortran_array's
! deep-copy copy-assignment (`operator=(const fortran_array&)`), which
! allocates a fresh buffer and copies elements instead of binding the
! descriptor to the actual's storage.  The callee writes its intent(out)
! result into that temporary copy; the caller's actual stays unchanged.

module gap_iface_mod
   implicit none

   type, abstract :: base_t
   contains
      procedure(iface), deferred :: fill
   end type base_t

   abstract interface
      subroutine iface(self, src, out)
         import :: base_t
         class(base_t), intent(in) :: self
         real(8), intent(in) :: src(:)
         real(8), intent(out), optional :: out(:)
      end subroutine iface
   end interface

   type, extends(base_t) :: ext_t
   contains
      procedure :: fill => ext_fill
   end type ext_t

contains

   subroutine ext_fill(self, src, out)
      class(ext_t), intent(in) :: self
      real(8), intent(in) :: src(:)
      real(8), intent(out), optional :: out(:)
      integer :: i
      if (present(out)) then
         do i = 1, size(src)
            out(i) = src(i) * 2.0d0
         end do
      end if
   end subroutine ext_fill

   subroutine run_optional(model, src)
      class(base_t), intent(in) :: model
      real(8), intent(in) :: src(:)
      real(8), allocatable :: buf(:)
      integer :: i
      allocate(buf(size(src)))
      buf = 0.0d0
      call model%fill(src, buf)
      do i = 1, size(src)
         print '(f6.1)', buf(i)
      end do
      if (all(abs(buf - 2.0d0 * src) < 1.0d-12)) then
         print *, 'PASS'
      else
         print *, 'FAIL'
      end if
   end subroutine run_optional

end module gap_iface_mod

program gap_interface_optional_assumed_shape_alloc_actual
   use gap_iface_mod
   implicit none
   type(ext_t) :: m
   real(8) :: src(4)
   src = [1.0d0, 2.0d0, 3.0d0, 4.0d0]
   call run_optional(m, src)
end program gap_interface_optional_assumed_shape_alloc_actual
