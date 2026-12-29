!> Minimal reproduction for _call_slot.py:2824:
!> _wrap_optional_alloc_ptr_presence skips polymorphic dummies (`not ctx.is_poly_dummy`)
!> and scalars (`arg.actual_rank > 0`). Passing an unallocated ALLOCATABLE scalar or
!> array to an OPTIONAL CLASS(*) dummy bypasses the presence guard, causing a null
!> pointer dereference for scalars and PRESENT=.TRUE. with size 0 for arrays.
module m_gap_opt_alloc_to_poly
  implicit none
contains
  subroutine check_poly_scalar(x)
    class(*), optional, intent(in) :: x
    if (present(x)) then
      select type (x)
      type is (integer)
        print '(A,1X,I0)', 'SCALAR_PRESENT', x
      end select
    else
      print '(A)', 'SCALAR_ABSENT'
    end if
  end subroutine check_poly_scalar

  subroutine check_poly_array(x)
    class(*), optional, intent(in) :: x(:)
    if (present(x)) then
      print '(A,1X,I0)', 'ARR_PRESENT', size(x)
    else
      print '(A)', 'ARR_ABSENT'
    end if
  end subroutine check_poly_array
end module m_gap_opt_alloc_to_poly

program gap_call_slot_opt_alloc_to_poly
  use m_gap_opt_alloc_to_poly
  implicit none
  integer, allocatable :: s
  integer, allocatable :: a(:)

  call check_poly_scalar(s)
  allocate(s)
  s = 99
  call check_poly_scalar(s)

  call check_poly_array(a)
  allocate(a(3))
  a = [10, 20, 30]
  call check_poly_array(a)
end program gap_call_slot_opt_alloc_to_poly
