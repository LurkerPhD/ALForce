! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / scratch_1.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): stdout differs (21 lines)
! ------------------------------------------------------------------------

! { dg-do run }
! Check that we can open more than 26 scratch files concurrently
  integer :: i
  do i = 1, 30
    print *, i
    open(100+i,status="scratch")
  end do
end
