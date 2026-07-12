C gap_wh_krshft.f — Source: benchmarks/NASTRAN-95/source/mis/krshft.f
C Siege cycle: krshft  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C ENTRY KLSHFT has a goto label_20 that is defined in the shared
C trailing body after the entry.  The ENTRY function skips shared
C body emission when _entry_has_return is True, causing label_20
C to be missing (used but not defined).
      FUNCTION F1(N)
      INTEGER N
      IF (N .EQ. 1) GO TO 20
      F1 = 2
      RETURN
      ENTRY F2(I)
      GO TO 20
      F2 = 3
      RETURN
20    F1 = 4
      F2 = 5
      RETURN
      END

      PROGRAM GAP_WH_KRSHFT
      PRINT *, F1(0), F2(0)
      END
