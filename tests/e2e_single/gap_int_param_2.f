C     Test: subroutine parameter named INT → C++ keyword collision
C     Extracted from: benchmarks/NASTRAN-95/source/mis/a82int.f
C
C     Bug: alforce generates `f2c_integer& int = ...` (raw `int`) in
C     the parameter declaration, but `int_` (via _safe_ident()) in the
C     function body.  This causes a compile error because `int` is a
C     C++ keyword.
C
C     Related: ENTRY names with spaces (A8 2 INT → a82int)
C              and alternate return (*) in parameter list.
C
      SUBROUTINE A8 2 INT (*,A,N,B,INT)
      REAL            A(2)
      INTEGER         N, B, INT
      INTEGER         NT
C
      NT = 0
      IF (N .GT. 2) GO TO 50
      INT = N + B
      RETURN
C
      ENTRY K8 2 INT (*,A,N,B,INT)
C     ****************************
      NT = 1
      INT = N - B
      RETURN
C
 50   WRITE (6,60) N
 60   FORMAT (' N.GT.2/A82INT',I5)
 80   RETURN 1
      END

      PROGRAM PROG
      REAL            A(2)
      INTEGER         N, B, INT
C
      DATA A /1.0, 2.0/
      B = 3
C
      CALL A82INT (*10, A, 4, B, INT)
      WRITE (6,*) 'A82INT call: INT=', INT
      GOTO 20
 10   WRITE (6,*) 'A82INT call: alternate return'
 20   CONTINUE
C
      CALL A82INT (*30, A, 2, B, INT)
      WRITE (6,*) 'A82INT call: INT=', INT
      GOTO 40
 30   WRITE (6,*) 'A82INT call: alternate return'
 40   CONTINUE
C
      CALL K82INT (*60, A, 4, B, INT)
      WRITE (6,*) 'K82INT call: INT=', INT
      GOTO 70
 60   WRITE (6,*) 'K82INT call: alternate return'
 70   CONTINUE
C
      CALL K82INT (*80, A, 1, B, INT)
      WRITE (6,*) 'K82INT call: INT=', INT
      GOTO 90
 80   WRITE (6,*) 'K82INT call: alternate return'
 90   CONTINUE
      END
