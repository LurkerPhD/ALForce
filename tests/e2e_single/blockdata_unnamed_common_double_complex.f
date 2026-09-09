C CONVERT_ONLY
C An unnamed BLOCK DATA unit whose COMMON block contains a DOUBLE COMPLEX
C member followed by an INTEGER*8 member.  The block must stride C at 16
C bytes, placing I8 at offset 16 (block total 24 bytes).  A layout that
C demotes the kinded members to the default 4-byte REAL/INTEGER would size
C the block 8 bytes and write I8 at offset 4.
C CHECK: HAS _f2c_blockdata_init
C CHECK: HAS f2c_dcomplex*>(cbdcc_ + 0)
C CHECK: HAS f2c_i8*>(cbdcc_ + 16)
      BLOCK DATA
      DOUBLE COMPLEX C
      INTEGER*8 I8
      COMMON /CBDCC/ C, I8
      DATA C/(1.0D0,2.0D0)/, I8/3_8/
      END
