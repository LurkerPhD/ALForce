! gap_char_literal_literal_concat — the consumer (see mod.f90 for the source
! and the root cause).  Extracted from 016-json-fortran's json_value_module.
!
! Every operand of the first concatenation is a CHARACTER PARAMETER inlined
! from the declaring module; the second concatenates an inlined constant
! (PAIR) with another one.  Both forms must be recognised as C++ string
! literals by the `//` folder.
!
! The program checks the CONCATENATED VALUE, not merely that it compiles: the
! expected strings are compared in the converted code itself, so a fold that
! produced the wrong characters (or a silently different length) is caught
! rather than only a build error.
!
! Fortran: PASS (prints BUILT=\['abc'\], PAIR=ab], NFAIL= 0, PASS)
! alforce: FAIL (BUILD_FAIL — sub.cpp emits
!                 out = "[" + "'" + ... → invalid operands of types
!                 'const char [2]' and 'const char [2]' to binary 'operator+')
      SUBROUTINE GAP_SUB
      USE GAP_CHAR_PARAMS
      IMPLICIT NONE
      CHARACTER(LEN=32) :: BUF
      INTEGER :: NFAIL
      NFAIL = 0

      BUF = START_ARRAY//SINGLE_QUOTE//'abc'//SINGLE_QUOTE//END_ARRAY
      PRINT '(A,A)', 'BUILT=', TRIM(BUF)
      IF (TRIM(BUF) /= "['abc']") NFAIL = NFAIL + 1

      BUF = PAIR//END_ARRAY
      PRINT '(A,A)', 'PAIR=', TRIM(BUF)
      IF (TRIM(BUF) /= 'ab]') NFAIL = NFAIL + 1

      PRINT '(A,I2)', 'NFAIL=', NFAIL
      IF (NFAIL == 0) THEN
         PRINT *, 'PASS'
      ELSE
         PRINT *, 'FAIL'
      END IF
      END SUBROUTINE GAP_SUB
