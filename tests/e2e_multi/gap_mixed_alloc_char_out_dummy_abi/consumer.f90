! gap_mixed_alloc_char_out_dummy_abi — converted C++ consumer.
! Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/test/unit/main.f90
!         (suite_name/test_name: character(len=:), allocatable; passed to
!          mctc_env_system::get_argument, kept native Fortran)
! Prod cycle: build/_deps/multicharge-src/test/unit/main.f90
!             failure: CRASHED model/hessian/pbc/wignerseitz (suite exited 8)
!
! Calls a native-Fortran module procedure whose dummy is
! `character(len=:), allocatable, intent(out)` — the exact shape of
! mctc-lib's get_argument(idx, arg).
subroutine run_consumer(ok)
   use gap_alloc_char_out_mod, only: fill_arg
   implicit none
   integer, intent(out) :: ok
   character(len=:), allocatable :: arg

   call fill_arg(arg)

   if (allocated(arg) .and. len(arg) == 5 .and. arg == 'HELLO') then
      ok = 1
   else
      ok = 0
   end if
end subroutine run_consumer
