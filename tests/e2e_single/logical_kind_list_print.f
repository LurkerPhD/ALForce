C     List-directed PRINT of every LOGICAL kind must print T/F.
C
C     LOGICAL*1 / LOGICAL*2 / LOGICAL*16 are C++ aliases of INTEGER*1 /
C     INTEGER*2 / INTEGER*16 (int8_t / int16_t / __int128), so the runtime
C     cannot tell them apart from the integer kinds by value type alone and
C     list-directed output printed " 1"/" 0" instead of " T"/" F" — while
C     LOGICAL*4 / LOGICAL*8 (distinct runtime types) were already correct.
C     This test pins T/F for scalars, arrays and mixed item lists.
      PROGRAM LOGKIND
      IMPLICIT NONE
      LOGICAL*1 L1, A1(2)
      LOGICAL*2 L2, A2(2)
      LOGICAL*4 L4, A4(2)
      LOGICAL*8 L8, A8(2)
      INTEGER I

      L1 = .TRUE.
      L2 = .TRUE.
      L4 = .TRUE.
      L8 = .TRUE.
      A1(1) = .TRUE.
      A1(2) = .FALSE.
      A2(1) = .FALSE.
      A2(2) = .TRUE.
      A4(1) = .TRUE.
      A4(2) = .FALSE.
      A8(1) = .FALSE.
      A8(2) = .TRUE.

C     Scalar, one kind per record.
      PRINT *, L1
      PRINT *, L2
      PRINT *, L4
      PRINT *, L8

C     False values.
      L1 = .FALSE.
      L2 = .FALSE.
      PRINT *, L1
      PRINT *, L2

C     Whole arrays (one field per element).
      PRINT *, A1
      PRINT *, A2
      PRINT *, A4
      PRINT *, A8

C     Mixed item list (column accounting around the logical fields).
      PRINT *, 'X', L4, 'Y'
      PRINT *, 1, A1(1), 2.5

C     Implied-DO over a logical array.
      PRINT *, (A1(I), I = 1, 2)
      PRINT *, (A2(I), I = 1, 2)
      PRINT *, (A4(I), I = 1, 2)

C     Logical expression results.
      L1 = .TRUE.
      L2 = .FALSE.
      PRINT *, L1 .AND. L2
      PRINT *, L1 .OR. L2
      PRINT *, .NOT. L2
      PRINT *, L1 .EQV. L2
      END
