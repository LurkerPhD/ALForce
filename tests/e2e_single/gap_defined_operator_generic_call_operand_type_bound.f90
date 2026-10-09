! gap_defined_operator_generic_call_operand_type_bound — the CORPUS's own
! spelling of the same defect: the defined operator is a DERIVED TYPE's binding,
! and its operand is a call to a GENERIC module-level interface.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   line 252:  generic,public :: operator(.in.) => MAYBEWRAP(json_file_valid_path_op)
!   line 1305: found = to_unicode(path) .in. me
! The operand `to_unicode(path)` is a CHARACTER-returning GENERIC interface
! (json_string_utilities.F90 line 33), and `me` is the `json_file` object whose
! type binds `.in.` — so this exercises the TYPE-BOUND branch of
! `OperatorOverloadResolvePass._resolve_binary_op`, where the module-level case
! exercises the other branch.
!
! EDD cycle: 016-json-fortran, stem src/json_file_module.F90
!   build_jsonfortran/pipeline.log line 21:
!   error[H008]: unit 'wrap_json_file_valid_path_op' contains an untyped
!                expression (HirBinaryOp): ExprTypeResolutionPass left cpp_type=None
!
! Root cause: identical to gap_defined_operator_generic_call_operand — the
!   operand is still the unresolved GENERIC name when
!   `OperatorOverloadResolvePass` (pass 24) asks the typer for its type, and the
!   typer answers None for a named generic (its reference is rewritten by
!   `GenericInterfaceResolvePass`, pass 26, which runs later).  An untyped
!   operand selects no specific, the operator stays a HirBinaryOp, and pass 28
!   cannot type a defined operator itself (no intrinsic meaning) → H008.
!
! The left operand is a CALL, which is both the corpus's spelling and the only
! one gfortran's `-fdec` accepts for a dotted operator with a CHARACTER operand.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (H008 — untyped HirBinaryOp, no .cpp produced)

module gap_dop_generic_tb_mod
  implicit none

  type, public :: jf
    private
    integer :: core = 7
  contains
    procedure, pass(me) :: has_tag
    generic, public :: operator(.hastag.) => has_tag
  end type jf

  ! A module-level GENERIC interface, exactly like the corpus's `to_unicode`.
  interface to_uni
    module procedure to_uni_s
    module procedure to_uni_v
  end interface

contains

  function to_uni_s(s) result(r)
    character(len=*), intent(in) :: s
    character(len=len(s)) :: r
    r = s
  end function to_uni_s

  function to_uni_v(s) result(r)
    character(len=*), intent(in) :: s(:)
    character(len=len(s)) :: r(size(s))
    r = s
  end function to_uni_v

  function has_tag(tag, me) result(found)
    character(len=*), intent(in) :: tag
    class(jf), intent(in) :: me
    logical :: found
    found = (me%core > 0) .and. (len(tag) > 0)
  end function has_tag

end module gap_dop_generic_tb_mod

program gap_defined_operator_generic_call_operand_type_bound
  use gap_dop_generic_tb_mod
  implicit none
  type(jf) :: x
  logical  :: b
  b = to_uni('abc') .hastag. x   ! left operand is an unresolved generic call
  print '(A,L1)', 'to_uni(''abc'') .hastag. x = ', b
  if (b) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_defined_operator_generic_call_operand_type_bound
