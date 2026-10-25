! ------------------------------------------------------------------------
! Separates the two readings of "a class(t) array loses its dynamic type":
!
!   (a) the ARRAY carries no tag at all (the declared element stayed the
!       monomorphic type, so no guard can be asked), versus
!   (b) the array carries a tag, but one tag per ELEMENT (so an element's
!       dynamic type could differ from the array's).
!
! F2018 7.3.2.2 says every element of a polymorphic array has the ARRAY's
! dynamic type, so (b) is not a legal reading — and this case makes the two
! observably different: the array is allocated with a DESCENDANT type
! through a type-spec, then a TYPE IS guard on the parent must NOT match
! (the dynamic type is the descendant, exactly), while TYPE IS on the
! descendant must.  An implementation that kept one tag per element, or
! that answered the guard from the DECLARED type, takes the other branch.
!
! It also pins the ALLOCATE half: ``allocate(nxt :: v(3))`` states the
! dynamic type in the statement (F2018 9.7.2.1), so the storage must be the
! DESCENDANT's and the component it adds must be writable.
! ------------------------------------------------------------------------

! { dg-do run }

module m
  type :: nbase
    integer :: a = 1
  end type nbase

  type, extends(nbase) :: nxt
    integer :: b = 2
  end type nxt
contains
  subroutine probe(v, hit_xt, hit_base, hit_default)
    class(nbase), intent(in) :: v(:)
    logical, intent(out) :: hit_xt, hit_base, hit_default
    hit_xt = .false.
    hit_base = .false.
    hit_default = .false.
    select type (v)
      type is (nxt)
        hit_xt = .true.
      type is (nbase)
        hit_base = .true.
      class default
        hit_default = .true.
    end select
  end subroutine probe
end module m

program p
  use m
  implicit none
  class(nbase), allocatable :: v(:)
  logical :: hit_xt, hit_base, hit_default
  integer :: i

  ! The statement states the dynamic type: every element is an nxt.
  allocate (nxt :: v(3))
  do i = 1, 3
    v(i)%a = 10 * i
  end do
  select type (v)
    type is (nxt)
      v(1)%b = 77
      if (v(3)%b /= 2) stop 1
  end select

  call probe(v, hit_xt, hit_base, hit_default)
  if (.not. hit_xt) stop 2
  if (hit_base) stop 3
  if (hit_default) stop 4

  ! Element access through the declared type still works, and the component
  ! the descendant adds is readable through a guarded view.
  if (any (v%a /= [10, 20, 30])) stop 5
  select type (v)
    type is (nxt)
      if (v(1)%b /= 77) stop 6
  end select

  ! The dynamic type is the ARRAY's, not per element (F2018 7.3.2.2): a
  ! SECTION of it answers the same guard, and the section's own shape is
  ! the section's.
  select type (w => v(2:3))
    type is (nxt)
      if (size (w) /= 2) stop 7
      if (w(2)%a /= 30) stop 8
    class default
      stop 9
  end select

  print *, 'ok'
end program p
