!> Minimal reproduction for _call_slot.py:2824:
!> _wrap_optional_alloc_ptr_presence skipped polymorphic dummies (`not ctx.is_poly_dummy`).
!> Passing an unallocated ALLOCATABLE array to an OPTIONAL CLASS(*) or CLASS(T)
!> dummy bypassed the presence guard, causing PRESENT=.TRUE. with size 0.
!> (Note: scalar unallocated allocatable -> OPTIONAL CLASS(*)/CLASS(T) is tested
!> in tests/unit/test_gap_call_slot_opt_alloc_scalar_to_poly.py against gfortran
!> + ASan because classic ifort itself SIGSEGVs on that F2018 15.5.2.12 case.)
module m_gap_opt_alloc_to_poly
  implicit none
  type :: box_t
    integer :: val = 0
  end type box_t
contains
  subroutine check_poly_star_array(x)
    class(*), optional, intent(in) :: x(:)
    if (present(x)) then
      print '(A,1X,I0)', 'STAR_ARR_PRESENT', size(x)
    else
      print '(A)', 'STAR_ARR_ABSENT'
    end if
  end subroutine check_poly_star_array

  subroutine check_poly_dt_array(x)
    class(box_t), optional, intent(in) :: x(:)
    if (present(x)) then
      print '(A,2(1X,I0))', 'DT_ARR_PRESENT', size(x), x(1)%val
    else
      print '(A)', 'DT_ARR_ABSENT'
    end if
  end subroutine check_poly_dt_array
end module m_gap_opt_alloc_to_poly

program gap_call_slot_opt_alloc_to_poly
  use m_gap_opt_alloc_to_poly
  implicit none
  integer, allocatable :: a(:)
  type(box_t), allocatable :: b(:)

  call check_poly_star_array(a)
  allocate(a(3))
  a = [10, 20, 30]
  call check_poly_star_array(a)

  call check_poly_dt_array(b)
  allocate(b(2))
  b(1)%val = 42
  b(2)%val = 84
  call check_poly_dt_array(b)
end program gap_call_slot_opt_alloc_to_poly
