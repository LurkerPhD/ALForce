! gap_block_construct_in_select_type — a Fortran BLOCK ... END BLOCK construct
! nested inside a SELECT TYPE / TYPE IS branch fails collection-validation with
! E_UNBOUND ([source_invalid] unbound reference '<local>': guard not covered
! by visible declaration) for variables declared inside the BLOCK.
!
! Reproduces tblite src/tblite/post_processing/list.f90 (add_post_processing_param):
! each TYPE IS branch inside SELECT TYPE wraps its local declarations (`tmp`,
! `proc`, `method_id`) and statements in a `block ... end block` construct; the
! whole-project transpile run aborts with E_UNBOUND on those block locals.
!
! Fortran:   PASS (prints RESULT= 42)
! alforce:   FAIL (error[E_UNBOUND]: [source_invalid] unbound reference 'tmp':
!                  guard not covered by visible declaration)
module gap_block_in_st_mod
  implicit none
  type :: base_t
    integer :: x = 0
  end type base_t
  type, extends(base_t) :: child_t
    integer :: y = 0
  end type child_t
contains
  subroutine compute(p, res)
    class(base_t), intent(in) :: p
    integer, intent(out) :: res
    select type (p)
    type is (child_t)
      block
        integer :: tmp
        tmp = p%y + 1
        res = tmp
      end block
    class default
      res = -1
    end select
  end subroutine compute
end module gap_block_in_st_mod

program gap_block_construct_in_select_type
  use gap_block_in_st_mod
  implicit none
  type(child_t) :: c
  integer :: res
  c%y = 41
  call compute(c, res)
  if (res /= 42) stop 1
  write(*,*) 'RESULT=', res
end program gap_block_construct_in_select_type
