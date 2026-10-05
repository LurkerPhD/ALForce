C gap_wh_waltim.f — Source: benchmarks/NASTRAN-95/source/mds/waltim.f
C Prod cycle: waltim  Failure: BUILD_FAIL
C
C Root cause: CALL ITIME(TIME) is a gfortran intrinsic that has no
C library symbol. alforce generates itime_() which fails to link:
C   undefined reference to `itime_'
C
C Same pattern as gap_wh_tdate.f (CALL IDATE).
C
C Variants covered:
C   - CALL ITIME via subroutine (total seconds)     (gap_wh_waltim)
C   - CALL ITIME directly from PROGRAM              (gap_wh_waltim_2)
C   - CALL ITIME via subroutine (seconds only)      (gap_wh_waltim_3)
C
C Fortran:   OK (compile & run)
C alforce:   FAIL (link error — undefined reference to itime_)
      SUBROUTINE WALTIM(WALSEC)
      INTEGER WALSEC, TIME(3)
      CALL ITIME(TIME)
      WALSEC = TIME(1) * 3600 + TIME(2) * 60 + TIME(3)
      RETURN
      END

      SUBROUTINE WALLSEC(SEC)
      INTEGER SEC, T(3)
      CALL ITIME(T)
      SEC = T(3)
      RETURN
      END

      PROGRAM MAIN
      INTEGER T, S
      INTEGER D(3)
      CALL WALTIM(T)
      PRINT *, 'WALTIM OK'
      CALL WALLSEC(S)
      PRINT *, 'WALLSEC OK'
C     Also test direct CALL ITIME in main
      CALL ITIME(D)
      PRINT *, 'ITIME OK'
      END
