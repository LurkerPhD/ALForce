! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / c_sizeof_6.f90
! Red: LINK_FAIL -- cluster same-file-unit-not-emitted
! Root cause (triage): g++ link rc=1 (undefined: c_sizeof_)
! ------------------------------------------------------------------------

! { dg-do compile }
!
program foo

   use iso_c_binding, only: c_int, c_char, c_sizeof

   integer(kind=c_int) :: i

   character(kind=c_char,len=1),parameter :: str2(4) = ["a","b","c","d"]

   i = c_sizeof(str2(1:3))

   if (i /= 3) STOP 1

end program foo

