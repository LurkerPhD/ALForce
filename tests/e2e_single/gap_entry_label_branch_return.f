C gap_entry_label_branch_return.f — Source: benchmarks/NASTRAN-95/source/mis/krshft.f
C EDD cycle: baseline  Failure: BUILD_FAIL
C
C FUNCTION KRSHFT contains ENTRY KLSHFT; both have an IF/GO TO label
C branch (10 / 20) that sits AFTER the ENTRY statement.  In the
C generated C++ the ENTRY function's label-20 branch emits
C     return _ret_krshft_;        (main function's return variable)
C instead of return _ret_klshft_; → 'was not declared in this scope'.
C
C krshft.cpp:61:12: error: '_ret_krshft_' was not declared in this
C scope; did you mean '_ret_klshft_'?
C
C Root cause: RETURN-statement lowering picks the return-variable name
C from the main FUNCTION instead of the current ENTRY when the RETURN
C sits inside a GO TO label branch that follows the ENTRY statement.
C
C Fortran:   OK (compile & run exit 0, stdout self-check)
C alforce:   FAIL (BUILD_FAIL)
      FUNCTION F1(N)
      INTEGER N, F1, F2
      IF (N .EQ. 1) GO TO 10
      F1 = 2
      RETURN
   10 F1 = 3
      RETURN
      ENTRY F2(N)
      IF (N .EQ. 1) GO TO 20
      F2 = 4
      RETURN
   20 F2 = 5
      RETURN
      END

      PROGRAM GAP_ENTRY_LABEL_BRANCH_RETURN
      INTEGER F1, F2
      PRINT *, F1(0), F1(1), F2(0), F2(1)
      END
