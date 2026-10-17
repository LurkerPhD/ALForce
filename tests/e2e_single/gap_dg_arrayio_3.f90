! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / arrayio_3.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘f2c::arr<f2c::fstring<12>, 2>::arr(int, int, const char [13])
! ------------------------------------------------------------------------

! { dg-do run }
! PR 21875 : Test formatted input/output to/from character arrays.
! This test deliberately exceeds the record length in a write and verifies
! the error message.  Contributed by Jerry DeLisle <jvdelisle@verizon.net>.
      program arrayio_3
      implicit none
      integer        :: i(6),j,ierr
      character(12)  :: r(4,2) = '0123456789AB'
 
! Write using a format string that defines a record greater than 
! the length of an element in the character array.

      i = (/(j,j=1,6)/)
      write(r,'(3(2x,i4/)/3(4x,i9/))', iostat=ierr) i
      if (ierr.ne.-2) STOP 1
      end program arrayio_3
