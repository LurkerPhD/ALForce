! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / namelist_44.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): expected primary-expression before ‘default’
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR fortran/34530
!
! Skipping over comment line was not working
!
! Test case contributed by Harald Anlauf.
!
program gfcbug77
  implicit none

  character(len=128) :: file = ""
  logical            :: default
  namelist /BLACKLIST/ file, default
  integer, parameter :: nnml = 10
  default = .true.

  open (nnml, file='gfcbug77.nml')
  write(nnml,*) "&blacklist "           ! The trailing space breaks gfortran
  write(nnml,*) "  ! This is a comment within the namelist"
  write(nnml,*) "  file    = 'myfile'"
  write(nnml,*) "  default = F"
  write(nnml,*) "/"
  rewind(nnml)
  read (nnml, nml=BLACKLIST)
  close(nnml,status="delete")
  if(file /= "myfile" .or. default) STOP 1
!  write (*,nml=BLACKLIST)
end program gfcbug77
