! gap_char_dummy_shadow_module_array_variant — discriminating variant:
! the shadowing entity is a CONTAINS-internal LOCAL VARIABLE (not a dummy),
! and the shadowed name is consumed by BOTH an expression reference and a
! forwarded CALL.  Proxy fixes that only teach the call-argument
! classification about DUMMY shadows fail here:
!   - is_dummy-only shadow checks (the shadowing title is a local
!     variable, not a dummy) → the descriptor path still fires on the
!     forwarded CALL → ``title.base()`` on the f2c::fstring local →
!     BUILD_FAIL, exactly like the parent gap;
!   - call-path-only fixes (expression lowering still resolves the name to
!     the module descriptor via external_module_var_ref) → ``out = title``
!     references F2C_ABI_MODULE(gap_shadow_mod, title) (a native-Fortran
!     descriptor) instead of the local fstring → type mismatch / DIFF.
! The root fix (external_module_var_info consults the scoped symbol table:
! any real local declaration — dummy OR local variable — shadows the USE
! import) passes.
!
! Fortran:   PASS (prints CALLEE: LOCAL TITLE / LOCAL TITLE)
! alforce:   FAIL under proxy fixes (BUILD_FAIL / DIFF)
! alforce:   PASS under the root fix
subroutine host
  use gap_shadow_mod
  implicit none

  call inner()
contains
  subroutine inner()
    character(len=128) :: title      ! local var shadows the USE import
    character(len=128) :: out
    title = 'LOCAL TITLE'
    out = title
    call callee(title)
    write(*, '(a)') trim(out)
  end subroutine inner
end subroutine host
