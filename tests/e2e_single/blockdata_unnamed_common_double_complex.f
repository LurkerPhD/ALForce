C An unnamed BLOCK DATA unit whose COMMON block contains a DOUBLE COMPLEX
C member followed by an INTEGER*8 member.  The block must stride C at 16
C bytes, placing I8 at offset 16 (block total 24 bytes).  A layout that
C demotes the kinded members to the default 4-byte REAL/INTEGER would size
C the block 8 bytes and write I8 at offset 4.
C
C The DOUBLE COMPLEX member is initialized from a (re,im) DATA literal.
C Audit round-15 F-1 regression: blockdata's init_value_expr rendered the
C two-element HIR complex value as a Python repr, so the generated C++
C did not compile — the value must emit f2c_dcomplex(1.0e0, 2.0e0).
      BLOCK DATA
      DOUBLE COMPLEX C
      INTEGER*8 I8
      COMMON /CBDCC/ C, I8
      DATA C/(1.0D0,2.0D0)/, I8/3_8/
      END
      PROGRAM MAIN
      DOUBLE COMPLEX C
      INTEGER*8 I8
      COMMON /CBDCC/ C, I8
      WRITE(*,*) C
      WRITE(*,*) I8
      END
