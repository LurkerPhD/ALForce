!> Minimal reproduction for _call_slot.py:809-838:
!> Forwarding an OPTIONAL, ALLOCATABLE scalar dummy to an OPTIONAL, VALUE
!> scalar dummy emits `(*static_cast<f2c_i4*>(_p_x))`, dereferencing the
!> `f2c::scalar_ptr<f2c_i4>` descriptor address as an integer value instead
!> of reading the allocated scalar target.
module m_gap_opt_fwd_alloc_to_value
  implicit none
contains
  subroutine inner(y)
    integer, optional, value :: y
    if (present(y)) then
      print '(A,1X,I0)', 'PRESENT', y
    else
      print '(A)', 'ABSENT'
    end if
  end subroutine inner

  subroutine outer(x)
    integer, optional, allocatable, intent(in) :: x
    if (present(x)) then
      if (allocated(x)) then
        call inner(x)
      else
        call inner()
      end if
    else
      call inner()
    end if
  end subroutine outer
end module m_gap_opt_fwd_alloc_to_value

program gap_call_slot_opt_fwd_alloc_to_value
  use m_gap_opt_fwd_alloc_to_value
  implicit none
  integer, allocatable :: a

  call outer()
  call outer(a)
  allocate(a)
  a = 42
  call outer(a)
end program gap_call_slot_opt_fwd_alloc_to_value
