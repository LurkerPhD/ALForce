! Native Fortran consumer (analogous to MYSTRAN's Interfaces .f90 units):
! reads the module variables' initializer values at runtime.  The value is
! authoritative only when BOTH the stub .mod compiles AND the generated
! C++ module global carries the static initializer — this is what
! discriminates the full fix from a stub-only / init-dropping fix.
PROGRAM MAIN
  USE GAP_CONSUMER_VARIANT
  IMPLICIT NONE
  IF (COMM(0) == '0' .AND. IERRFL(1) == 'N') THEN
    WRITE(*, '(A)') 'gap_module_stub_implied_do_init_variant_ok'
  ELSE
    WRITE(*, '(A)') 'gap_module_stub_implied_do_init_variant_WRONG'
  END IF
END PROGRAM MAIN
