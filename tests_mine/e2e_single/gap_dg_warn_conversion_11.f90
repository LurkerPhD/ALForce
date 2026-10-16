! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / warn_conversion_11.f90
! Red: CONVERT_FAIL -- cluster parse-rejected-fallback
! Root cause (triage): the parser rejects the source and a fallback stub
! is emitted (E040: no HIR units)
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-Wconversion" }
! PR 86119 - this used to warn.
program proglen

implicit none

   class(*), allocatable :: s
   integer :: l2

   allocate(s, source = '123  ')

   select type(s)
   type is (character(len=*))
      l2 = len(s)
   end select

end program proglen
