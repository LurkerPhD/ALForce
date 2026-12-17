! gap_mixed_alloc_char_out_dummy_abi — native (unconverted) Fortran module.
! Source: benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/env/system.f90
!         (subroutine get_argument(idx, arg))
! Prod cycle: build/_deps/multicharge-src/test/unit/main.f90
!             failure: CRASHED model/hessian/pbc/wignerseitz (suite exited 8)
!
! Root cause: gfortran's ABI for a deferred-length ALLOCATABLE CHARACTER
! scalar dummy (character(len=:), allocatable, intent(out) :: arg) passes
!   (1) a char** — the ADDRESS of the caller's plain char* variable, and
!   (2) a size_t* — a POINTER to the 8-byte length variable.
! Verified with -fdump-tree-original:
!   void fill_arg (character(kind=1)[1:*_arg] * & restrict arg,
!                  integer(kind=8) * _arg);
!   caller: fill_arg (arg, .arg);   ! arg is char*, .arg is integer(8)
! alforce lowers the converted C++ call site to
!   F2C_ABI_MODULE(..., fill_arg)(&arg, static_cast<f2c_i4>(len(arg)))
! — the address of its f2c::fortran_char descriptor ({size_t len_; void* data_})
! and the length BY VALUE (4-byte) instead of a pointer.  In the native callee
! *arg aliases the descriptor's len_ field (0), malloc succeeds, and the
! length store dereferences the length argument (0) -> SIGSEGV.
module gap_alloc_char_out_mod
   implicit none
   private
   public :: fill_arg

contains

   !> Mirror of mctc-lib get_argument's callee shape: an ALLOCATABLE
   !> deferred-length CHARACTER intent(out) dummy allocated in the callee.
   subroutine fill_arg(arg)
      character(len=:), allocatable, intent(out) :: arg

      allocate(character(len=5) :: arg)
      arg = 'HELLO'
   end subroutine fill_arg

end module gap_alloc_char_out_mod
