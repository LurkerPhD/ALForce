! gap_module_use_derived_type_transitive_2 — native Fortran entry point.
! Calls the converted subroutine then prints the module variable so the
! Fortran reference output is self-checking: write_f06 becomes .false.
! (set by cc_stre), write_op2/write_pch stay .true. → prints F T T.
program driver
  use desc_mod
  implicit none
  stre_out%write_f06 = .true.
  stre_out%write_op2 = .true.
  stre_out%write_pch = .true.
  call cc_stre
  write(6, '(l1)') stre_out%write_f06
  write(6, '(l1)') stre_out%write_op2
  write(6, '(l1)') stre_out%write_pch
end program driver
