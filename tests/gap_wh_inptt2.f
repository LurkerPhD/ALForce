C gap_wh_inptt2.f — Source: benchmarks/NASTRAN-95/source/mis/inptt2.f
C Siege cycle: inptt2  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL — COMMON array EQUIVALENCE'd variable
C            parsed as scalar, expression cannot be used as function)
C
C The parser does not handle multi-block COMMON (/BLANK/ /SYSTEM/ /PACKX/
C /TYPE/ /ZZZZZZ/).  Later block names like SYSTEM/PACKX/TYPE are consumed
C by inline DATA initializer parsing, and variables (PREC, NWDS, X) are
C dropped or misassociated.  X ends up without dims, so deepf2c emits it
C as a scalar ref, and x((k+base)) in a lambda fails to compile.
      PROGRAM GAP_WH_INPTT2
      IMPLICIT INTEGER (A-Z)
      COMMON /BLANK / P1,P2,P3(2),P4,P5,P6(2)
     1       /SYSTEM/ KSYSTM(65)
     2       /PACKX / TYPIN,TYPOUT,IROW,NROW,INCR
     3       /TYPE  / PREC(2),NWDS(4)
     4       /ZZZZZZ/ X(1)
      INTEGER CORE(1)
      EQUIVALENCE (CORE(1), X(1))
      CORE(1) = 42
      IF (X(1) .EQ. 42) THEN
          PRINT *, 'PASS'
      ELSE
          PRINT *, 'FAIL', X(1)
      END IF
      END
