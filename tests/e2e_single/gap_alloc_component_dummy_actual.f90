! gap_alloc_component_dummy_actual
!
! An ALLOCATABLE array dummy is the ACTUAL itself (F2018 15.5.2.4 —
! argument association makes the dummy the actual; ALLOCATE / DEALLOCATE /
! MOVE_ALLOC act on it directly, with no copy-back).  So the actual must
! hand over the CALLER'S OWN array descriptor, whatever the actual's
! spelling is.
!
! The sibling case `gap_alloc_derived_elem_dummy_actual` established that
! for a plain named LOCAL, and `DeclResolutionPass` now declares a local
! ALLOCATABLE array as the native descriptor for exactly this reason.  A
! derived-type COMPONENT is not a symbol that pass sees: its C++ form is
! decided by the member mapping (`type_mapping.derived_type_member_to_cpp_
! member`), which still declared a deferred-shape ALLOCATABLE component as
! the plain `f2c::arr` container.  That object is not a descriptor at all,
! so the call site could only cross the ABI with its element buffer
! (`f2c_arg`'s view overload) while the callee's declaration reads its
! argument as a descriptor — the callee's DEALLOCATE released the caller's
! storage and its ALLOCATE wrote a descriptor-sized object over bytes
! belonging to the caller, and the process aborts in malloc
! (`Fatal glibc error: malloc.c ... sysmalloc: assertion failed`, exit
! 134).  It is the SAME root cause as the sibling case, one spelling of the
! actual further out: the declaration of the object that crosses.
!
!   ARM A (state)   after the callee reallocates through the dummy, the
!                   caller's component must have the callee's shape and
!                   value — gfortran gives T / 7 / 99.  Declared as
!                   `f2c::arr` the caller kept its OLD size and its old
!                   elements, so this arm prints F / 4 / 0.
!   ARM B (memory)  the releasing callee must free the caller's storage
!                   once: the program must reach its last statement and
!                   exit 0.  The broken form aborts first, in malloc.
!
! The CONTROL is the same two operations on a plain named LOCAL
! ALLOCATABLE array — the case the declaration authority DOES give a
! descriptor today — so the failure cannot be read as "an ALLOCATABLE dummy
! argument" as such.  The axis the two arms share is the dummy's
! declaration; the only thing that differs is where the actual's C++ object
! is declared.
!
! Fortran:   PASS (compiles & runs; exit 0; self-check prints OK)
! alforce:   FAIL (ARM A DIFF — F / 4 / 0 instead of T / 7 / 99;
!                   ARM B RUN_FAIL — abort in malloc, exit 134)

module gap_acd_mod
  implicit none
  type :: holder
     integer, allocatable :: c(:)
  end type holder
contains
  ! Reallocating callee: the dummy's new shape must be the caller's object.
  subroutine reshuffle(z)
    integer, allocatable, intent(inout) :: z(:)
    deallocate(z)
    allocate(z(7))
    z(7) = 99
  end subroutine reshuffle
  ! Releasing callee: the dummy's DEALLOCATE must release the caller's
  ! storage exactly once.
  subroutine release(z)
    integer, allocatable, intent(inout) :: z(:)
    deallocate(z)
  end subroutine release
end module gap_acd_mod

program gap_alloc_component_dummy_actual
  use gap_acd_mod
  implicit none
  type(holder) :: a
  integer, allocatable :: l(:)

  ! CONTROL — a plain named LOCAL ALLOCATABLE actual, descriptor-bearing
  ! today: same callee, same operations, only the actual's declaration
  ! differs.
  allocate(l(2))
  l(2) = 8
  call reshuffle(l)
  print *, 'control allocated', allocated(l)
  print *, 'control size', size(l)
  if (allocated(l) .and. size(l) == 7 .and. l(7) == 99) then
     print *, 'OK control'
  else
     print *, 'FAIL control'
  end if

  ! ARM A — component actual: the caller's component must hold what the
  ! callee's ALLOCATE wrote.
  allocate(a%c(4))
  a%c(4) = 5
  call reshuffle(a%c)
  print *, 'comp allocated', allocated(a%c)
  print *, 'comp size', size(a%c)
  print *, 'comp last', a%c(7)
  if (allocated(a%c) .and. size(a%c) == 7 .and. a%c(7) == 99) then
     print *, 'OK comp'
  else
     print *, 'FAIL comp'
  end if

  ! ARM B — component actual: releasing through the dummy frees the
  ! caller's storage once.  Nothing reads the component afterwards; the
  ! observable is that the program reaches its last statement and exits 0.
  call release(a%c)
  print *, 'comp released', .not. allocated(a%c)
  if (.not. allocated(a%c)) then
     print *, 'OK release'
  else
     print *, 'FAIL release'
  end if

  print *, 'SELF-CHECK-END'
end program gap_alloc_component_dummy_actual
