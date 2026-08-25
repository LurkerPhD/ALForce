C gap_test_lexer_keyword_split_variant.f -- discriminating variant
C root-cause discriminator for test_lexer [BUILD_FAIL: i4_pytest]
C
C The lexer-level keyword/identifier split asserted by
C test_keyword_plus_ident_no_space (DIMENSIONNUMS -> DIMENSION + NUMS)
C cannot be expressed as a purely lexical rule.  gfortran resolves
C keyword-vs-name at the syntax level, driven by the symbol table:
C   - DIMENSIONNUMS(2) as a bare statement (name unknown) -> DIMENSION
C     statement (verified: gfortran reports "Duplicate DIMENSION attribute"
C     when NUMS already carries DIMENSION)
C   - DIMENSIONNUMS(2) = 5 with DIMENSIONNUMS already declared as an
C     INTEGER array -> array-element ASSIGNMENT (verified: gfortran compiles
C     and prints 5)
C Same name, same "(" follow-on, different symbol-table state -- no
C lexical rule can tell them apart.  This case forces the array-element
C assignment through: a lexer that splits DIMENSIONNUMS mis-parses it as
C "DIMENSION NUMS(2) = 5" (an invalid DIMENSION statement) and fails, so
C any fix that reinstates the lexer split is a proxy and must fail here.
      PROGRAM GAP_TEST_LEXER_KEYWORD_SPLIT_VARIANT
      IMPLICIT NONE
      INTEGER DIMENSIONNUMS(2)
      DIMENSIONNUMS(2) = 5
      PRINT *, DIMENSIONNUMS(2)
      END PROGRAM GAP_TEST_LEXER_KEYWORD_SPLIT_VARIANT
