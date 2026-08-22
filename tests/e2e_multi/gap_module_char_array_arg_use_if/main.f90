! gap_module_char_array_arg_use_if — converted unit that USE-imports a
! CHARACTER array from an external module and passes LEN(arr) plus the array
! itself as actual arguments to a subroutine whose dummy is an explicit-shape
! CHARACTER(LEN=MWLEN) array, with the callee's interface obtained from a
! USE_IFs-style module (not an in-file INTERFACE block).
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-CC/CC_OUTPUTS.f90
!   USE SCONTR, ONLY : BLNK_SUB_NAM, CC_CMD_DESCRIBERS, LSUB, NCCCD, NSUB
!   USE CC_OUTPUTS_USE_IFs          ! USE PARSE_CHAR_STRING_Interface
!   ...
!   CALL PARSE_CHAR_STRING ( CHAR_STRING, STRING_LEN, NCCCD,
!                            LEN(CC_CMD_DESCRIBERS), NUM_WORDS,
!                            CC_CMD_DESCRIBERS, IERR )
!
! Prod cycle: LK1/L1A-CC/CC_OUTPUTS  Failure: BUILD_FAIL
!   CC_OUTPUTS.cpp:55: error: request for member 'data' in
!     'cc_cmd_describers', which is of non-class type 'f2c::fstring<8> [31]'
!
! Root cause: the defining module stays a bare C array in the using unit's
! header (extern f2c::fstring<8> F2C_ABI_MODULE(scontr_like,
! cc_cmd_describers)[31];).  When the callee's explicit interface comes from
! a USE_IFs-style module, the whole-array actual argument lowers to
! <c array>.data() — a bare C array has no .data() member → g++ BUILD_FAIL.
! (With an in-file INTERFACE block the same argument lowers to the array
! name decay and compiles — gap_module_char_array_len_arg covers that
! variant and passes after the f2c::len(C array) overload was added.)
!
! Fortran:   PASS (prints PASS: HELLO)
! deepf2c:   FAIL (BUILD_FAIL — .data() on non-class C array)
PROGRAM MAIN
  USE SCONTR_LIKE
  USE PARSE_STR_IFACE
  IMPLICIT NONE
  CHARACTER(LEN=20) :: CHAR_STRING
  INTEGER :: STRING_LEN, NUM_WORDS, IERR, I
  STRING_LEN = 5
  CHAR_STRING = 'HELLO'
  DO I = 1, NCCCD
    CC_CMD_DESCRIBERS(I)(1:) = ' '
  ENDDO
  CALL PARSE_STR ( CHAR_STRING, STRING_LEN, NCCCD, LEN(CC_CMD_DESCRIBERS), NUM_WORDS, CC_CMD_DESCRIBERS, IERR )
  IF (IERR == 0 .AND. NUM_WORDS == 1) THEN
    PRINT *, 'PASS: ', CC_CMD_DESCRIBERS(1)
  ELSE
    PRINT *, 'FAIL'
  ENDIF
END PROGRAM
