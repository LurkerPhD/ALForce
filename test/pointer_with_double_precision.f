      PROGRAM CRAY_PTR_DEMO
      IMPLICIT NONE

      DOUBLE PRECISION TEST
      POINTER (AA, TEST(12,1))
      INTEGER AA
      DOUBLE PRECISION ARR(20,5)
      INTEGER I, J

      AA = LOC(ARR)
      DO J = 1, 5
         DO I = 1, 20
            ARR(I,J) = I*100 + J
         END DO
      END DO

      PRINT *, 'TEST = ', TEST

      END