! gap_derived_type_dummy_arg_use_imported — native Fortran driver: calls the
! converted module subroutine with a local derived-type actual argument and
! prints the components so the output is self-checking.
program driver
  use types_mod, only: output_targets
  use compute_targets_mod, only: compute_output_targets
  implicit none
  type(output_targets) :: req

  req%write_f06 = .false.
  req%write_op2 = .false.
  req%write_pch = .false.
  call compute_output_targets(req)
  write(6, '(l1)') req%write_f06
  write(6, '(l1)') req%write_op2
  write(6, '(l1)') req%write_pch
end program driver
