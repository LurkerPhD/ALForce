C gap_big_common_per_call.f -- Source: benchmarks/NASTRAN-95/source/mds/endput.f
C
C Root cause: deepf2c lowers a COMMON block declaration inside a
C subroutine to an OWNING f2c::arr (e.g. `arr<int> a(700000)`) that is
C constructed on EVERY call: malloc(2.8MB) + setZero() + _bind() to the
C shared block base, then the owned buffer is thrown away at return.
C
C In NASTRAN, /ZZZZZZ/ is 56MB and routines like ENDPUT/PUTSTR/GETSTR
C are called thousands of times by TMTSIO (GINO timing test, D01-00-0A),
C so the binary spends all its time in malloc/memset: the baseline
C mixed build TIMEOUTs on D01-00-0A (10s budget) while the pure-Fortran
C build finishes instantly.
C
C This case reproduces the pattern: a 700000-integer COMMON block
C (same size as NASTRAN's /ZZZZZZ/ in endput) is accessed from a
C subroutine called 30,000,000 times. Fortran runs in well under 1s;
C the deepf2c-generated C++ re-allocates the block buffer on every
C call (~19us/call even at -O3; the suite builds Release) and exceeds
C the 120s CTest TIMEOUT by a wide margin.
C
C Fortran:   PASS (runs in <1s, prints 42)
C deepf2c:   FAIL (generated C++ TIMEOUT: per-call COMMON re-allocation)
      PROGRAM GAP_BIG_COMMON_PER_CALL
      INTEGER A(700000)
      COMMON /BIGBLK/ A
      INTEGER I
      DO I = 1, 30000000
        CALL FILL
      END DO
      PRINT *, A(700000)
      END

      SUBROUTINE FILL
      INTEGER A(700000)
      COMMON /BIGBLK/ A
      A(700000) = 42
      END
