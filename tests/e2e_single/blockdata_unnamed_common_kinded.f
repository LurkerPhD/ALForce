C An unnamed BLOCK DATA unit that initializes a kinded COMMON block
C (INTEGER*8 + REAL*8).  The block's layout must stride the members at
C their declared widths (8 + 8 = 16 bytes); a layout that demotes the
C kinded members to the default 4-byte INTEGER/REAL would size the block
C 8 bytes and write R8 at offset 4, overlapping I8's second half.
      BLOCK DATA
      INTEGER*8 I8
      REAL*8 R8
      COMMON /CBKD/ I8, R8
      DATA I8/1234567890123_8/, R8/2.5D0/
      END
      PROGRAM MAIN
      INTEGER*8 I8
      REAL*8 R8
      COMMON /CBKD/ I8, R8
      WRITE(*,*) I8
      WRITE(*,*) R8
      END
