C     An IMPLICIT rule's kind must survive for every base type.
C
C     R27-3 (red), pre-existing.  `fortran_rule_to_cpp_type` -- the forward
C     authority for (type, kind) -> CppType -- honours the kind for INTEGER,
C     REAL, LOGICAL and COMPLEX, but returned early for CHARACTER before the
C     spelling was built, discarding the width in IMPLICIT CHARACTER*n:
C
C       IMPLICIT CHARACTER*10 (Z)  ->  char zzz   (should be f2c::fstring<10>)
C       ZZZ = 'HI'                 ->  zzz = "HI";  does not compile
C
C     The INTEGER rule is non-default too, and is exercised here so a fix
C     cannot move it: both rules take the same path through the parser and
C     the same authority, and only CHARACTER loses its kind.
C
C     Judged by output: the program prints LEN and KIND, so a wrong width or
C     a wrong kind is visible in the record.  Before the fix the generated
C     C++ did not compile at all, which this test also catches (the e2e
C     build fails).
      PROGRAM GAPIMPCKIND
      IMPLICIT CHARACTER*10 (Z)
      IMPLICIT INTEGER*8 (J)
      ZZZ = 'HI'
      JJ = 7
      PRINT *, LEN(ZZZ), KIND(JJ)
      PRINT *, '['//ZZZ//']'
      END
