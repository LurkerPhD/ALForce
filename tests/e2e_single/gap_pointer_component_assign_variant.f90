! gap_pointer_component_assign_variant — discriminates the ASSOCIATED fix
! against the two proxy fixes the primary case cannot tell apart.
!
! The primary case (gap_pointer_component_assign) only ever calls
! two-argument ASSOCIATED with an ALLOCATED first operand and an ALLOCATED
! component as the target, and expects FALSE.  Two proxy fixes satisfy it:
!
!   (a) compare the DESCRIPTORS' OWN ADDRESSES — ``&p == &target``.  The
!       primary passes by luck (p and p%next are different objects), but
!       F2018 16.9.160 asks whether the two POINTERs designate the same
!       target, so ``r => p; associated(p, r)`` must be TRUE and this proxy
!       returns FALSE.
!
!   (b) drop the disassociation guard — ``p.data() == target.data()``.  The
!       primary passes because its operands are non-null, but two
!       DISASSOCIATED pointers both hold nullptr, so ``associated(null_p,
!       null_q)`` must be FALSE (gfortran: F) and this proxy returns TRUE.
!       A pointer that is not associated is associated with nothing, which
!       is part of the answer, not a redundant precondition.
!
! The discriminator is therefore the POINTER STATE of each operand
! (disassociated / aliased / distinct), not the component spelling: this
! case keeps the ``p%next`` TARGET form of the primary and adds the four
! state combinations above.  The authoritative rule is the runtime
! overload's test — both descriptors non-null AND designating one object.
!
! Fortran:  PASS (gfortran/ifort, all 4 configs; self-check prints PASS)
! alforce:  PASS on the runtime fix; FAIL on proxy (a) at 'alias' and on
!           proxy (b) at 'both null'.

module gap_ptr_comp_var_mod
  implicit none

  type :: node
    integer :: value = 0
    type(node), pointer :: next => null()
  end type node

contains

  ! Two disassociated pointer objects: not associated with each other.
  subroutine both_null(p, q, ok)
    type(node), pointer :: p, q
    logical, intent(out) :: ok
    nullify(p)
    nullify(q)
    ok = associated(p, q)
  end subroutine both_null

  ! Two distinct descriptors sharing one target: associated.
  subroutine alias(p, q, ok)
    type(node), pointer :: p, q
    logical, intent(out) :: ok
    q => p
    ok = associated(p, q)
  end subroutine alias

  ! A disassociated operand is associated with nothing, even when the other
  ! operand holds a target — the disassociation alone decides.
  subroutine one_null(ok)
    type(node), pointer :: p, q
    logical, intent(out) :: ok
    allocate(q)
    nullify(p)
    ok = associated(p, q)
    deallocate(q)
  end subroutine one_null

end module gap_ptr_comp_var_mod

program gap_pointer_component_assign_variant
  use gap_ptr_comp_var_mod
  implicit none
  type(node), pointer :: p, q
  logical :: a, b, c, ok

  ! (b) proxy detector: both operands disassociated → must be FALSE.
  call both_null(p, q, a)
  ! (a) proxy detector: distinct descriptors, same target → must be TRUE.
  allocate(p)
  p%value = 1
  call alias(p, q, b)
  ! one disassociated operand, allocated component target → must be FALSE.
  call one_null(c)

  ! The primary's own shape, kept so the two cases stay the same construct:
  ! an allocated pointer is not associated with its allocated component.
  allocate(p%next)
  ok = .not. associated(p, p%next)

  if ((.not. a) .and. b .and. (.not. c) .and. ok) then
    write(*,'(A)') 'gap_pointer_component_assign_variant: PASS'
  else
    write(*,'(A,4L2)') 'gap_pointer_component_assign_variant: FAIL', &
                       a, b, c, ok
    call exit(1)
  end if
end program gap_pointer_component_assign_variant
