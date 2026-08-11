C gap_cpp_open_fortran_write — converted routine: opens unit 8 exactly the
C way NASTRAN DSOCFF opens the NPTP data file — delete any stale file,
C then reopen as NEW, ACCESS='DIRECT', FORM='UNFORMATTED'.
C
C Source: benchmarks/NASTRAN-95/source/mds/dsocff.f (DSOCFF)
      SUBROUTINE GAPOPN(IS)
      CHARACTER*80 DSNAME
      INTEGER IS
      DSNAME = 'gapopn.dat'
      OPEN(UNIT=8, FILE=DSNAME, IOSTAT=IS, ERR=100, STATUS='UNKNOWN')
100   CLOSE(UNIT=8, STATUS='DELETE', IOSTAT=IS, ERR=701)
      OPEN(UNIT=8, FILE=DSNAME, RECL=64, STATUS='NEW',
     &     ACCESS='DIRECT', FORM='UNFORMATTED', IOSTAT=IS, ERR=702)
      RETURN
701   PRINT *, 'CLOSE ERR IS=', IS
      STOP
702   PRINT *, 'OPEN NEW ERR IS=', IS
      STOP
      END
