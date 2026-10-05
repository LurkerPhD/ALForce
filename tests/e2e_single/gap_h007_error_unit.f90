! gap_h007_error_unit — H007 gate false positive: the ISO_FORTRAN_ENV
! ERROR_UNIT constant is not in INTRINSIC_MODULE_CONSTANTS, so
! intrinsic_module_constant_ref() returns None and H007 reports the name
! unresolved.
!
! Source: NASTRAN-95 mds/nastran.f90 (write(error_unit, ...)).
!
! Fortran:   PASS (prints PASS to stderr)
! alforce:   FAIL (H007: unit '...' references variable 'error_unit')
program gap_h007_error_unit
  use, intrinsic :: iso_fortran_env, only: error_unit
  write(error_unit, '(a)') 'PASS'
end program
