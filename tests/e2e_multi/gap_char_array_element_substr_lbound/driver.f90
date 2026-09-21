! gap_char_array_element_substr_lbound — native Fortran entry point.
! All the work is in sub.f90, which IS converted: the defect lives in the
! generated C++ for the substring-of-an-element form, so the file carrying the
! character array must go through the pipeline for the test to have any
! information about it.
program driver
  implicit none
  call check()
end program driver
