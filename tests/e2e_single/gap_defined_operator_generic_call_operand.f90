! gap_defined_operator_generic_call_operand — a DEFINED operator whose operand is
! a call to a GENERIC module-level interface is never resolved, so the whole
! expression stays untyped and the unit is rejected before lowering.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   line 1305:  found = to_unicode(path) .in. me
!   line 252:   generic,public :: operator(.in.) => MAYBEWRAP(json_file_valid_path_op)
! `to_unicode` is a GENERIC module-level interface (json_string_utilities.F90
! line 33: `interface to_unicode / module procedure to_uni, to_uni_vec`), i.e. it
! has no callee signature of its own — its result type comes from the specific
! `GenericInterfaceResolvePass` (pipeline pass 26) picks.
!
! EDD cycle: 016-json-fortran, stem src/json_file_module.F90
!   build_jsonfortran/pipeline.log line 21:
!   error[H008]: unit 'wrap_json_file_valid_path_op' contains an untyped
!                expression (HirBinaryOp): ExprTypeResolutionPass left cpp_type=None
!
! Root cause (pass ORDERING, not the operator machinery):
!   `OperatorOverloadResolvePass` (pass 24) resolves a defined operator by asking
!   its operands' types of `ExprTypeResolutionPass`.  But at that point the
!   operand `conv(3)` is still spelled as the GENERIC name, which no signature
!   describes and which pass 28 deliberately refuses to invent a type for
!   (``_call_type``: a NAMED generic interface is not answerable here — its
!   reference is rewritten to a specific by pass 26) → the operand's type is
!   None.  With one operand untyped the operator cannot pick a specific from
!   its operands (F2018 15.5.2.4), so it is left a HirBinaryOp, and pass 28 —
!   which runs AFTER pass 26 and therefore CAN see the operand's type — still
!   cannot type the operator node itself: a defined operator has no intrinsic
!   meaning, so `_binary_type` answers None (the H008 gate).
!
!   Discriminating controls (all PASS): the operand written as the DIRECT
!   specific (`conv_i(3) .myop. 4`), the generic call on a plain right-hand
!   side (`r = conv(3)`), the generic call under an INTRINSIC operator
!   (`conv(3) + 4`).  Only a DEFINED operator with a generic-call operand fails
!   — the intrinsic operator is typed by pass 28, by which time the operand has
!   been resolved.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (H008 — untyped HirBinaryOp, no .cpp produced)

module gap_dop_generic_mod
  implicit none

  ! A module-level GENERIC interface: `conv(x)` names conv_i or conv_r by the
  ! actual's type, so the reference is only typed once it is rewritten.
  interface conv
    module procedure conv_i
    module procedure conv_r
  end interface

  interface operator(.myop.)
    module procedure myop_i
    module procedure myop_r
  end interface

contains

  integer function conv_i(x) result(r)
    integer, intent(in) :: x
    r = x
  end function conv_i

  real function conv_r(x) result(r)
    real, intent(in) :: x
    r = x
  end function conv_r

  integer function myop_i(a, b) result(r)
    integer, intent(in) :: a, b
    r = a * 10 + b
  end function myop_i

  real function myop_r(a, b) result(r)
    real, intent(in) :: a, b
    r = a + b
  end function myop_r

end module gap_dop_generic_mod

program gap_defined_operator_generic_call_operand
  use gap_dop_generic_mod
  implicit none
  integer :: r
  real    :: s
  r = conv(3) .myop. 4          ! left operand is an unresolved generic call
  s = conv(1.5) .myop. 2.25
  print '(A,I0)',   'int  conv(3) .myop. 4         = ', r
  print '(A,F5.2)', 'real conv(1.5) .myop. 2.25   = ', s
  if (r == 34 .and. abs(s - 3.75) < 1.0e-6) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_defined_operator_generic_call_operand
