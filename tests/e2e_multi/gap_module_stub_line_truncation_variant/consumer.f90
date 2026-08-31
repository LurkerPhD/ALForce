! gap_module_stub_line_truncation_variant — still-Fortran consumer of the
! converted module.  It USEs long_str_mod and must resolve LONG_STR against
! long_str_mod.mod, which the pipeline never emits when the stub compile is
! truncated (line truncation) -> BUILD_FAIL in the mixed build.
subroutine show()
  use long_str_mod, only: LONG_STR
  implicit none
  integer :: n
  n = len_trim(LONG_STR)
  write(*, '(I0)') n
  write(*, '(A)') LONG_STR(1:3)
  write(*, '(A)') LONG_STR(n-2:n)
end subroutine show
