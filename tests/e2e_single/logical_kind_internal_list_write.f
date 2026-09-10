C     Internal-file list-directed WRITE of every LOGICAL kind must spell T/F.
C
C     WRITE(*,*) / PRINT * format through the external value path
C     (write_default_fp), but an internal file — WRITE(char_var, *) —
C     formats through the separate sprintf_list_builder value path, which
C     had no LOGICAL branch at all: every kind was written as its storage
C     value, so every kind came out as "1"/"0"/"-1" instead of " T"/" F".
C     (Comment must avoid a slash-star sequence: the test suite preprocesses
C     fixed-form sources with -cpp.)  This test pins T/F for that path.
      PROGRAM LOGKINDINT
      IMPLICIT NONE
      LOGICAL*1 L1
      LOGICAL*2 L2
      LOGICAL*4 L4
      LOGICAL*8 L8
      CHARACTER*40 B

      L1 = .TRUE.
      L2 = .FALSE.
      L4 = .TRUE.
      L8 = .FALSE.
      WRITE (B, *) L1, L2, L4, L8
      PRINT '(A)', B

      L1 = .FALSE.
      L2 = .TRUE.
      L4 = .FALSE.
      L8 = .TRUE.
      WRITE (B, *) L1, L2, L4, L8
      PRINT '(A)', B

C     Logical expression results in an internal list-directed record:
C     these lower to C++ bool, which must also spell T/F.
      WRITE (B, *) L1 .AND. L2, L1 .OR. L2, .NOT. L2
      PRINT '(A)', B
      END
