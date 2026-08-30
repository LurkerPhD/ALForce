! gap_module_use_derived_type_transitive_variant — native Fortran entry point.
! Calls the converted subroutine then prints the module variable so the
! Fortran reference output is self-checking (write_f06 becomes .false.,
! write_op2 stays .true.).
program driver
  use desc_mod
  implicit none
  forc_out%write_f06 = .true.
  forc_out%write_op2 = .true.
  call cc_elfo
  write(6, '(l1)') forc_out%write_f06
  write(6, '(l1)') forc_out%write_op2
end program driver
