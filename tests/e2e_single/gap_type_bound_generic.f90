! A GENERIC type-bound procedure: `generic, public :: get => get_i, get_r`
! names no single procedure, so the procedure a reference `o%get(x)` calls is
! chosen by the ACTUALS' types (F2018 15.5.2.4) — here an INTEGER actual picks
! the integer function, a REAL actual the real one.
!
! Both shapes of the reference are covered: the subroutine CALL form
! (`call o%set(7)`, whose actuals ride on the CALL while the member access
! carries none) and the function-reference form (`o%scale(2)`, whose actuals
! ride on the member access itself).  A trailing OPTIONAL dummy (`found`) is
! declared but not passed at one call site, which is how the corpora write
! these overloads.  Left unresolved, the member access stays untyped, the
! H008 gate rejects the unit and no .cpp is produced.
module gap_tbp_generic_mod
  implicit none
  type :: t
    integer :: n = 0
    real    :: r = 0.0
  contains
    procedure :: set_i
    procedure :: set_r
    generic, public :: set => set_i, set_r
    procedure :: scale_i
    procedure :: scale_r
    generic, public :: scale => scale_i, scale_r
    procedure :: pick_i
    procedure :: pick_r
    generic, public :: pick => pick_i, pick_r
  end type t
contains
  subroutine set_i(self, v)
    class(t), intent(inout) :: self
    integer, intent(in) :: v
    self%n = v
  end subroutine set_i
  subroutine set_r(self, v)
    class(t), intent(inout) :: self
    real, intent(in) :: v
    self%r = v
  end subroutine set_r
  integer function scale_i(self, k)
    class(t), intent(in) :: self
    integer, intent(in) :: k
    scale_i = self%n * k
  end function scale_i
  real function scale_r(self, k)
    class(t), intent(in) :: self
    real, intent(in) :: k
    scale_r = self%r * k
  end function scale_r
  integer function pick_i(self, k, found)
    class(t), intent(in) :: self
    integer, intent(in) :: k
    logical, intent(out), optional :: found
    if (present(found)) found = .true.
    pick_i = self%n + k
  end function pick_i
  real function pick_r(self, k, found)
    class(t), intent(in) :: self
    real, intent(in) :: k
    logical, intent(out), optional :: found
    if (present(found)) found = .true.
    pick_r = self%r + k
  end function pick_r
end module gap_tbp_generic_mod

program gap_type_bound_generic
  use gap_tbp_generic_mod
  implicit none
  type(t) :: x
  logical :: ok
  ok = .false.
  call x%set(7)          ! set_i: integer actual
  call x%set(2.5)        ! set_r: real actual
  print *, x%scale(2)    ! scale_i -> 14
  print *, x%scale(2.0)  ! scale_r -> 5.0
  print *, x%pick(3)     ! pick_i, optional found omitted -> 10
  print *, x%pick(1.5, ok)  ! pick_r -> 4.0
  print '(L1)', ok
end program gap_type_bound_generic
