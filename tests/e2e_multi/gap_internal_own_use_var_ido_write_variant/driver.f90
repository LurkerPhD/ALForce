! gap_internal_own_use_var_ido_write_variant — native Fortran entry point.
! Calls the converted subroutine so its WRITE implied-DO output (including the
! host-association marker column) is emitted on stdout, giving the Fortran
! reference output for the character-for-character diff.
program driver
  implicit none
  call gap_iow()
  write(6, '(a)') 'done'
end program driver
