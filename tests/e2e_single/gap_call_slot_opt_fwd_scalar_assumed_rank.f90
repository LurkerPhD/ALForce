!> Minimal reproduction for _call_slot.py:920:
!> Forwarding an OPTIONAL scalar dummy (BY_REFERENCE) to an OPTIONAL
!> assumed-rank `y(..)` dummy (DESCRIPTOR) emits invalid rank-0
!> `from_strides(elem_ptr_of(x), {}, {}, {})` instead of `from_scalar(&x)`.
module m_gap_opt_fwd_scalar_ar
  implicit none
contains
  subroutine inner(y)
    integer, optional, intent(in) :: y(..)
    if (present(y)) then
      print '(A,1X,I0)', 'PRESENT', rank(y)
    else
      print '(A)', 'ABSENT'
    end if
  end subroutine inner

  subroutine outer(x)
    integer, optional, intent(in) :: x
    call inner(x)
  end subroutine outer
end module m_gap_opt_fwd_scalar_ar

program gap_call_slot_opt_fwd_scalar_assumed_rank
  use m_gap_opt_fwd_scalar_ar
  implicit none
  integer :: v
  v = 77
  call outer()
  call outer(v)
end program gap_call_slot_opt_fwd_scalar_assumed_rank
