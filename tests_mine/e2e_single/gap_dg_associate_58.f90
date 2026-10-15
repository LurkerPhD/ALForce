! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / associate_58.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no match for ‘operator=’ (operand types are
! ‘f2c::array<f2c::fstring_dyn, 1, f2c::abi>’ {aka ‘f
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/104570
! The following used to cause an ICE because the string length
! evaluation of the (y) expression was not prepared to handle
! a non-scalar expression.

program p
   character(:), allocatable :: x(:)
   x = ['abc']
   call s
contains
   subroutine s
      associate (y => x)
         associate (z => (y))
            print *, z
         end associate
      end associate
   end
end

