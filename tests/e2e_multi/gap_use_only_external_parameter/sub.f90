! gap_use_only_external_parameter — USE ... ONLY imports a PARAMETER
! constant from an external (unconverted) module; alforce emits an
! `extern f2c_r8 zero_` reference instead of inlining the literal, so the
! generated C++ links with an undefined reference.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EXPAND_MASS_DOFS.f90
!   USE CONSTANTS_1, ONLY : ZERO
! Prod cycle: EMG/EXPAND_MASS_DOFS  Failure: BUILD_FAIL
!   /usr/bin/ld: undefined reference to `zero_'
!
! Root cause: a PARAMETER (compile-time) constant imported via
!   USE <module>, ONLY: <PARAM> from an external module is treated like a
!   module data variable, so lowering emits `extern f2c_r8 zero_` plus a
!   reference.  Fortran PARAMETER constants emit no link-time symbol (the
!   compiler inlines them), so the reference is unresolved at link time.
subroutine get_zero(x)
  use gap_param_mod, only: zero
  implicit none
  real(8), intent(out) :: x
  x = zero
  if (x == 0.0d0) then
    write(6, '(a)') 'PASS'
  else
    write(6, '(a)') 'FAIL'
  endif
end subroutine get_zero
