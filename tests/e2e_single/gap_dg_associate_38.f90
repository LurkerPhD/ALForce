! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / associate_38.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics:
! ‘f2c::array<ty1, 1, f2c::ext<3, 1>, f2c::own>’ {aka ‘class
! f2c::farrs<ty1, 3, 1>’} has no member named ‘i’
! ------------------------------------------------------------------------

! { dg-do run }
!
! Test the fix for PR49636 in which the 'span' of 'ty1' was not used
! in the descriptor of 'i'.
!
! Contributed by Fred Krogh  <fkrogh#gcc@mathalacarte.com>
!
program test
  type ty1
    integer :: k
    integer :: i
  end type ty1
  type ty2
    type(ty1) :: j(3)
  end type ty2

  type(ty2) t2
  t2%j(1:3)%i = [ 1, 3, 5 ]
  associate (i=>t2%j%i)
    if (any (t2%j(1:3)%i .ne. i(1:3))) stop 1
  end associate
end program test
