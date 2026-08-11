C Test: ASSIGN tracking variable must persist across calls (-fno-automatic)
C Source: benchmarks/NASTRAN-95/source/mis/ifp1xy.f  (exposed by ifp1s cycle,
C         T08-02-1A DIFF — USER FATAL MESSAGE 675)
C
C NASTRAN-95 compiles every .f with -fno-automatic, so ALL local
C variables are implicitly SAVE'd (static storage).  IFP1XY relies on
C this for XYPLOT card parsing: it sets 'ASSIGN 680 TO ICONT' +
C CONTIN = .TRUE. and RETURNS; on the next call it resumes via
C 'GO TO ICONT, (370,410,...,680,640)'.  The generated C++ declares the
C ASSIGN tracking var (_f2c_assign_icont) as a LOCAL variable that is
C re-initialized to 0 on EVERY call, so on the second call the switch()
C matches no case and execution falls through into the fresh-card path,
C where a continuation card beginning with a digit triggers
C 'USER FATAL MESSAGE 675' and aborts the run.
C
C This test reproduces the cross-call ASSIGN pattern in minimal form:
C   call 1: ASSIGN 100 TO ICONT, return (like IFP1XY returning for a
C           continuation card)
C   call 2: GO TO ICONT, (100,200) — must resume at label 100.
C With -fno-automatic the Fortran keeps ICONT = 100 across the calls.
C The generated C++ resets _f2c_assign_icont to 0, the switch falls
C through, and 'REACHED 100' is never printed.
C NEEDS_FNO_AUTOMATIC
      SUBROUTINE SUBC (N)
      INTEGER ICONT
      IF (N .EQ. 1) GO TO 10
C     SECOND CALL: RESUME VIA ASSIGNED GOTO (label set on first call)
      GO TO ICONT, (100, 200)
   10 CONTINUE
      ASSIGN 100 TO ICONT
      RETURN
  100 WRITE (*,*) 'REACHED 100'
      RETURN
  200 WRITE (*,*) 'REACHED 200'
      END

      PROGRAM MAIN
      CALL SUBC (1)
      CALL SUBC (2)
      END
