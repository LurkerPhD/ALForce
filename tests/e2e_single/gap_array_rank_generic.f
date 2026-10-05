C gap_array_rank_generic.f
C Runtime dimension handling was hardcoded per rank:
C   - operator() only up to 6 dims (Fortran allows 7)
C   - cshift/eoshift/pack/unpack only 1-D (Fortran allows any rank)
C   - reshape only 1-D -> 2-D (Fortran allows any result rank)
C This test exercises the generic (variadic-template) paths:
C   7-dim element access, 2-D cshift (scalar + array shift),
C   2-D pack/unpack, 3-D reshape with ORDER.
C
C Fortran:  passes (gfortran/ifort, i4/i8)
C alforce:  C++ build FAIL before the runtime generalization.
      PROGRAM GAP_ARRAY_RANK_GENERIC
      IMPLICIT NONE
      INTEGER I, J, K, L, M, N, O, P, S
      INTEGER A7(2,2,2,2,2,2,2)
      INTEGER B(2,3), C(2,3), SRC(6), R3(2,1,3)
      INTEGER SH2(2)
      LOGICAL MASK2(2,3)
C 7-dim array access
      DO P = 1, 2
        DO O = 1, 2
          DO N = 1, 2
            DO M = 1, 2
              DO L = 1, 2
                DO K = 1, 2
                  DO J = 1, 2
                    A7(J,K,L,M,N,O,P) = J + K*10 + L*100 + M*1000
     &               + N*10000 + O*100000 + P*1000000
                  ENDDO
                ENDDO
              ENDDO
            ENDDO
          ENDDO
        ENDDO
      ENDDO
      WRITE(*, '(I7)') A7(1,1,1,1,1,1,1)
      WRITE(*, '(I7)') A7(2,2,2,2,2,2,2)
C 2-D cshift, scalar shift along dim 1
      DO J = 1, 3
        DO I = 1, 2
          B(I,J) = I + J*10
        ENDDO
      ENDDO
      C = CSHIFT(B, 1, 1)
      WRITE(*, '(6I4)') ((C(I,J), I=1,2), J=1,3)
C 2-D cshift, array shift along dim 2 (SHIFT length = column count = 2)
      SH2(1) = 1
      SH2(2) = 2
      C = CSHIFT(B, SH2, 2)
      WRITE(*, '(6I4)') ((C(I,J), I=1,2), J=1,3)
C 2-D pack / unpack
      MASK2 = .FALSE.
      DO J = 1, 3
        DO I = 1, 2
          IF (MOD(I+J, 2) .EQ. 1) MASK2(I,J) = .TRUE.
        ENDDO
      ENDDO
      C = 0
      C = UNPACK(PACK(B, MASK2), MASK2, 7)
      WRITE(*, '(6I4)') ((C(I,J), I=1,2), J=1,3)
C 3-D reshape with ORDER
      DO I = 1, 6
        SRC(I) = I
      ENDDO
      R3 = RESHAPE(SRC, (/2,1,3/), ORDER=(/3,1,2/))
      WRITE(*, '(6I4)') ((R3(I,1,J), I=1,2), J=1,3)
      END
