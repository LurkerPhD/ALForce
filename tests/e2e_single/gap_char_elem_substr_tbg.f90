! Originating production failure:
!   corpus 016-json-fortran, stem src/json_value_module.F90, state F2C_FAIL
!   error[E030]: HIR lowering: cannot pass a CHARACTER section / element to
!               the assumed-shape dummy 'VAL' -- this lowering builds that
!               descriptor only from a whole array
!   -> generator error, no .cpp produced
!
! Source shape (json-fortran, src/json_value_module.F90, :4742):
!     call json%add(var, CK_'', value(i)(1:ilen(i)), &
!                   trim_str=trim_str, adjustl_str=adjustl_str)
! `json%add` is a TYPE-BOUND GENERIC whose specifics include
!     json_value_add_string     (json, p, name, val)          <- val SCALAR
!     json_value_add_string_vec (json, p, name, val)          <- val assumed-shape
! gfortran associates the actual with the SCALAR specific (a substring is a
! scalar), but this lowering types the actual `value(i)(1:ilen(i))` as the
! WHOLE assumed-shape CHARACTER array `value`, so the generic selector matches
! the VECTOR specific and the call is then refused.
!
! Minimal core: a CHARACTER substring of an ARRAY ELEMENT (`v(i)(1:n)`, HIR
! HirSubstringRef on an array name) passed as an actual to a TYPE-BOUND
! GENERIC.  The mis-typed actual is what makes the selector pick the array
! specific; the refusal is only its symptom.
!
! Discriminating axes (measured, each of these makes the case PASS):
!   * same substring actual to a DIRECT call of the scalar specific  -> PASS
!   * same substring actual through a plain `interface` generic      -> PASS
!   * a plain array ELEMENT actual (no substring) through the same
!     type-bound generic                                             -> PASS
! So the failure needs BOTH a substring-of-element actual AND type-bound
! generic dispatch.
!
! gfortran: PASS (prints the truncated elements + self-check line, exit 0)
! alforce:  FAIL (E030, no .cpp produced)
module gap_char_elem_substr_tbg

  implicit none

  type, public :: core_t
   contains
     procedure :: add_one
     procedure :: add_many
     generic, public :: add => add_one, add_many
  end type core_t

contains

  ! The SCALAR specific -- gfortran's choice for a substring actual.
  subroutine add_one(json, name, val)
    class(core_t), intent(inout) :: json
    character(len=*), intent(in) :: name
    character(len=*), intent(in) :: val
    write (*, '(a,a,a)') name//'=', val, ' [scalar]'
  end subroutine add_one

  ! The ARRAY specific -- what this lowering wrongly dispatches to.
  subroutine add_many(json, name, val)
    class(core_t), intent(inout) :: json
    character(len=*), intent(in) :: name
    character(len=*), dimension(:), intent(in) :: val
    write (*, '(a,a,i0,a)') name//' n=', size(val), ' [vector]'
  end subroutine add_many

  subroutine populate(json, value, ilen)
    class(core_t), intent(inout) :: json
    character(len=*), dimension(:), intent(in) :: value
    integer, dimension(:), intent(in) :: ilen
    integer :: i
    do i = 1, size(value)
      call json%add('x', value(i)(1:ilen(i)))
    end do
  end subroutine populate

end module gap_char_elem_substr_tbg

program gap_char_elem_substr_tbg_main

  use gap_char_elem_substr_tbg

  implicit none

  type(core_t) :: json
  character(len=8) :: value(3)
  character(len=8) :: want(3)
  integer :: ilen(3)
  logical :: ok
  integer :: i

  value(1) = 'abcdefgh'
  value(2) = 'IJKLMNOP'
  value(3) = 'qrstuvwx'
  ilen = [3, 5, 2]
  want = ['abc     ', 'IJKLM   ', 'qr      ']

  call populate(json, value, ilen)

  ! Self-check: the elements the scalar specific was handed are exactly the
  ! requested substrings.
  ok = .true.
  do i = 1, size(value)
    if (value(i)(1:ilen(i)) /= want(i)(1:ilen(i))) ok = .false.
  end do

  if (ok) then
    write (*, '(a)') 'PASS: gap_char_elem_substr_tbg'
  else
    write (*, '(a)') 'FAIL: gap_char_elem_substr_tbg'
    stop 1
  end if

end program gap_char_elem_substr_tbg_main
