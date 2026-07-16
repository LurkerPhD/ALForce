C gap_wh_tdate.f — Source: benchmarks/NASTRAN-95/source/mds/tdate.f
C Prod cycle: tdate  Failure: BUILD_FAIL
C
C Root cause: CALL IDATE() is a Fortran intrinsic (gfortran handles
C it at compile time). deepf2c generates F2C_ABI_PROC(idate)(...)
C which tries to link to idate_() — an external symbol that doesn't
C exist:
C   undefined reference to `idate_'
C
C The codegen should recognize IDATE as an intrinsic and handle it
C via the runtime equivalent, or emit a forward declaration that
C matches gfortran's runtime.
C
C Variants covered:
C   - CALL IDATE via subroutine (date reorder)  (gap_wh_tdate)
C   - CALL IDATE directly in main               (gap_wh_tdate_2)
C
C Fortran:   OK (compile & run — gfortran has IDATE intrinsic)
C deepf2c:   FAIL (link error — undefined reference to idate_)
      SUBROUTINE TDATE(DATE)
      INTEGER DATE(3), DATE1(3)
      CALL IDATE(DATE1)
      DATE(1) = DATE1(2)
      DATE(2) = DATE1(1)
      DATE(3) = DATE1(3)
      RETURN
      END

      PROGRAM MAIN
      INTEGER D(3)
      CALL TDATE(D)
      PRINT *, D(1), D(2), D(3)
C     Also test direct CALL IDATE in main
      CALL IDATE(D)
      PRINT *, D(1), D(2), D(3)
      END
