! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / namelist_58.f90
! Red: CPP_BUILD_FAIL -- cluster io-namelist-runtime
! Root cause (triage): the namelist I/O builder's API does not match the
! emitted call: no matching function for call to
! ‘f2c::namelist_read_builder::add(const char [10], tao_plot_page
! ------------------------------------------------------------------------

! { dg-do run }
! PR40853 Error in namelist IO.
! Test case derived from example given in PR. < jvdelisle@gcc.gnu.org >
program test
  implicit none
  type tao_title_struct
    character(2) justify   
  end type
  type tao_plot_page_struct
    real shape_height_max 
    type (tao_title_struct) title ! Comment this line out and the bug goes away.
    real size(2)
  end type
  type (tao_plot_page_struct) plot_page
  namelist / params / plot_page
  open (10, status="scratch")
  write(10,'(a)')"  &params"
  write(10,'(a)')"  plot_page%size=5 , 2,"
  write(10,'(a)')"/"
  rewind(10)
  read (10, nml = params)
  if (any(plot_page%size .ne. (/ 5, 2 /))) STOP 1
  close (10)
end program

