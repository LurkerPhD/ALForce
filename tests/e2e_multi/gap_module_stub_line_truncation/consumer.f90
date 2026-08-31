! gap_module_stub_line_truncation — still-Fortran consumer of the converted
! module.  It USEs long_mod and must resolve `NAMES` against long_mod.mod,
! which the pipeline never emits (stub compile truncated) → BUILD_FAIL in
! the mixed build.
subroutine show()
  use long_mod, only: NAMES
  implicit none
  write(*, '(A)') trim(NAMES(3))
  write(*, '(A)') trim(NAMES(40))
end subroutine show
