C gap_slice_variadic.f
C Runtime slice() overload family is hardcoded per dimension/combination:
C   2-D: slice(range,int), slice(int,range), slice(range,range)
C   3-D: 5 of the 8 range/int combinations (missing int,int,range and
C        int,range,int)
C   4-D: ONLY the all-range slice — every fixed-index combination fails
C   5-D+: nothing
C The lowering/emitter side is already dimension-agnostic (every subscript
C renders as {lo,hi} or a bare scalar), so a 4-D/5-D section with scalar
C subscripts generates e.g. C.slice({1,3}, K, L, M) — which does not exist
C in the runtime → C++ build FAIL.  This test covers every combination the
C hardcoded family misses: the two 3-D gaps, four 4-D fixed-index shapes
C and a 5-D mixed section.
C
C Fortran:  passes (gfortran/ifort, i4/i8)
C alforce:  C++ build FAIL (missing slice overloads)
      PROGRAM GAP_SLICE_VARIADIC
      IMPLICIT NONE
      INTEGER B(3,4,5), C(3,4,5,6), A(3,4,5,6,7)
      INTEGER I, J, K, L, M, N
      N = 0
      DO K = 1, 5
        DO J = 1, 4
          DO I = 1, 3
            N = N + 1
            B(I,J,K) = N
          ENDDO
        ENDDO
      ENDDO
      N = 0
      DO L = 1, 6
        DO K = 1, 5
          DO J = 1, 4
            DO I = 1, 3
              N = N + 1
              C(I,J,K,L) = N
            ENDDO
          ENDDO
        ENDDO
      ENDDO
      N = 0
      DO M = 1, 7
        DO L = 1, 6
          DO K = 1, 5
            DO J = 1, 4
              DO I = 1, 3
                N = N + 1
                A(I,J,K,L,M) = N
              ENDDO
            ENDDO
          ENDDO
        ENDDO
      ENDDO
C 3-D gap: int,int,range  → B(K,L,:)        → 1-D
      WRITE(*, '(5I4)') B(2, 3, 1:5)
C 3-D gap: int,range,int  → B(K,:,L)        → 1-D
      WRITE(*, '(4I4)') B(2, 1:4, 3)
C 4-D: range,int,int,int → C(:,K,L,M)       → 1-D
      WRITE(*, '(3I4)') C(1:3, 2, 3, 4)
C 4-D: int,int,int,range → C(K,L,M,:)       → 1-D
      WRITE(*, '(6I4)') C(2, 3, 4, 1:6)
C 4-D: range,range,int,int → C(:,:,K,L)     → 2-D
      WRITE(*, '(12I4)') C(1:3, 1:4, 3, 4)
C 4-D: range,range,range,int → C(:,:,:,K)   → 3-D
      WRITE(*, '(60I4)') C(1:3, 1:4, 1:5, 6)
C 4-D: range,int,range,int → C(:,K,:,L)     → 2-D
      WRITE(*, '(15I4)') C(1:3, 2, 1:5, 4)
C 5-D: range,int,int,int,range → A(:,K,L,M,:) → 2-D
      WRITE(*, '(21I4)') A(1:3, 2, 3, 4, 1:7)
      END
