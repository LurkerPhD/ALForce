! gap_mixed_optional_alloc_char_out_dummy_abi — converted C++ consumer.
! Source: benchmark/028-tblite/tblite/build/_deps/toml-f-src/test/version/version.f90
! Prod cycle: build/_deps/toml-f-src/test/version/version.f90
!             failure: CRASHED toml-f/version (SEGFAULT, suite exited 8)
!
! Calls a native-Fortran module procedure whose dummy is
! `character(len=:), allocatable, intent(out), optional :: string` — the exact
! shape of tomlf_version::get_tomlf_version.
subroutine run_consumer(ok)
   use gap_opt_alloc_char_out_mod, only: get_version
   implicit none
   integer, intent(out) :: ok
   integer :: major, minor, patch
   character(len=:), allocatable :: version_string

   ok = 0
   major = -1
   minor = -1
   patch = -1

   ! Present optional deferred-length allocatable character intent(out)
   call get_version(major, minor, patch, string=version_string)
   if (.not. (major == 0 .and. minor == 5 .and. patch == 1)) return
   if (.not. (allocated(version_string) .and. len(version_string) == 5 &
       .and. version_string == '0.5.1')) return

   ! Call again when already allocated to a different length
   version_string = 'XX'
   call get_version(major, minor, patch, string=version_string)
   if (.not. (allocated(version_string) .and. len(version_string) == 5 &
       .and. version_string == '0.5.1')) return

   ! Absent optional dummy
   major = -1
   minor = -1
   patch = -1
   call get_version(major, minor, patch)
   if (.not. (major == 0 .and. minor == 5 .and. patch == 1)) return

   ok = 1
end subroutine run_consumer
