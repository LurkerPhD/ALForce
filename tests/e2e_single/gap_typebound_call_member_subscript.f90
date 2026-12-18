! gap_typebound_call_member_subscript — type-bound call on an array element whose
! subscript is itself a component reference (`self%list(self%nc)%show()`).
!
! Provenance:
!   - benchmark/028-tblite/tblite/src/tblite/container/list.f90:339, 365
!     `call self%list(self%nc)%raw%set_partition(self%partition)`
!   - build_tblite/pipeline.log (transpile of the tblite batch):
!     ValueError: unknown component 'nc' on type TypeID(... container_node ...)
!     raised from src/alforce/lowering/_expr_member.py:320 via
!     bound_stmt.py:660 (Call called_via receiver lowering).
!
! Root cause (parser): ``_step_call_stmt`` (statement_kernel.py) handles the
! `SUBSCRIPT` path for `call arr(i)%proc(...)` by skipping the parenthesized
! subscript tokens (ReadTokenEffect consume) and resetting pending_kw.  When the
! subscript itself contains a `%` (`self%nc`), that inner `%` is treated as the
! outer chain separator: the parser builds
! `MemberAccess(target=MemberAccess(self, list), member='nc')` and drops the
! subscript entirely.  Lowering then asks type `inner` (the element type of
! `list`) for a component named `nc` and crashes.
!
! Fortran:   PASS (gfortran/ifort i4/i8)
! alforce:   FAIL (transpile crash: unknown component 'nc')

module gap_tbc_sub_mod
  implicit none

  integer :: gap_last_x = -1

  type :: inner
    integer :: x = 0
  contains
    procedure :: show
  end type inner

  type :: outer
    integer :: nc = 0
    type(inner) :: list(2)
  end type outer

contains

  subroutine show(self)
    class(inner), intent(in) :: self
    gap_last_x = self%x
  end subroutine show

  subroutine run(self)
    class(outer), intent(in) :: self
    call self%list(self%nc)%show()
  end subroutine run

end module gap_tbc_sub_mod

program gap_tbc_sub
  use gap_tbc_sub_mod
  implicit none

  type(outer) :: o

  o%nc = 1
  o%list(1)%x = 42
  o%list(2)%x = 7

  call run(o)

  if (gap_last_x == 42) then
    write(*, '(a)') 'PASS'
  else
    write(*, '(a)') 'FAIL'
  end if
end program gap_tbc_sub
