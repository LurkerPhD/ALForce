! gap_module_stub_line_truncation_variant — native Fortran entry point.
! Calls the (still-Fortran) consumer so the reference output is
! self-checking: the wrapped literal must reassemble to exactly 150 'A's.
program driver
  implicit none
  call show()
end program driver
