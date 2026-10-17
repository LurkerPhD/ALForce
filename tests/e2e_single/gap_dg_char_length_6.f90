! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / char_length_6.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no match
! for ‘operator!’ (operand type is ‘f2c::array<f2c_l4>’ {aka
! ‘f2c::arr<f2c_l4, 1>’})
! ------------------------------------------------------------------------

! { dg-do run }
!
program test
  character(2_8) :: c(2)
  logical :: l(2)

  c = "aa"
  l = c .eq. "aa"
  if (any (.not. l)) STOP 1

  call foo ([c(1)])
  l = c .eq. "aa"
  if (any (.not. l)) STOP 2

contains

  subroutine foo (c)
    character(2) :: c(1)
  end subroutine foo

end
