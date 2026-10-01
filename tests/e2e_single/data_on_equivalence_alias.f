C     DATA applied to an EQUIVALENCE alias must write the memory the alias
C     points at.
C
C     `DATA XA/.../` where XA is EQUIVALENCEd onto X(1,1) initialises X.
C     Initialising the alias as if it were its own object leaves X
C     untouched, and the program prints whatever X happened to hold --
C     which is the shape this pins.
C
C     Three ranks and a control, because the defect lived in the anchor
C     arithmetic rather than in DATA: the aliases here are anchored at
C     column 1, column 3 and element 4 respectively, and the 3-D case
C     anchors one plane deep.  AGENTS.md forbids changing EQUIVALENCE
C     anchor math without a parity test, and this is that parity test.
C
C     The last block is the reverse red line: `DATA X/.../` written on the
C     MAIN name must keep working, so a fix that only handles the aliased
C     spelling is caught.
C
C     Every line prints a value that differs between the two behaviours, so
C     a regression is a DIFF on a named line rather than a silent pass.
C
C     One PROGRAM driving four subroutines rather than four programs: a
C     Fortran source file may hold only one main program (gfortran:
C     "Two main PROGRAMs"), so the shapes are separated by unit, not by
C     file.
      PROGRAM EQDATA
      CALL EQ2D
      CALL EQ3D
      CALL EQ1D
      CALL EQMAIN
      END

      SUBROUTINE EQ2D
      DOUBLE PRECISION X(2,4), XA(2,2), XB(2,2)
      EQUIVALENCE (X(1,1),XA(1,1)),(X(1,3),XB(1,1))
      DATA XA/1.D0, 2.D0, 3.D0, 4.D0/
      DATA XB/5.D0, 6.D0, 7.D0, 8.D0/
      WRITE(*,'(A,4F8.1)') '2d-a', X(1,1), X(2,1), X(1,2), X(2,2)
      WRITE(*,'(A,4F8.1)') '2d-b', X(1,3), X(2,3), X(1,4), X(2,4)
      END

      SUBROUTINE EQ3D
      DOUBLE PRECISION T(2,2,4), TA(2,2,2), TB(2,2,2)
      EQUIVALENCE (T(1,1,1),TA(1,1,1)),(T(1,1,3),TB(1,1,1))
      DATA TA/1.D0, 2.D0, 3.D0, 4.D0, 5.D0, 6.D0, 7.D0, 8.D0/
      DATA TB/11.D0, 12.D0, 13.D0, 14.D0, 15.D0, 16.D0, 17.D0, 18.D0/
      WRITE(*,'(A,4F8.1)') '3d-a', T(1,1,1), T(2,1,1),
     $   T(1,2,1), T(2,2,1)
      WRITE(*,'(A,4F8.1)') '3d-b', T(1,1,3), T(2,1,3),
     $   T(1,2,3), T(2,2,3)
      END

      SUBROUTINE EQ1D
      DOUBLE PRECISION V(6), VA(3), VB(3)
      EQUIVALENCE (V(1),VA(1)),(V(4),VB(1))
      DATA VA/1.D0, 2.D0, 3.D0/
      DATA VB/4.D0, 5.D0, 6.D0/
      WRITE(*,'(A,6F8.1)') '1d', V
      END

C     Reverse red line: DATA on the MAIN name, not on an alias.
C
C     Its locals are named XM/XMA/XMB rather than X/XA/XB on purpose.  A
C     same-named EQUIVALENCE+DATA local in a SECOND subroutine of the same
C     file is a separate defect -- the file-scope hoist emits the storage
C     twice and the generated C++ does not compile ("redefinition of
C     'f2c::array<double, 2> x'").  Minimal reproduction: two subroutines,
C     each with `REAL*8 X(2,2), XA(2)` + `EQUIVALENCE (X(1,1),XA(1))` +
C     `DATA XA/.../`.  Keeping it out of this fixture means a failure here
C     is about the ANCHOR arithmetic, which is what this case is for.
      SUBROUTINE EQMAIN
      DOUBLE PRECISION XM(2,4), XMA(2,2), XMB(2,2)
      EQUIVALENCE (XM(1,1),XMA(1,1)),(XM(1,3),XMB(1,1))
      DATA XM/1.D0, 2.D0, 3.D0, 4.D0, 5.D0, 6.D0, 7.D0, 8.D0/
      WRITE(*,'(A,4F8.1)') 'main-a', XM(1,1), XM(2,1), XM(1,2), XM(2,2)
      WRITE(*,'(A,4F8.1)') 'main-b', XM(1,3), XM(2,3), XM(1,4), XM(2,4)
      END
