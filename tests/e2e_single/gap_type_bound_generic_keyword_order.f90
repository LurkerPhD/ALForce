! gap_type_bound_generic_keyword_order.f90 — a TYPE-BOUND GENERIC reference is
! left unresolved when the call site writes its actuals BY KEYWORD in an order
! that differs from the specific's dummy order.
!
! Source pattern: benchmark/016-json-fortran/json-fortran/test/jf_test_08.F90
!   call json%deserialize(str=str, p=p)
! where `deserialize` is the generic binding of type json_core
!   generic,public :: deserialize => json_parse_string
!   procedure :: MAYBEWRAP(json_parse_string)
! and the specific is declared (json_value_module.F90:10107)
!   subroutine json_parse_string(json, p, str)
! i.e. the dummy order (p, str) is the REVERSE of the keyword order (str, p).
!
! Root cause:
!   Generic dispatch (src/hir/bindings.py select_generic_target) compares the
!   call's actuals POSITIONALLY against the specific's dummy list and ignores
!   HirCall.keyword_args.  F2018 15.5.2.4 associates each actual with the dummy
!   it NAMES, so the comparison belongs in dummy order, not source order.
!   Here the two actuals are a CHARACTER and a derived-type value; written in
!   source order they match neither remaining dummy, no specific is selected,
!   the member access `j%deserialize` stays cpp_type=None, the H008 gate
!   rejects the unit and NO .cpp is produced.
!
!   Measured on the real call site: select_generic_target(binding, table,
!   actuals_in_source_order, sigs) -> None, while the same call with the
!   actuals in dummy order -> 'json_parse_string'.
!
!   The keyword association must not be dropped: the SAME specific resolves
!   fine from a positional call site, which is why the corpus mixes
!   `call json%deserialize(p, str)` (resolves) and
!   `call json%deserialize(str=str, p=p)` (does not).
!
! Prod cycle: 016-json-fortran, stem test/jf_test_08.F90
!        Failure: HIR gate: unit 'TEST_8' contains an untyped expression
!        (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None
! Fortran: PASS (compiles & runs; prints the self-check line)
! alforce: FAIL (H008 — generator error, no .cpp produced)

module gap_tbp_kw_mod
  implicit none
  private
  public :: parser_t

  type :: parser_t
    integer :: n = 0
  contains
    procedure :: parse_string
    generic, public :: deserialize => parse_string
  end type parser_t

contains

  ! Dummy order (p, str) is the reverse of the keyword order written at the
  ! call site below.
  subroutine parse_string(self, p, str)
    class(parser_t), intent(inout) :: self
    integer, intent(out) :: p
    character(len=*), intent(in) :: str

    p = len_trim(str)
    self%n = self%n + 1
  end subroutine parse_string

end module gap_tbp_kw_mod

program gap_type_bound_generic_keyword_order
  use gap_tbp_kw_mod
  implicit none
  type(parser_t) :: j
  integer :: p
  character(len=*), parameter :: s = 'hello'

  call j%deserialize(str=s, p=p)   ! keyword actuals out of dummy order
  if (p /= 5) stop 1
  print '(A,I0)', 'parsed len = ', p
  print '(A)', 'GAP_TBP_GENERIC_KEYWORD_ORDER OK'
end program gap_type_bound_generic_keyword_order
