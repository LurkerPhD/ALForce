C gap_unit6_fd_collision.f — source: benchmarks/MYSTRAN/Source/UTIL/LINK_MESSAGE.f90 (SC1=6)
C prod cycle: L1A/IS_THIS_A_RESTART   fail: DIFF (Benchmark/EB-AQ3U2S004-GIV.DAT,
C           WRONG SYSTEM TIME STAMP ERROR 908 — .L1M header corrupted)
C
C Root cause: src/runtime/unit_manager.h _sync_fortran_stdout() decides
C that unit 6 was redirected by the Fortran runtime whenever file
C descriptor 6 happens to be a regular file (fstat(6) == S_ISREG), and
C repoints C++ WRITE(6,...) at that file via fdopen(6,"a").  MYSTRAN opens
C its .L1M restart file on fd 6 mid-run (gfortran allocates the lowest
C free fd), so the converted LINK_MESSAGE's screen write is captured into
C the .L1M file, corrupting its STIME header and aborting LINK 5 with
C ERROR 908 (WRONG SYSTEM TIME STAMP).
C
C This repro opens four scratch files so the fourth one lands on fd 6
C (fds 3,4,5 taken by the first three), then WRITE(6,*): Fortran writes
C the screen; the generated C++ writes into the fd-6 scratch file instead
C and stdout is empty.
C
C Fortran:   PASS (compiles and runs; "HELLO" on stdout)
C alforce:   FAIL (DIFF — "HELLO" vanishes from stdout, lands in the
C           fd-6 scratch file)
      PROGRAM GAP_UNIT6_FD_COLLISION
      OPEN(UNIT=10, FILE='gap_u6_f10.txt', STATUS='REPLACE')
      OPEN(UNIT=11, FILE='gap_u6_f11.txt', STATUS='REPLACE')
      OPEN(UNIT=12, FILE='gap_u6_f12.txt', STATUS='REPLACE')
      OPEN(UNIT=13, FILE='gap_u6_f13.txt', STATUS='REPLACE')
      WRITE(6,*) 'HELLO'
      CLOSE(10)
      CLOSE(11)
      CLOSE(12)
      CLOSE(13)
      END
