C gap_wh_gigtkg.f — Source: benchmarks/NASTRAN-95/source/mis/gigtkg.f
C Siege cycle: gigtkg  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Feature: EXTERNAL WRITE where WRITE is a Fortran subroutine name
C (not the WRITE keyword). deepf2c should NOT emit an extern forward
C declaration for 'write' since it conflicts with the f2c runtime's
C write.h (already defines write_).
C Extracted from gigtkg.f lines 3, 82.
      SUBROUTINE GAP_WH_GIGTKG
      EXTERNAL WRITE
      INTEGER OUT
      OUT = 6
      CALL WRITE (OUT, 0, 0, 0)
      END
