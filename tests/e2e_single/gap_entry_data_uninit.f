C gap_entry_data_uninit.f -- source: benchmarks/NASTRAN-95/source/mis/q4shps.f
C EDD cycle: q4shps (mis)  failure: DIFF T01-25-1A (CQUAD4 ELEMENT HAS
C   ILLEGAL GEOMETRY OR CONNECTIONS, SYSTEM FATAL 3037 in EMG)
C
C Root cause: q4shps.f declares a DATA-initialized DOUBLE PRECISION
C   array DLD and exposes it through an ENTRY point Q4SHPD. deepf2c
C   lowers ARRAY DATA inits to function-entry assignments at the top
C   of the translated MAIN body (q4shps), but the ENTRY Q4SHPD is a
C   separate generated function that reads DLD without ever executing
C   those assignments. In the T01-25-1A run EMG processes DOUBLE
C   PRECISION QUAD4 elements, which call Q4SHPD directly (quad4d.f
C   line 593: CALL Q4SHPD(XI,ETA,SHP,DSHP)) -- the ENTRY path never
C   touches the DATA-assignment code, so DLD stays all-zero. Shape
C   function derivatives collapse to constant 0.25/0.0, the Jacobian
C   vanishes and the element geometry is reported illegal (FATAL 2224).
C   In Fortran, DATA initialization is compile-time, so DLD is valid
C   no matter which entry is called first.
C
C Minimal repro: a DATA-initialized array used by an ENTRY that is
C   called directly, bypassing the parent routine's DATA assignments.
      PROGRAM GAP_ENTRY_DATA_UNINIT
      DOUBLE PRECISION DSHP(4), DSSHP(8)
      CALL Q4SHPD (0.5D0, 0.5D0, DSHP, DSSHP)
      IF (ABS(DSHP(1) - 0.0625D0) .LT. 1.D-9) THEN
         PRINT *, 'PASS DSHP1=', DSHP(1)
      ELSE
         PRINT *, 'FAIL DSHP1=', DSHP(1)
      END IF
      IF (ABS(DSSHP(1) + 0.125D0) .LT. 1.D-9) THEN
         PRINT *, 'PASS DSSHP1=', DSSHP(1)
      ELSE
         PRINT *, 'FAIL DSSHP1=', DSSHP(1)
      END IF
      END
      SUBROUTINE Q4SHPS (XI,ETA, SHP, SSHP)
      REAL XI,ETA, SHP(4), SSHP(8)
      DOUBLE PRECISION DI,ETD,DSHP(4),DSSHP(8),DLD(2,4)
      DATA DLD /-1.0D0,-1.0D0,1.0D0,-1.0D0,1.0D0,1.0D0,-1.0D0,1.0D0/
      DO 10 I=1,4
      SHP (I  ) = 0.25 * (1.0+XI) * 1.0
   10 CONTINUE
      RETURN
      ENTRY Q4SHPD (DI,ETD,DSHP,DSSHP)
      DO 20 I=1,4
      DSHP (I  ) = .25D0 * (1.D0+DI *DLD(1,I)) * (1.D0+ETD*DLD(2,I))
      DSSHP(I  ) = .25D0 * (1.D0+ETD*DLD(2,I)) * DLD(1,I)
      DSSHP(I+4) = .25D0 * (1.D0+DI *DLD(1,I)) * DLD(2,I)
   20 CONTINUE
      RETURN
      END
