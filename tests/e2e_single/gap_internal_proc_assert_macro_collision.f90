! gap_internal_proc_assert_macro_collision.f90
! Source: benchmark/025-fftpack/fftpack/example/example_complex_transforms.f90
!         (internal `pure subroutine assert(assertion, description)`, called as
!          `call assert(...)`).  Same shape at
!          benchmark/028-tblite/tblite/test/mpi/main.f90:604.
! Production cycle: 025-fftpack example/example_complex_transforms.f90
! Failure: BUILD_FAIL
! Fortran: builds and runs (self-check on stdout)
! alforce: emits the internal procedure as a bare C++ identifier `assert`, so
!          the call site becomes `assert(cond, "msg", len)` and <cassert>'s
!          function-like macro hijacks it:
!            error: macro 'assert' passed 3 arguments, but takes just 1
program gap_internal_proc_assert_macro_collision
  implicit none

  ! Both calls run: the false one exercises the failure path of the helper.
  call assert(.true., "even N required")
  call assert(.false., "this helper is expected to report a failure")

contains

  subroutine assert(condition, description)
    logical, intent(in) :: condition
    character(len=*), intent(in) :: description
    if (condition) then
      print *, "ok: ", description
    else
      print *, "not ok: ", description
    end if
  end subroutine assert

end program gap_internal_proc_assert_macro_collision
