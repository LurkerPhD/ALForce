! gap_error_stop_string_concat.f90 — `error stop <character concatenation>`
! Source: benchmark/028-tblite/tblite/src/tblite/io/hdf5.F90 (handle_iostat)
! Siblings: tblite/src/tblite/io/numpy/{load,loadz,save,savez}.f90
!
! `error stop "prefix " // action // " '" // filename // "'" // nl // msg`
! lowers to `f2c::fortran_error_stop(std::string(...) + ...)`, which passes a
! `std::string` temporary.  The runtime only provides overloads for
! `const char*`, `int`, and `const fstring_view&`, so g++ fails with:
!   error: no matching function for call to 'fortran_error_stop(std::string)'
!
! Fortran:   PASS (compiles and runs on all 4 configs, exit 0, empty stderr)
! alforce:   FAIL (BUILD_FAIL)
program gap_error_stop_string_concat
   implicit none
   character(len=:), allocatable :: msg

   call handle_iostat(0, msg, "sample.h5", "read")
   msg = "detail"
   call handle_iostat(0, msg, "sample.h5", "write")
   print '(A)', 'PASS'
contains
   subroutine handle_iostat(stat, msg, filename, action)
      integer, intent(in) :: stat
      character(len=:), allocatable, intent(in) :: msg
      character(len=*), intent(in) :: filename
      character(len=*), intent(in) :: action
      character(len=1), parameter :: nl = new_line('a')

      if (stat /= 0) then
         if (allocated(msg)) then
            error stop "Failed to " // action // " array from file '" // filename // "'" // nl // msg
         else
            error stop "Failed to " // action // " array from file '" // filename // "'"
         end if
      end if
   end subroutine handle_iostat
end program gap_error_stop_string_concat
