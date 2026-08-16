! gap_module_use_derived_type — native Fortran entry point.
! Calls the converted subroutine then prints the module variable so the
! Fortran reference output is self-checking (write_f06 becomes .false.,
! write_op2 stays default-initialized logical).
program driver
  use output_targets_mod
  implicit none
  spcf_out%write_f06 = .true.
  spcf_out%write_op2 = .true.
  call cc_spcf
  write(6, '(l1)') spcf_out%write_f06
  write(6, '(l1)') spcf_out%write_op2
end program driver
