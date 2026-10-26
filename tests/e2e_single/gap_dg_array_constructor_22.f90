! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / array_constructor_22.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘_f2c_retbuf_my_string’ was not declared in this scope
! ------------------------------------------------------------------------

! { dg-do compile }
! NEEDS_NO_INIT_ZERO — `h4` below is an array of HUGE(1) zero-byte
! CHARACTER(0) elements (F2018 16.9.134 Case (iii) makes
! `minval` of a zero-size array the largest magnitude the type
! supports).  The configuration's -finit-local-zero /
! -finit-character=32 initialise EVERY element, so the reference
! build never finishes at -i8 (25 s, then SIGKILL; 5 ms without).
! The marker turns those two flags off for this source alone; the
! extent and the result length are identical either way.
! { dg-options "-Wzerotrip" }
! PR34990 ICE in gfc_typenode_for_spec, at fortran/trans-types.c:842
! Test case that of the reporters.
module test 
   implicit none 
   contains 
      function my_string(x) 
         integer i 
         real, intent(in) :: x(:) 
         character(0) h4(1:minval([(1,i=1,0)],1)) ! { dg-warning "will be executed zero times" }
         character(0) sv1(size(x,1):size(h4)) 
         character(0) sv2(2*lbound(sv1,1):size(h4)) 
         character(lbound(sv2,1)-3) my_string 

         do i = 1, len(my_string) 
            my_string(i:i) = achar(modulo(i-1,10)+iachar('0')) 
         end do 
      end function my_string 
end module test 

program len_test 
   use test 
   implicit none 
   real x(7) 

   write(*,*) my_string(x) 
end program len_test
