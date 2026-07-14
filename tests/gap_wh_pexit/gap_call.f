C gap_wh_pexit/gap_call.f — calls LINK as subroutine inside IF
C Source: benchmarks/NASTRAN-95/source/mis/pexit.f
C
C EXTERNAL LINK is declared, and CALL LINK is inside an IF block.
C deepf2c's _count_call_args doesn't recurse into IF body lists,
C so "link" is missing from call_arg_counts. The Phase 1 EXTERNAL
C processing then emits "extern void link_(...)" at file scope,
C conflicting with gap_func.h's "f2c_integer link_(...)".
C
C gfortran: OK (with gap_func.f and driver.f)
C deepf2c:  FAIL (BUILD_FAIL)
C
      SUBROUTINE CALL_LINK_SUB
      EXTERNAL        LINK
      INTEGER         NOSBE
      NOSBE = 1
      IF (NOSBE .GT. 0) CALL LINK (-1, NOSBE, 1)
      RETURN
      END
