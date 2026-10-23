! ------------------------------------------------------------------------
! Discriminating variant for gap_dg_intent_out_20.
!
! The parent case cannot say which half is wrong: it reaches the
! constructor through an assumed-RANK dummy, so a crash there is equally
! explained by the constructor or by the rank-erased dummy's handling.
! This case keeps only the FIRST half.
!
! F2018 7.5.10.2: when an allocatable component's constructor expression
! is NOT an allocatable entity, "the component has an allocation status of
! allocated" and "the value is that of the expression".  The component
! therefore owns a COPY — writing the source afterwards must not be
! visible through the component, and DEALLOCATE of the component must
! release storage it allocated itself.
!
! Red before the fix: the component aliased the actual, so the second
! print showed 99 (and the parent case's `free(): invalid pointer` is the
! same alias reaching an already-dead temporary).
! ------------------------------------------------------------------------

! { dg-do run }

program p
  implicit none
  type t
    integer :: i
  end type t
  type u
    class(t), allocatable :: ta
  end type u
  type(u) :: x
  type(t) :: v

  v%i = 7
  x = u(v)
  v%i = 99
  if (.not. allocated(x%ta)) stop 1
  print *, x%ta%i
  deallocate(x%ta)
  if (allocated(x%ta)) stop 3
  print *, 0
end program p
