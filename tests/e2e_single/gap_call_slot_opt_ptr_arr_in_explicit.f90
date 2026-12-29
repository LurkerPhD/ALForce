!> Minimal reproduction for _call_slot.py:2880-2927:
!> Passing a POINTER array (numeric or CHARACTER) to an OPTIONAL, INTENT(IN)
!> explicit-shape dummy causes _wrap_optional_alloc_ptr_presence to scope
!> `auto _f2c_arg_0_adapt = f2c::arg_section(...)` and
!> `auto _f2c_arg_0_copy = f2c::char_array_pack(...)` inside `if (_pres) { ... }`.
!> - For numeric POINTER arrays, `_adapt` is destroyed at `}` before `sub(_opt_ptr)`,
!>   causing a heap-use-after-free on the packed strided buffer.
!> - For CHARACTER POINTER arrays, `char_array_elem_len(_f2c_arg_0_copy)` outside
!>   the `if` block fails C++ compilation (and the buffer would also dangle).
module m_gap_opt_ptr_arr_in_explicit
  implicit none
contains
  subroutine read_int_expl(x)
    integer, optional, intent(in) :: x(3)
    if (present(x)) then
      print '(A,3(1X,I0))', 'INT_PRESENT', x
    else
      print '(A)', 'INT_ABSENT'
    end if
  end subroutine read_int_expl

  subroutine read_char_expl(x)
    character(len=*), optional, intent(in) :: x(3)
    if (present(x)) then
      print '(A,3(1X,A))', 'CHAR_PRESENT', x(1), x(2), x(3)
    else
      print '(A)', 'CHAR_ABSENT'
    end if
  end subroutine read_char_expl
end module m_gap_opt_ptr_arr_in_explicit

program gap_call_slot_opt_ptr_arr_in_explicit
  use m_gap_opt_ptr_arr_in_explicit
  implicit none
  integer, target :: ibase(6)
  integer, pointer :: ip(:) => null()
  character(len=4), target :: cbase(6)
  character(len=4), pointer :: cp(:) => null()

  ibase = [11, 22, 33, 44, 55, 66]
  cbase = ['aa11', 'bb22', 'cc33', 'dd44', 'ee55', 'ff66']

  call read_int_expl(ip)
  ip => ibase(1:6:2)
  call read_int_expl(ip)

  call read_char_expl(cp)
  cp => cbase(1:6:2)
  call read_char_expl(cp)
end program gap_call_slot_opt_ptr_arr_in_explicit
