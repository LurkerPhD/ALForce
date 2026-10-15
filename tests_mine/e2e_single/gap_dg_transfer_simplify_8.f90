! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / transfer_simplify_8.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no match for ‘operator!=’ (operand types are
! ‘f2c::ptr_array<f2c::fstring<1> >’ and ‘f2c::array
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options "-O0" }
! PR fortran/34537
! simplify_transfer used to ICE on divide by zero for cases like this,
! where the mold expression is a non-constant character expression.
!
! Testcase contributed by Tobias Burnus <burnus@gcc.gnu.org >
!
  character, pointer :: ptr(:)
  character(8) :: a
  allocate(ptr(9))
  ptr = transfer('Sample#0'//achar(0),ptr) ! Causes ICE
  if (any (ptr .ne. ['S','a','m','p','l','e','#','0',achar(0)])) STOP 1
  call test(a)
  if (a .ne. 'Sample#2') STOP 2
contains
  subroutine test(a)
    character(len=*) :: a
    a = transfer('Sample#2',a)
  end subroutine test
end
