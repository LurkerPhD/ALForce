      PROGRAM CHK_A4_NUL
C
C     Test A-format READ with binary float data containing NUL bytes.
C     The float value 0x3F800001 has little-endian bytes 01 00 80 3F.
C     Byte 0 = 0x01 (non-NUL) triggers strlen=1 instead of 4,
C     which causes the A-format read to copy only 1 byte instead of 4.
C
      IMPLICIT NONE
      INTEGER*4 IV
      REAL*4    A, B
      CHARACTER*4 BUF

C     0x3F800001 = 1.00000012 (1.0 + FLT_EPSILON)
C     Little-endian: 01 00 80 3F
C     Byte 0 != 0 (strlen > 0), byte 1 = 0 (strlen < field width)
      IV = 1065353217
      A = TRANSFER(IV, A)

C     Write A with A4 format to internal file.
C     Write path uses memcpy + byte count (NUL-safe).
      WRITE (BUF, '(A4)') A

C     Read back with A4 format.
C     BUG: strlen(buf) = 1, only 1 byte copied, 3 bytes space-padded.
      B = 0.0
      READ (BUF, '(A4)') B

C     Compare: correct behavior preserves the value.
      IF (A .EQ. B) THEN
          WRITE (*,*) 'PASS'
      ELSE
          IV = TRANSFER(B, IV)
          WRITE (*,*) 'FAIL', IV
      END IF

      END
