! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / namelist_84.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘f2c::namelist_write_builder::add(const char [9], f2c::array<f
! ------------------------------------------------------------------------

! { dg-do run }
program namelist_delim_none
   implicit none
   character(512) :: internal_unit
   character(5), dimension(5) :: mystring
   real, dimension(4) :: somenum
   integer :: i
   namelist /mylist/ mystring, somenum
   mystring(1)='mon'
   mystring(2)='tue'
   mystring(3)='wed'
   mystring(4)='thu'
   mystring(5)='fri'
   somenum = reshape(source = (/ 2, 3, 5, 7 /), shape=shape(somenum))

   open(unit=10,status='scratch',delim='none')
   write(10, mylist)
   rewind(10)
   mystring = "xxxxx"
   rewind(10)
   do i=1,5
     read(10,'(a)') internal_unit
     if (i.eq.2 .and. internal_unit .ne. " MYSTRING=mon  tue  wed  thu  fri  ,") STOP 1
     if (scan(internal_unit,"""'").ne.0) print *, internal_unit
   end do
   close(10)
end program
