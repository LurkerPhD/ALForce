! Helper subroutines called from generated C++ code to perform
! I/O through Fortran's runtime (which correctly handles unit 6
! after NASTRAN redirects it via OPEN).

subroutine f2c_write_alg_header(nout, title1, nanal, wd_val)
  implicit none
  integer, intent(in) :: nout
  integer, intent(in) :: title1(18)
  integer, intent(in) :: nanal
  integer, intent(in) :: wd_val
  
  write(nout, 20) title1, nanal, wd_val
20 format ( &
    1H1, /40X, &
    'ALG MODULE - COMPRESSOR DESIGN - CONTROL SECTION', &
    /40X, 48('*'), &
    //10X, 'TITLE = ', 18A4, &
    /10X, 'NUMBER OF ANALYTIC MEALINE BLADEROWS = ', I3, &
    /10X, 'THERE WILL BE ', A2, ' ENTRY TO THE AERODYNAMIC SECTION' &
  )
end subroutine

subroutine f2c_write_alg_entered(nout, uim)
  implicit none
  integer, intent(in) :: nout
  character(len=*), intent(in) :: uim
  
  write(nout, 40) uim
40 format (A, ' - MODULE ALG ENTERED.')
end subroutine
