! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / init_flag_6.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): exit 1 vs reference 0
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options "-finit-character=32" }

program init_flag_6
  call char_test
end program init_flag_6

! Test some initializations for both implicitly and
! explicitly declared local variables.
subroutine char_test
  character*1 c1
  character*8 c2, c3(5)
  character c4(10)
  if (c1 /= ' ') STOP 1
  if (c2 /= '        ') STOP 2
  if (c3(1) /= '        ') STOP 3
  if (c3(5) /= '        ') STOP 4
  if (c4(5) /= ' ') STOP 5
end subroutine char_test
        
