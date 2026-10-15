! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / namelist_57.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: cannot convert ‘f2c::array<f2c::fstring<30> >’ {aka
! ‘f2c::arr<f2c::fstring<30>, 1>’} to ‘int’
! ------------------------------------------------------------------------

! { dg-do run }
! PR37294 Namelist I/O to array character internal units.
! Test case from adapted from PR by Jerry DeLisle <jvdelisle@gcc.gnu.org>
  character(30) :: line(3)
  namelist /stuff/ n
  n = 123
  line = ""
  write(line,nml=stuff)
  if (line(1) .ne. " &STUFF") STOP 1
  if (line(2) .ne. " N=123        ,") STOP 2
  if (line(3) .ne. " /") STOP 3
  end 
