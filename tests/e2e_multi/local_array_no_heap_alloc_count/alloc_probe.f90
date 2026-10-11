! A small fixed-size local array must not heap-allocate on every call (R27-4).
! The local X1/X2/X3 in CLOOP have a compile-time extent, so they are STACK
! storage in Fortran; the conversion must not hand them to the allocator.  The
! probe calls CLOOP 200000 times and counts malloc/calloc with the allocator's
! own hooks (--wrap), which is how a mere relocation of the allocation is told
! apart from a fix.
      PROGRAM GAPLOCALARR
      IMPLICIT NONE
      DOUBLE PRECISION XX(2), YY(2), S
      INTEGER I, N
      N = 200000
      XX(1) = 1.0D0
      XX(2) = 2.0D0
      YY(1) = 3.0D0
      YY(2) = 4.0D0
      S = 0.0D0
      DO I = 1, N
        CALL CLOOP(XX, YY, 2)
        S = S + XX(1) + XX(2)
      ENDDO
      PRINT *, 'elem   ', S
      CALL SHAPES(XX, YY, S)
      PRINT *, 'shapes ', S
      END

      SUBROUTINE CLOOP(XX, YY, M)
      DOUBLE PRECISION XX(*), YY(*)
      DOUBLE PRECISION X1(2), X2(2), X3(2)
      INTEGER I, MM
      MM = M + M
      X1(1) = XX(1)
      X1(2) = XX(2)
      X2(1) = YY(1)
      X2(2) = YY(2)
      X3(1) = 0.0D0
      X3(2) = 0.0D0
      DO I = 1, MM
        X3(1) = X3(1) + X1(1)*X2(1) + X1(2)*X2(2)
        X3(2) = X3(2) - X1(2)*X2(1) + X1(1)*X2(2)
      ENDDO
      XX(1) = X3(1)
      XX(2) = X3(2)
      RETURN
      END

      SUBROUTINE SHAPES(A, B, S)
      DOUBLE PRECISION A(*), B(*), S
      DOUBLE PRECISION L1(2), L2(2)
!     element-wise ops
      L1(1) = A(1); L1(2) = A(2)
      L1(1) = L1(1) + B(1)
!     whole-array scalar broadcast
      L2 = 1.0D0
!     whole-array assignment from another array
      L2 = L1
!     reduction over the whole array
      S = S + L2(1) + L2(2)
      RETURN
      END
