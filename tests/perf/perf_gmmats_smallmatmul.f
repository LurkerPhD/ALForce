C PERF_REPRO: gmmats-pattern small matmul called in a huge loop.
C NASTRAN D06 hotspot: CALL GMMATS(TA,3,3,0,Z,3,1,0,C) is invoked
C tens of thousands of times per deck with tiny (3x3)(3x1) matrices.
C The deepf2c C++ conversion pays f2c::arr::operator() view/sink
C guards + per-call overhead on every element access, so this
C micro-pattern should show a large C++/Fortran ratio.
C PERF_XFAIL   (known-slow: arr view carries Eigen _data member.  Remove
C              this marker when ratio passes; target <=1.1x.)
      PROGRAM PERF_GMMATS_SMALLMATMUL
      IMPLICIT NONE
      INTEGER I, ITER, NITER
      REAL TA(3,3), Z(3), C(3), SINK
C     TA = rotation matrix, Z = vector.  Run many iterations.
      NITER = 10000000
      TA(1,1)=0.8660; TA(1,2)=-0.5; TA(1,3)=0.0
      TA(2,1)=0.5;    TA(2,2)=0.866; TA(2,3)=0.0
      TA(3,1)=0.0;    TA(3,2)=0.0;   TA(3,3)=1.0
      Z(1)=1.0; Z(2)=2.0; Z(3)=3.0
      SINK = 0.0
      DO ITER = 1, NITER
        CALL GMMATS(TA,3,3,0, Z,3,1,0, C)
        SINK = SINK + C(1) + C(2) + C(3)
      ENDDO
      PRINT *, 'sink =', SINK
      END

      SUBROUTINE GMMATS(A,IROWA,ICOLA,MTA, B,IROWB,ICOLB,NTB, C)
C     Minimal extraction of NASTRAN gmmats.f inner pattern.
      INTEGER ROWA,COLA,ROWB,COLB
      DIMENSION A(1),B(1),C(1)
      ROWA = IROWA
      COLA = ICOLA
      ROWB = IROWB
      COLB = ICOLB
      NTA = IABS(MTA)
      IF (NTA .EQ. 0) THEN
        ILIM= ROWA
        KLIM= COLA
        INCI= COLA
        INCKA= 1
      ELSE
        ILIM= COLA
        KLIM= ROWA
        INCI= 1
        INCKA= COLA
      ENDIF
      IF (NTB .EQ. 0) THEN
        JLIM= COLB
        INCJ= 1
        INCKB= COLB
      ELSE
        JLIM= ROWB
        INCJ= COLB
        INCKB= 1
      ENDIF
      DO 45 I = 1,ILIM*JLIM
   45 C(I) = 0.0
      IJ = 0
      I = 0
   50 I = I + 1
      IFIX=I*INCI-COLA
      J = 0
   60 J = J + 1
      IJ=IJ+1
      IA=IFIX
      JB=J*INCJ-COLB
      K = 0
   70 K = K + 1
      IA=IA+INCKA
      JB=JB+INCKB
      C(IJ)=C(IJ)+ A(IA) * B(JB)
      IF (K .LT. KLIM) GO TO 70
      IF (J .LT. JLIM) GO TO 60
      IF (I .LT. ILIM) GO TO 50
      RETURN
      END
