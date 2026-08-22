! gap_module_char_array_arg_use_if — USE_IFs-style interface module for the
! callee, mirroring how CC_OUTPUTS.f90 obtains the explicit interface of
! PARSE_CHAR_STRING via `USE CC_OUTPUTS_USE_IFs` (which USEs
! PARSE_CHAR_STRING_Interface) instead of an in-file INTERFACE block.
! Listed in f2c_convert.txt so the pipeline resolves the interface (its
! generated .cpp is empty — INTERFACE blocks emit no code); stays out of the
! C++ link via CMakeLists (only the .h is needed at compile time).
MODULE PARSE_STR_IFACE
  INTERFACE
    SUBROUTINE PARSE_STR ( CHAR_STRING, STRING_LEN, MAX_WORDS, MWLEN, NUM_WORDS, WORDS, IERR )
      INTEGER, INTENT(IN) :: MAX_WORDS, MWLEN, STRING_LEN
      INTEGER, INTENT(OUT) :: NUM_WORDS, IERR
      CHARACTER(LEN=*), INTENT(IN) :: CHAR_STRING
      CHARACTER(LEN=MWLEN), INTENT(OUT) :: WORDS(MAX_WORDS)
    END SUBROUTINE
  END INTERFACE
END MODULE PARSE_STR_IFACE
