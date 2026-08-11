C gap_close_fortran_unit — driver: mimics the NASTRAN DSOCFF->DSCLOS->DSOPFF
C sequence for the NPTP data file (unit 8):
C   1) DSOCFF opens unit 8 with STATUS='NEW', ACCESS='DIRECT',
C      FORM='UNFORMATTED' and leaves the connection open;
C   2) DSCLOS(8) must release that unit before the file is reopened;
C   3) DSOPFF reopens unit 8 with STATUS='UNKNOWN' (same DIRECT/
C      UNFORMATTED attributes).
C
C Pure-Fortran run:  GAPCLOS (Fortran CLOSE) releases unit 8, so the
C   DSOPFF reopen succeeds (REOPEN IS= 0).
C Mixed run:         GAPCLOS is converted to C++ and f2c::close(8) is a
C   no-op — the unit was opened by the gfortran runtime and is unknown
C   to the C++ UnitManager.  The gfortran unit-8 connection survives, so
C   the DSOPFF OPEN hits gfortran's already_open path ("Cannot change
C   STATUS parameter in OPEN statement") and returns IOSTAT=5002.
C
C Source: benchmarks/NASTRAN-95/source/mds/dsclos.f (DSCLOS) +
C        mds/dsocff.f (DSOCFF) + mds/dsopff.f (DSOPFF)
C Prod cycle: dsclos  Failure: DIFF (D01-00-0A — FATAL ERROR IN DSOPFF,
C            UNABLE TO OPEN UNIT= 8 IOSTAT= 5002)
      PROGRAM GAPCLOSDRV
      INTEGER IS
C --- DSOCFF: open unit 8 as NEW (direct unformatted), leave it open ---
      OPEN(UNIT=8, FILE='gap8.dat', RECL=16, STATUS='NEW',
     &     ACCESS='DIRECT', FORM='UNFORMATTED', IOSTAT=IS, ERR=702)
      PRINT *, 'OPEN NEW IS=', IS
C --- DSCLOS: converted C++ routine must release unit 8 ---
      CALL GAPCLOS(8)
C --- DSOPFF: reopen unit 8 with UNKNOWN status (same attrs) ---
      OPEN(UNIT=8, FILE='gap8.dat', RECL=16, STATUS='UNKNOWN',
     &     ACCESS='DIRECT', FORM='UNFORMATTED', IOSTAT=IS, ERR=701)
      PRINT *, 'REOPEN IS=', IS
      GO TO 999
701   PRINT *, 'REOPEN ERR IS=', IS
      GO TO 999
702   PRINT *, 'OPEN NEW ERR IS=', IS
999   CLOSE(8, STATUS='DELETE')
      END
