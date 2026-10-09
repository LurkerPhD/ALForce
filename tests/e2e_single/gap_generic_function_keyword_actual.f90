! gap_generic_function_keyword_actual.f90 — a FUNCTION reference (an
! expression-level call) through a NAMED generic interface is left
! unresolved when its actuals are written BY KEYWORD, so the H008 gate
! rejects the unit and no .cpp is produced.
!
! Source pattern: benchmark/016-json-fortran/json-fortran/test/jf_test_34.F90
!   json = json_core( escape_solidus = .true.,&
!                     stop_on_error = .true.)
! where `json_core` is BOTH a derived type (json_value_module.F90:158) and a
! generic interface of the same name (json_value_module.F90:965)
!   interface json_core
!      module procedure initialize_json_core
!   end interface
! and the specific is declared (json_value_module.F90:1047)
!   function initialize_json_core(spaces_per_tab, compact_real, &
!                                 real_fmt, is_verbose, stop_on_error, ...)
!
! Prod cycle: 016-json-fortran, stem test/jf_test_34.F90
!        Failure: HIR gate: unit 'TEST_34' contains an untyped expression
!        (HirFunctionCall): ExprTypeResolutionPass left cpp_type=None
! Fortran: PASS (compiles & runs; prints the self-check line)
! alforce: FAIL (H008 — generator error, no .cpp produced)
!
! Root cause (measured on a 7-file reduction of the corpus, then on this
! single file):
!   The PARSER recovers the keyword association for a CALL statement
!   (src/parser/parser.py parse_call → Call.keyword_args, and
!   tests/e2e_single/call_keyword_arguments.f90 guards it), but NOT for a
!   function reference in an expression: `_parse_paren_call_or_ref`
!   (src/parser/_expr_mixin.py) builds FunctionCall(name, args) with no
!   keyword channel at all, and the AST node has no field for one
!   (src/ast_nodes.py:809 FunctionCall has name/args/is_intrinsic only).
!
!   At the call site the keyword NAME is therefore parsed as part of a
!   BinaryOp("="): `kv(r = 2.0, i = 7)` yields ONE HirCallArg whose expr is
!   HirBinaryOp(op="=", left=HirVariable('r'), right=HirLiteral(2.0)) — the
!   second actual and the association are gone.  Measured on the real corpus
!   call site, `json = json_core(escape_solidus=.true., stop_on_error=.true.)`
!   lowers to a HirFunctionCall with exactly ONE argument.
!
!   GenericInterfaceResolvePass._get_arg_types cannot type a HirBinaryOp
!   (its `else: return None` branch — "Complex expression — can't resolve"),
!   so _resolve_call returns without rewriting the name, the call stays
!   untyped, and the H008 gate reports it.
!
!   The positional form is the control and resolves fine: `kv(7, 2.0)`
!   converts and selects kv_int_real.  That is why the corpus mixes
!   `json = json_core()` / `json%initialize(...)` call sites that work with
!   the one at jf_test_34.F90:48 that does not.
!
! Second, measured consequence: with a single specific the keyword name is
! not lost but the ORDER is.  `r = add(b = 2, a = 1)` against a plain module
! function `add(a, b)` emitted `add(2, 1)` — a silent wrong answer, not a
! gate failure.  The corpus sibling is exactly this shape (the json_core
! generic names ONE specific, initialize_json_core), so after the H008 gate
! is satisfied a fix must still associate each actual with the dummy it
! NAMES (F2018 15.5.2.4), not merely accept the expression.
!
! The two specifics below are what makes this case decisive rather than
! lucky: their dummies are named identically (i, r) and differ only in TYPE,
! so a rule that compares the actuals POSITIONALLY picks the wrong specific
! (or none) instead of merely reordering values, and a rule that reverses or
! sorts the actuals on seeing a keyword is equally wrong — the call site
! writes the keywords in the reverse of the dummy order.

module gap_gfk_mod
  implicit none
  private
  public :: kv

  interface kv
     module procedure kv_int_real, kv_real_int
  end interface

contains

  ! Dummy names (i, r) are the SAME in both specifics; only the types differ.
  integer function kv_int_real(i, r)
    integer, intent(in) :: i
    real, intent(in) :: r
    kv_int_real = i*10 + int(r)
  end function kv_int_real

  integer function kv_real_int(i, r)
    real, intent(in) :: i
    integer, intent(in) :: r
    kv_real_int = int(i) + r*10
  end function kv_real_int

end module gap_gfk_mod

program gap_generic_function_keyword_actual
  use gap_gfk_mod
  implicit none
  integer :: n

  ! Keyword association: i is the INTEGER dummy (7), r the REAL one (2.0) —
  ! so the specific is kv_int_real and the value is 7*10 + int(2.0) = 72.
  ! Written in the reverse of the dummy order (r first), which is what kills
  ! an order-agnostic positional match.
  n = kv(r = 2.0, i = 7)

  print '(A,I0)', 'kv = ', n
  if (n /= 72) then
    print '(A)', 'FAIL: keyword actuals were not associated by dummy name'
    stop 1
  end if
  print '(A)', 'GAP_GENERIC_FUNCTION_KEYWORD_ACTUAL OK'
end program gap_generic_function_keyword_actual
