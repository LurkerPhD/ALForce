! gap_defined_operator_dotted_name — a DEFINED operator whose name is dotted
! (here `.myop.`) is never seen as an operator: the parser turns `.myop.` into
! a STRUCTURE-COMPONENT selector, so `x .myop. y` becomes the member chain
! `x%myop%y`.  Neither member belongs to the (here nonexistent) type, so both
! nodes stay untyped and the H008 gate rejects the whole unit with
!   "unit '...' contains an untyped expression (HirMemberAccess)"
! and no .cpp is produced.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   line 252:  generic,public :: operator(.in.) => MAYBEWRAP(json_file_valid_path_op)
!   line 1305: found = to_unicode(path) .in. me
! The corpus spelling is TYPE-BOUND; this case keeps the operator MODULE-LEVEL
! and the operands plain integers on purpose, so the defect is shown to be in
! the treatment of the DOTTED OPERATOR NAME itself and not in type-bound
! resolution.  A derived type is not needed to reproduce it.
! EDD cycle: 016-json-fortran, stem src/json_file_module.F90
!   build_jsonfortran/pipeline.log line 21:
!   error[H008]: unit 'wrap_json_file_valid_path_op' contains an untyped
!                expression (HirMemberAccess)
!
! Root cause (parser, not type resolution):
!   a defined operator name is a dotted token (`.myop.`), the same lexical
!   shape as a structure component, and the expression parser takes the
!   member-access branch for it.  The unit is rejected before lowering, so no
!   `interface operator(.myop.)` binding is ever consulted.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (H008 — untyped HirMemberAccess, no .cpp produced)

module gap_dotted_op_mod
  implicit none

  interface operator(.myop.)
    module procedure myop_ii
    module procedure myop_ri
  end interface operator(.myop.)

contains

  integer function myop_ii(a, b) result(r)
    integer, intent(in) :: a, b
    r = a * 10 + b
  end function myop_ii

  real function myop_ri(a, b) result(r)
    real, intent(in) :: a, b
    r = a + b
  end function myop_ri

end module gap_dotted_op_mod

program gap_defined_operator_dotted_name
  use gap_dotted_op_mod
  implicit none
  integer :: x, y, r
  real    :: p, q, s
  x = 3
  y = 4
  r = x .myop. y
  p = 1.5
  q = 2.25
  s = p .myop. q
  print '(A,I0)', 'int  x .myop. y = ', r
  print '(A,F5.2)', 'real p .myop. q = ', s
  if (r == 34 .and. abs(s - 3.75) < 1.0e-6) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_defined_operator_dotted_name
