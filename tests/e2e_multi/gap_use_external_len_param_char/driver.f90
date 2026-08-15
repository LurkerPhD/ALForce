! gap_use_external_len_param_char — native Fortran entry point.
program driver
  implicit none
  ! Exercise the converted subroutine whose local CHARACTER variable length
  ! depends on an external-module PARAMETER.  The observable self-check is
  ! report(1) printing 'SUB1' (the initialized value of the local CHARACTER
  ! variable) and report(2) printing 'OTHER'.
  call report(1)
  call report(2)
end program driver
