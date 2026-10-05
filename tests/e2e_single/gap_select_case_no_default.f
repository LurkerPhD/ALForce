C gap_select_case_no_default — SELECT CASE with an open-range case and no
C DEFAULT clause, inside a DO loop in a CONTAINS subprogram: the if-else
C lowering (_lower_select_case_as_if_chain) passes `inner_else or None` as
C the first CppIf's else_body (None when the chain is empty), and
C dedup_cpp_var_decls (run on contained-lambda bodies, recursing
C CppFor -> CppIf.else_body) crashes iterating the None body
C ('NoneType' object is not iterable).
C
C Source: NASTRAN-95 mds/nastran.f90 (DO-wrapped open-range SELECT CASE
C chains without DEFAULT in contained subprograms), exposed once the HIR
C gate no longer blocked the file.
C
C Fortran:   PASS (prints PASS)
C alforce:   FAIL (E030: HIR lowering: 'NoneType' object is not iterable)
      PROGRAM GAP_SELECT_CASE_NO_DEFAULT
      CALL SUB1
      END
      SUBROUTINE SUB1
      INTEGER I
      CALL SUB2
      CONTAINS
      SUBROUTINE SUB2
      INTEGER I, Y
      DO I = 1, 1
        Y = 1
        SELECT CASE (Y)
        CASE (:0)
          PRINT *, 'FAIL'
        CASE (1:)
          PRINT *, 'PASS'
        END SELECT
      END DO
      END SUBROUTINE SUB2
      END SUBROUTINE SUB1
