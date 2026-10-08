! gap_defined_operator_dotted_type_bound — the corpus's own spelling of the
! dotted-operator defect: a TYPE-BOUND generic operator whose name is dotted.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   line 252:  generic,public :: operator(.in.) => MAYBEWRAP(json_file_valid_path_op)
!   line 253:  procedure,pass(me) :: MAYBEWRAP(json_file_valid_path_op)
!   line 1305: found = to_unicode(path) .in. me
! The operand shape is kept identical to the corpus — a CHARACTER on the left,
! the object on the right, LOGICAL result, the object dummy SECOND with
! `pass(me)`.  The left operand is a CALL, which is how the corpus writes it
! (and the only spelling `-fdec` accepts for a dotted operator; a bare
! variable on the left makes `-fdec` read it as a DEC structure component).
!
! Measured: alforce's parser turns the dotted name into a structure-component
! selector, so the reference becomes the member chain `x%(call()%hastag)` and
! the unit is rejected at the H008 gate with
!   "unit '...' contains an untyped expression (HirMemberAccess)"
! before the type's binding table is ever consulted.
!
! Kept alongside gap_defined_operator_dotted_name (module-level, no derived
! type) because this is the shape the stem actually uses: the operator is a
! binding OF THE TYPE, so the fix must reach the type's binding table.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (H008 — untyped HirMemberAccess, no .cpp produced)

module gap_dotted_tb_mod
  implicit none

  type, public :: jf
    private
    integer :: core = 7
  contains
    procedure, pass(me) :: has_tag
    generic, public :: operator(.hastag.) => has_tag
  end type jf

contains

  function to_u(s) result(r)
    character(len=*), intent(in) :: s
    character(len=len(s)) :: r
    r = s
  end function to_u

  function has_tag(tag, me) result(found)
    character(len=*), intent(in) :: tag
    class(jf), intent(in) :: me
    logical :: found
    found = (me%core > 0) .and. (len(tag) > 0)
  end function has_tag

end module gap_dotted_tb_mod

program gap_defined_operator_dotted_type_bound
  use gap_dotted_tb_mod
  implicit none
  type(jf) :: x
  logical :: b
  b = to_u('abc') .hastag. x
  print '(A,L1)', 'to_u(''abc'') .hastag. x = ', b
  if (b) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_defined_operator_dotted_type_bound
