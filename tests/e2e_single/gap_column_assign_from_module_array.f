      MODULE M
      DOUBLE PRECISION :: STRESS(9) = (/(1.0D0, K=1,9)/)
      END MODULE M

      PROGRAM P
C     A whole COLUMN written from a module array of fixed extent.
C     MYSTRAN MODEL_STUF.f03:1512 declares
C         REAL(DOUBLE) :: STRESS(9) = (/(ZERO, I=1,9)/)
C     and OFP3_ELFE_2D does
C         STRESS_RAW(:,M) = STRESS(:)
C     A module array with a LITERAL extent is emitted as the fixed-size
C     f2c::farrs<double,9,1>, so the column proxy needs an operator=
C     accepting that type; without it the C++ build fails outright
C     (OFP3_ELFE_2D, OFP3_STRE_NO_PCOMP, OFP3_STRN_NO_PCOMP -- TEST 4
C     aborts on BUILD with 4 such errors).
C     A dummy or an arr-typed local does NOT reproduce this: both yield
C     a type the proxy already accepts.
      USE M
      DOUBLE PRECISION RAW(9,3)
      INTEGER I, J
      DO 20 J = 1, 3
        STRESS = DBLE(J)
        RAW(:,J) = STRESS(:)
   20 CONTINUE
      DO 30 J = 1, 3
        DO 10 I = 1, 9
          WRITE (*,'(2I3,F8.1)') J, I, RAW(I,J)
   10   CONTINUE
   30 CONTINUE
      END
