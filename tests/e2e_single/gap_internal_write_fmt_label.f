C gap_internal_write_fmt_label — WRITE to an internal-file CHARACTER
C substring with a FORMAT-statement label loses the format string.
C Source: benchmarks/NASTRAN-95/source/mis/strscn.f
C   WRITE(CHEAD(69:100), 8004 ) NTOP
C 8004  FORMAT('TOP AND BOTTOM  ',I4,' VALUES')
C Prod cycle: baseline (mis/strscn)  Failure: BUILD_FAIL
C   strscn.cpp:627:17: error: no matching function for call to
C     'sprintf(f2c::fstring<100>&, int, int)'
C     f2c::sprintf(chead, 69, 100), ntop;
C
C Root cause: the lowering resolves the FORMAT label to a format string
C for external and whole-string internal WRITEs, but for an internal
C write into a CHARACTER substring (chead(69:100)) the resolved fmt is
C dropped, so the emitter generates f2c::sprintf(chead, 69, 100) without
C the format argument.  The runtime sprintf() overloads require the
C format string (2-arg or 4-arg forms), so g++ rejects the 3-arg call.
C
C Expected Fortran output: "TOP AND BOTTOM    42 VALUES" then "OK";
C the C++ translation fails to compile.
      PROGRAM GAP_INTERNAL_WRITE_FMT_LABEL
      CHARACTER*100 CHEAD
      INTEGER NTOP
      NTOP = 42
      WRITE(CHEAD(69:100), 8004) NTOP
 8004 FORMAT('TOP AND BOTTOM  ',I4,' VALUES')
      WRITE(*,'(1X,A)') CHEAD(69:100)
      IF (CHEAD(69:100) .EQ. 'TOP AND BOTTOM    42 VALUES') THEN
         WRITE(*,*) 'OK'
      ELSE
         WRITE(*,*) 'FAIL'
      END IF
      END
