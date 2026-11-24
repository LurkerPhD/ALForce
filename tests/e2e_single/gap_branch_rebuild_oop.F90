module branch_oop_mod
  implicit none

#ifdef ALT_OOP
  integer, parameter :: OOP_BONUS = 5
#else
  integer, parameter :: OOP_BONUS = 2
#endif

  type :: base_t
    integer :: x = 10
  contains
    procedure, pass(self) :: score => base_score
    procedure, nopass :: tag => base_tag
  end type base_t

  type, extends(base_t) :: mid_t
    integer :: y = 20
  contains
    procedure, pass(self) :: score => mid_score
  end type mid_t

  type :: comp_t
    integer :: v = 1
  contains
    procedure :: assign_comp
    generic :: assignment(=) => assign_comp
    final :: fin_comp
  end type comp_t

  type :: holder_t
    type(comp_t) :: c
  end type holder_t

  interface operator(.plus.)
    module procedure add_base
  end interface

  integer :: final_hits = 0

contains

  integer function base_score(self)
    class(base_t), intent(in) :: self
    base_score = self%x
  end function base_score

  integer function mid_score(self)
    class(mid_t), intent(in) :: self
    mid_score = self%x + self%y + OOP_BONUS
  end function mid_score

  integer function base_tag()
    base_tag = 77
  end function base_tag

  type(base_t) function add_base(a, b)
    type(base_t), intent(in) :: a, b
    add_base%x = a%x + b%x
  end function add_base

  subroutine assign_comp(lhs, rhs)
    class(comp_t), intent(out) :: lhs
    type(comp_t), intent(in) :: rhs
    lhs%v = rhs%v + 100
  end subroutine assign_comp

  subroutine fin_comp(obj)
    type(comp_t), intent(inout) :: obj
    final_hits = final_hits + obj%v
  end subroutine fin_comp

  integer function eval_poly(obj)
    class(*), intent(in) :: obj
    select type (obj)
    type is (integer)
      eval_poly = obj * 2
    class is (base_t)
      eval_poly = obj%score()
    class default
      eval_poly = -1
    end select
  end function eval_poly

end module branch_oop_mod

program gap_branch_rebuild_oop
  use branch_oop_mod
  implicit none
  class(base_t), allocatable :: p
  type(mid_t) :: m
  type(base_t) :: b1, b2, b3
  type(holder_t) :: h1, h2
  integer :: iv

#ifdef ALT_OOP
  allocate(base_t :: p)
#else
  allocate(mid_t :: p)
#endif
  p%x = 11
  select type (p)
  type is (mid_t)
    p%y = 22
  end select

  print '(I0)', eval_poly(p)
  iv = 9
  print '(I0)', eval_poly(iv)
  print '(L1,1X,L1)', same_type_as(p, m), extends_type_of(p, b1)
  print '(I0)', p%tag()

  b1%x = 3
  b2%x = 4
  b3 = b1 .plus. b2
  print '(I0)', b3%x

  h2%c%v = 7
  h1 = h2
  print '(I0)', h1%c%v
end program gap_branch_rebuild_oop
