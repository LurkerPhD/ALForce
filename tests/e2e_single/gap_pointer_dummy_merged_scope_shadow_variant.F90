! gap_pointer_dummy_merged_scope_shadow_variant — discriminates the per-scope
! fix against the one-line proxy of flipping which symbol the MERGED view keeps.
!
! The primary case (gap_pointer_dummy_merged_scope_shadow) declares the pointer
! dummy FIRST and the plain dummy LAST.  A merged view keeps the LAST scope's
! symbol, so the pointer one is the one that loses — and a "fix" that merely
! reversed the merge (``merged.setdefault`` instead of ``merged.update``) would
! make exactly that case pass while changing nothing about the defect: still
! one symbol per name, still one scope rewritten.
!
! This variant puts BOTH orderings in one program:
!   * ``p`` — pointer dummy first, plain dummy last (the primary's order)
!   * ``q`` — plain dummy first, pointer dummy last (the reverse)
!
!   merged view, LAST wins (the original defect): ``p`` fails
!   merged view, FIRST wins (the proxy fix):     ``q`` fails
!   every scope rewritten (the real fix):        both pass
!
! So neither a merge-order choice nor any other single-symbol rewrite can pass
! this file: the declaration and its uses must agree in BOTH units of BOTH
! names, which only rewriting each scope's own HirSymbol yields.
!
! Fortran:  PASS (gfortran/ifort, i4/i8; self-check prints OK, exit 0)
! alforce:  FAIL before the fix (CPP_BUILD_FAIL — the pointer unit emits
!           `node& p = *static_cast<node*>(_p_p);` against a descriptor)

module gap_ptr_scope_var_mod
  implicit none

  type :: node
    integer :: x = 0
    type(node), pointer :: next => null()
  end type node

contains

  ! ── p: pointer dummy declared FIRST, plain dummy LAST ──
  subroutine set_p(p)
    type(node), pointer :: p
    nullify(p)
    allocate(p)
    p%x = 11
  end subroutine set_p

  subroutine use_p(p, v)
    type(node), intent(in) :: p
    integer, intent(out) :: v
    v = p%x
  end subroutine use_p

  ! ── q: plain dummy declared FIRST, pointer dummy LAST ──
  subroutine use_q(q, v)
    type(node), intent(in) :: q
    integer, intent(out) :: v
    v = q%x
  end subroutine use_q

  subroutine set_q(q)
    type(node), pointer :: q
    nullify(q)
    allocate(q)
    q%x = 22
  end subroutine set_q

end module gap_ptr_scope_var_mod

program gap_pointer_dummy_merged_scope_shadow_variant
  use gap_ptr_scope_var_mod
  implicit none
  type(node), pointer :: a, b
  type(node) :: n, m
  integer :: v, w

  call set_p(a)
  call set_q(b)
  n%x = 7
  m%x = 9
  call use_p(n, v)
  call use_q(m, w)

  if (a%x == 11 .and. v == 7 .and. b%x == 22 .and. w == 9) then
    write(*,'(A)') 'gap_pointer_dummy_merged_scope_shadow_variant: PASS (11, 7, 22, 9)'
  else
    write(*,'(A,4(I0,A))') 'gap_pointer_dummy_merged_scope_shadow_variant: FAIL (', &
      a%x, ', ', v, ', ', b%x, ', ', w, ')'
    call exit(1)
  end if

  deallocate(a)
  deallocate(b)
end program gap_pointer_dummy_merged_scope_shadow_variant
