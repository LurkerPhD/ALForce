C gap_cpp_open_fortran_write — driver: mimics the NASTRAN DSOCFF->DSWRIT
C sequence for the NPTP data file (unit 8):
C   1) GAPOPN (converted to C++) opens unit 8 direct/unformatted RECL=64
C      and leaves the connection open;
C   2) this Fortran driver then WRITEs record 1 on unit 8.
C
C Pure-Fortran run:  OPEN and WRITE both go through libgfortran — unit 8
C   is connected, so the WRITE succeeds (WRITE OK IS= 0).
C Mixed run:         GAPOPN is converted to C++ and opens unit 8 via
C   f2c::open — the connection is owned by the C++ UnitManager and is
C   invisible to libgfortran.  The Fortran WRITE(8, REC=1) then fails
C   (the direct-access unit cannot be connected by the Fortran runtime)
C   with a nonzero IOSTAT, exactly like the production DSWRCC error
C   (STATUS= 5001).
C
C Source: benchmarks/NASTRAN-95/source/mds/dsocff.f (DSOCFF) +
C        mds/dswrit.f (DSWRIT)
C Prod cycle: dsocff  Failure: DIFF (D01-00-0A — "ERROR ENCOUNTERED IN
C            DSWRCC, UNIT= 8 RECORD= 1 STATUS= 5001")
      PROGRAM GAPOPNDRV
      INTEGER IS, BUF(4)
      DATA BUF /1, 2, 3, 4/
C --- GAPOPN: converted C++ routine opens unit 8 (direct, unformatted) ---
      CALL GAPOPN(IS)
      IF (IS .NE. 0) THEN
         PRINT *, 'OPEN ERR IS=', IS
         GO TO 999
      END IF
      PRINT *, 'OPEN OK IS=', IS
C --- Fortran WRITE to the unit the C++ side opened ---
      WRITE(8, REC=1, IOSTAT=IS, ERR=700) BUF
      PRINT *, 'WRITE OK IS=', IS
      GO TO 999
700   PRINT *, 'WRITE ERR IS=', IS
999   CLOSE(8, STATUS='DELETE')
      END
