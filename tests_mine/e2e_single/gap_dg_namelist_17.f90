! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / namelist_17.f90
! Red: CPP_BUILD_FAIL -- cluster io-namelist-runtime
! Root cause (triage): the namelist I/O builder's API does not match the
! emitted call: no matching function for call to
! ‘f2c::namelist_read_builder::add(const char [2], f2c::array<f2c
! ------------------------------------------------------------------------

!{ dg-do run }
! Tests namelist on logical variables
! provided by Paul Thomas - pault@gcc.gnu.org

program namelist_17
  logical, dimension(2)        ::   l
  namelist /mynml/ l
  l = (/.true., .false./)

  open (10, status = "scratch")
  write (10, '(A)') "&mynml l = F T /"
  rewind (10)
  
  read (10, mynml, iostat = ier)
  if (ier .ne. 0) STOP 1
  close (10)

  open (10, status = "scratch")
  write (10, mynml, iostat = ier)
  if (ier .ne. 0) STOP 2
  rewind (10)

  l = (/.true., .false./)
  read (10, mynml, iostat = ier)
  if (ier .ne. 0) STOP 3
  close (10)

  if (l(1) .or. (.not.l(2))) STOP 4

end program namelist_17 
