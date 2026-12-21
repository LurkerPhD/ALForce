! gap_mixed_optional_alloc_char_out_dummy_abi — native (unconverted) Fortran module.
! Source: benchmark/028-tblite/tblite/build/_deps/toml-f-src/src/tomlf/version.f90
!         (subroutine get_tomlf_version(major, minor, patch, string))
! Prod cycle: build/_deps/toml-f-src/test/version/version.f90
!             failure: CRASHED toml-f/version (SEGFAULT, suite exited 8)
!
! Root cause: is_deferred_alloc_char_dummy() in src/alforce/hir/semantic_plans.py
! excludes OPTIONAL dummies (`and not optional`), so alforce lowers the call site
! to `F2C_ABI_MODULE(..., get_version)(&major, &minor, &patch, &version_string,
! static_cast<f2c_i4>(f2c::len<f2c_i4>(version_string)))`.
! In gfortran's ABI, an OPTIONAL deferred-length ALLOCATABLE CHARACTER scalar
! dummy still passes (char** data, int64_t* len) with data == NULL when absent.
! The native callee dereferences the length slot (0 passed by value) -> SIGSEGV.
module gap_opt_alloc_char_out_mod
   implicit none
   private
   public :: get_version

   character(len=*), parameter :: ver_str = "0.5.1"
   integer, parameter :: ver_major = 0
   integer, parameter :: ver_minor = 5
   integer, parameter :: ver_patch = 1

contains

   subroutine get_version(major, minor, patch, string)
      integer, intent(out), optional :: major
      integer, intent(out), optional :: minor
      integer, intent(out), optional :: patch
      character(len=:), allocatable, intent(out), optional :: string

      if (present(major)) major = ver_major
      if (present(minor)) minor = ver_minor
      if (present(patch)) patch = ver_patch
      if (present(string)) string = ver_str
   end subroutine get_version

end module gap_opt_alloc_char_out_mod
