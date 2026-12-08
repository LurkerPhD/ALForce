! ------------------------------------------------------------------------
! Discriminating variant for gap_branch_rebuild_oop:
! Verifies that passing a finite polymorphic entity (class(base_t))
! allocated as an extension (mid_t) to a class(*) dummy forwards the
! descriptor by identity (mutating via intent(inout) reaches the caller),
! preserves dynamic-type dispatch / poly_assoc / allocate(..., source=),
! and that class(*) handles CHARACTER length, INTEGER move_alloc, and
! array MOLD= on both gfortran and ifort ABIs.
! ------------------------------------------------------------------------

module branch_oop_var_mod
  implicit none

  type :: base_t
    integer :: x = 10
  contains
    procedure, pass(self) :: score => base_score
  end type base_t

  type, extends(base_t) :: mid_t
    integer :: y = 20
  contains
    procedure, pass(self) :: score => mid_score
  end type mid_t

contains

  integer function base_score(self)
    class(base_t), intent(in) :: self
    base_score = self%x
  end function base_score

  integer function mid_score(self)
    class(mid_t), intent(in) :: self
    mid_score = self%x + self%y
  end function mid_score

  subroutine mutate_poly(obj)
    class(*), intent(inout) :: obj
    select type (obj)
    type is (mid_t)
      obj%x = obj%x + 5
      obj%y = obj%y + 7
    class default
      stop 1
    end select
  end subroutine mutate_poly

  subroutine inspect_poly(obj, sc, def_val, src_sc)
    class(*), intent(in) :: obj
    integer, intent(out) :: sc, def_val, src_sc
    class(*), allocatable :: u

    select type (obj)
    class is (base_t)
      sc = obj%score()
    class default
      sc = -1
    end select

    select type (obj)
    type is (integer)
      def_val = obj
    class default
      def_val = 99
    end select

    allocate(u, source=obj)
    select type (u)
    class is (base_t)
      src_sc = u%score()
    class default
      src_sc = -1
    end select
  end subroutine inspect_poly

end module branch_oop_var_mod

program gap_branch_rebuild_oop_variant
  use branch_oop_var_mod
  implicit none

  class(base_t), allocatable :: p
  class(*), allocatable :: u, u2
  class(*), allocatable :: arr_u(:)
  type(mid_t) :: m
  integer :: sc, def_val, src_sc, n_arr, iv

  allocate(mid_t :: p)
  p%x = 11
  select type (p)
  type is (mid_t)
    p%y = 22
  end select

  call mutate_poly(p)
  select type (p)
  type is (mid_t)
    print '(I0,1X,I0)', p%x, p%y
  class default
    stop 2
  end select

  call inspect_poly(p, sc, def_val, src_sc)
  print '(I0,1X,I0,1X,I0)', sc, def_val, src_sc

  allocate(u, source='hello')
  select type (u)
  type is (character(*))
    print '(I0,1X,A)', len(u), u
  class default
    stop 3
  end select
  deallocate(u)

  iv = 42
  allocate(u, source=iv)
  call move_alloc(u, u2)
  if (allocated(u)) stop 4
  select type (u2)
  type is (integer)
    print '(I0)', u2
  class default
    stop 5
  end select

  m%x = 3
  m%y = 4
  deallocate(u2)
  allocate(u2, source=m)
  allocate(arr_u(2), mold=u2)
  n_arr = size(arr_u)
  select type (arr_u)
  type is (mid_t)
    print '(I0,1X,I0)', n_arr, arr_u(1)%x
  class default
    stop 6
  end select
end program gap_branch_rebuild_oop_variant
