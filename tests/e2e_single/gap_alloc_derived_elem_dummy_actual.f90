! gap_alloc_derived_elem_dummy_actual
!
! An ALLOCATABLE array dummy is an object of the CALLER (F2018 15.5.2.4 —
! argument association makes the dummy the actual; ALLOCATE / DEALLOCATE /
! MOVE_ALLOC act on it directly, with no copy-back).  So the actual must
! hand over the CALLER'S OWN array descriptor.
!
! A local ALLOCATABLE array whose element is a DERIVED TYPE is not declared
! as that descriptor: `DeclResolutionPass` sets `owning_descriptor` only for
! a FUNDAMENTAL element (or a deferred-length CHARACTER one), so the local
! is emitted as the plain `f2c::arr` container, whose object is not a
! Fortran descriptor at all.  The call site then has nothing to forward and
! rebuilds a THROWAWAY descriptor over the caller's buffer with
! `from_contiguous(...)`.  Two measured consequences, one per arm below:
!
!   ARM A (state)  the callee's DEALLOCATE + ALLOCATE land on the throwaway,
!                  so the caller keeps its OLD size and its OLD (freed,
!                  then re-used) elements — gfortran gives T / 7 / 99.
!   ARM B (memory) the throwaway is an OWNING object over the caller's
!                  storage, so when it is destroyed it frees a block the
!                  caller's own container still holds and will free again:
!                  the program aborts with
!                  `free(): double free detected in tcache 2` (exit 134).
!
! The CONTROL arm is the same shape with an INTRINSIC element, which the
! declaration authority DOES give a descriptor — proving that the failure is
! the element type's absence from that set, and not "allocatable dummy" as
! such.  (Element type is not a Fortran concept here: the same ALLOCATABLE
! dummy receives a `type(t)` array and an `integer` array identically.)
!
! Fortran:   PASS (compiles & runs; exit 0; self-check prints OK)
! alforce:   FAIL (ARM A DIFF — size 5 / stale element instead of 7 / 99;
!                   ARM B RUN_FAIL — double free, exit 134)

module gap_ade_mod
  implicit none
  type :: pair
     integer :: v = 0
  end type pair
contains
  ! Reallocating callee: the dummy's new shape must be the caller's.
  subroutine widen(dum)
    type(pair), allocatable, intent(inout) :: dum(:)
    deallocate(dum)
    allocate(dum(7))
    dum(7)%v = 99
  end subroutine widen
  ! Releasing callee: the dummy's DEALLOCATE must release the caller's
  ! storage exactly once.
  subroutine release(dum)
    type(pair), allocatable, intent(inout) :: dum(:)
    deallocate(dum)
  end subroutine release
  ! The CONTROL pair: same two operations on an INTRINSIC element.
  subroutine widen_i(dum)
    integer, allocatable, intent(inout) :: dum(:)
    deallocate(dum)
    allocate(dum(3))
    dum(3) = 77
  end subroutine widen_i
end module gap_ade_mod

program gap_alloc_derived_elem_dummy_actual
  use gap_ade_mod
  implicit none
  type(pair), allocatable :: p(:)
  integer, allocatable    :: q(:)

  ! CONTROL — intrinsic element: descriptor-bearing local today.
  allocate(q(2))
  call widen_i(q)
  if (size(q) == 3 .and. q(3) == 77) then
     print *, 'OK control'
  else
     print *, 'FAIL control'
  end if

  ! ARM A — derived-type element: caller state after the callee reallocates.
  allocate(p(5))
  p(5)%v = 42
  call widen(p)
  print *, 'arm A allocated', allocated(p)
  print *, 'arm A size', size(p)
  if (allocated(p) .and. size(p) == 7 .and. p(7)%v == 99) then
     print *, 'OK arm A'
  else
     print *, 'FAIL arm A'
  end if

  ! ARM B — derived-type element: the callee releases the caller's storage.
  ! Nothing reads `p` afterwards; the observable is that the program reaches
  ! its last statement and exits without freeing the block twice.
  call release(p)
  if (.not. allocated(p)) then
     print *, 'OK arm B'
  else
     print *, 'FAIL arm B'
  end if

  print *, 'SELF-CHECK-END'
end program gap_alloc_derived_elem_dummy_actual
