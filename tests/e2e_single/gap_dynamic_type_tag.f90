! gap_dynamic_type_tag — the DYNAMIC type of a CLASS(*) entity is a run-time
! fact, carried by the value's descriptor and read by SELECT TYPE.
!
! What this pins, in one program:
!   * a tag produced where a value is STORED (assignment, ALLOCATE SOURCE=,
!     pointer association, argument association) and consumed by a guard;
!   * the guard body typing of F2018 11.1.3 (inside a branch the associate
!     name has the guard's type) for a scalar, an array and a CHARACTER;
!   * MOVE_ALLOC carrying the tag with the value, including class(*) to
!     class(*);
!   * an actual bound to a PROCEDURE(iface) dummy crossing as the descriptor
!     its INTERFACE declares (class(*), target, intent(in)).
!
! All output is printed so a diff against the reference compiler decides it.
module dynamic_type_tag_m
  implicit none

  abstract interface
     function map_ifc(x) result(y)
       class(*), pointer            :: y
       class(*), target, intent(in) :: x
     end function map_ifc
  end interface

contains

  function map(x) result(y)
    class(*), pointer            :: y
    class(*), target, intent(in) :: x
    integer, target, save        :: store
    select type (x)
    type is (integer)
       store = x + 1
       y => store
    class default
       y => null()
    end select
  end function map

  function apply(f, n) result(r)
    procedure(map_ifc) :: f
    integer, intent(in) :: n
    class(*), pointer   :: r
    r => f(n)
  end function apply

end module dynamic_type_tag_m

program dynamic_type_tag
  use dynamic_type_tag_m
  implicit none

  class(*), allocatable :: s
  class(*), allocatable :: a(:)
  class(*), allocatable :: moved(:)
  integer, allocatable  :: src(:)
  integer, target       :: itarget = 41
  class(*), pointer     :: p
  character(3), target  :: ctarget = 'abc'

  ! ── scalar: assignment sets the dynamic type ──
  s = 7
  select type (s)
  type is (integer)
     print *, 'integer', s
  class default
     print *, 'wrong scalar tag'
  end select

  ! ── array: ALLOCATE(SOURCE=) sets it for the whole array ──
  allocate(src(3))
  src = [1, 2, 3]
  allocate(a, source=src)
  select type (a)
  type is (integer)
     print *, 'array', a(3), size(a)
  class default
     print *, 'wrong array tag'
  end select

  ! ── MOVE_ALLOC carries the tag (class(*) to class(*)) ──
  call move_alloc(a, moved)
  if (allocated(a)) stop 1
  select type (moved)
  type is (integer)
     print *, 'moved', moved(1) + moved(3)
  class default
     print *, 'wrong moved tag'
  end select

  ! ── pointer association records the dynamic type AND the CHARACTER len ──
  p => itarget
  select type (p)
  type is (integer)
     print *, 'pointer', p
  class default
     print *, 'wrong pointer tag'
  end select

  p => ctarget
  select type (p)
  type is (character(*))
     print *, 'char', len(p), p
  class default
     print *, 'wrong char tag'
  end select

  ! ── argument association through a PROCEDURE(iface) dummy ──
  p => apply(map, 5)
  select type (p)
  type is (integer)
     print *, 'iface', p
  class default
     print *, 'wrong iface tag'
  end select
end program dynamic_type_tag
