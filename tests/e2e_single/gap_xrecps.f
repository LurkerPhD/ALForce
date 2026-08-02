C gap_wh_xrecps.f — Source: benchmarks/NASTRAN-95/source/mis/xrecps.f
C Prod cycle: xrecps  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL - "cannot convert const char to f2c_integer*")
C
C Root cause: EQUIVALENCE (EXTAB(1),CON(1)) links two arrays of
C different sizes.  In ENTRY functions, the codegen emits CON as a
C pointer alias: f2c_integer* con = extab.data().  When DATA
C initialization for CON (Hollerith values) is re-emitted in each
C ENTRY body, the codegen emits con = "    " — assigning a string
C literal to an integer pointer, which fails to compile.
C
C Fix: when emitting DATA initialization for an EQUIVALENCE alias
C that is a pointer (type ends with '*'), emit element-by-element
C assignment (con[i] = ...) instead of direct assignment.
      PROGRAM GAP_WH_XRECPS
      INTEGER A(12)
      CALL XFADJ(A, 0, 0)
      PRINT *, 'DONE'
      END

      SUBROUTINE XRECPS
      INTEGER CON(12), EXTAB(11), BF(1)
      EQUIVALENCE (EXTAB(1), CON(1))
      DATA CON / 4H    , 4H   0, 4H   1, 4H   2, 4H   3, 4H   4,
     1            4H   5, 4H   6, 4H   7, 4H   8, 4H   9, 4H   A /
      RETURN
C
      ENTRY XFADJ (BF, SD, KK)
      BF(1) = CON(2)
      RETURN
      END
