! Discriminating variant for gap_use_rename_alias_in_contained_subroutine:
! the OTHER two directions of the shadow axis.
!
! Extending a host's USE-rename aliases to its CONTAINS tree must respect the
! child's OWN bindings — of ANY kind, not only a rename of its own.  The sibling
! variant pins the renames-vs-renames direction (the child rebinds the same
! spelling as another ALIAS), which a merge that applies the child's own rename
! map over the inherited one already gets right.  The directions it does NOT
! cover are the ones a naive merge actually breaks:
!
!   * the child binds the spelling with a LOCAL DECLARATION
!     (``integer :: json_ck``), and
!   * the child binds it with a PLAIN ``only:`` IMPORT from another module
!     (``use d_other, only: json_ck``) — not a rename.
!
! Both hide the host-associated alias of the same spelling (F2018 19.3.1: an
! entity in the child's own scope hides a host-associated one).  Wiring the
! host's alias map into the child's entry WITHOUT that test rewrites the child's
! own name to the host's alias target, which is wrong twice over:
!
!   * the local-declaration case emits an assignment to a ``constexpr``
!     (``ck = 77;`` -> "assignment of read-only variable") — no C++ build at
!     all, not merely a wrong value; and
!   * the plain-import case silently reads the HOST's constant (4) where the
!     child's own import gives 42 — a wrong value with no diagnostic.
!
! Every reference here is a RUNTIME one (no PARAMETER is initialized from an
! alias), so the variant isolates the shadow rule and does not entangle the
! separate, pre-existing same-file named-constant-collision behaviour of the
! constant fold.
!
! The host's alias (``json_ck => ck``, ck = 4) stays a CONTROL through
! ``host_ref`` (a contained subprogram reading the inherited alias): it must
! keep resolving, so a fix that simply drops the aliases is visible here too.
!
! Fortran: PASS (gfortran/ifort, i4 and i8 — prints `local=77 import=42 host=4`
!          then `SELF-CHECK PASS`, exit 0)
! alforce (before the alias work): FAIL (H007 + H008, no .cpp produced)
! alforce (alias widening WITHOUT the self-binding test): local=4 (or a build
!          error), import=4 — SELF-CHECK FAIL

module d_kinds
  implicit none
  integer, parameter, public :: ck = 4
end module d_kinds

! A different constant that happens to share the alias's spelling.
module d_other
  implicit none
  integer, parameter, public :: json_ck = 42
end module d_other

module d_mod
  use d_kinds, only: json_ck => ck
  implicit none
  private
  public :: report

contains

  ! (a) The child declares its OWN ``json_ck``: a local declaration hides the
  !     host-associated alias of that spelling.
  subroutine local_shadow(got)
    integer, intent(out) :: got
    integer :: json_ck
    json_ck = 77
    got = json_ck
  end subroutine local_shadow

  ! (b) The child plainly imports ``json_ck`` from another module: the child's
  !     own use association hides the host-associated alias.
  subroutine import_shadow(got)
    use d_other, only: json_ck
    integer, intent(out) :: got
    got = json_ck
  end subroutine import_shadow

  ! CONTROL: a sibling that binds nothing of its own sees the HOST's alias
  ! through host association — this is the case the base test pins.
  subroutine host_ref(got)
    integer, intent(out) :: got
    got = json_ck
  end subroutine host_ref

  subroutine report(ok)
    logical, intent(out) :: ok
    integer :: a, b, c
    call local_shadow(a)
    call import_shadow(b)
    call host_ref(c)
    write (*, '(A,I0,A,I0,A,I0)') 'local=', a, ' import=', b, ' host=', c
    ok = (a == 77) .and. (b == 42) .and. (c == 4)
  end subroutine report

end module d_mod

program p_shadow_decl_variant
  use d_mod, only: report
  implicit none
  logical :: ok
  call report(ok)
  if (ok) then
     write (*, '(A)') 'SELF-CHECK PASS'
  else
     write (*, '(A)') 'SELF-CHECK FAIL'
  end if
end program p_shadow_decl_variant
