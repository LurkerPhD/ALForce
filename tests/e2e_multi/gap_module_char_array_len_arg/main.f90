! gap_module_char_array_len_arg — converted unit that imports a CHARACTER
! array from an external module, passes LEN(arr) and the array itself as
! actual arguments to a subroutine whose dummy is an explicit-shape
! CHARACTER(LEN=MWLEN) array.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-CC/CC_OUTPUTS.f90
!   USE SCONTR, ONLY : BLNK_SUB_NAM, CC_CMD_DESCRIBERS, LSUB, NCCCD, NSUB
!   ...
!   CALL PARSE_CHAR_STRING ( CHAR_STRING, STRING_LEN, NCCCD,
!                            LEN(CC_CMD_DESCRIBERS), NUM_WORDS,
!                            CC_CMD_DESCRIBERS, IERR )
! where SCONTR declares  CHARACTER(8*BYTE) :: CC_CMD_DESCRIBERS(NCCCD)
! (NCCCD = 31).
!
! Prod cycle: CC_OUTPUTS  Failure: BUILD_FAIL
!   CC_OUTPUTS.cpp:55: error: no matching function for call to
!     'len(f2c::fstring<8> [31])'
!   CC_OUTPUTS.cpp:55: error: request for member 'data' in
!     'cc_cmd_describers', which is of non-class type 'f2c::fstring<8> [31]'
!
! Root cause: the defining module stays native Fortran, so module_use_pass
! maps its CHARACTER array to a bare C array type
! (extern f2c::fstring<8> F2C_ABI_MODULE(scontr_like, cc_cmd_describers)[31];
! in the using unit's generated header).  But the using unit's lowering
! lowers LEN(<char array>) to f2c::len(<c array>) — no matching overload —
! and lowers the whole-array actual argument to <c array>.data() — a bare C
! array has no .data() member → g++ BUILD_FAIL.
!
! (Distinct from gap_external_module_explicit_shape_arg: that case is a
! REAL(8) array, so it only hits the .data() error.  The LEN() intrinsic
! over a module CHARACTER array — f2c::len on a bare C array — is this
! case's own failure, and it is the first error in CC_OUTPUTS.cpp:55.)
!
! Fortran:   PASS (prints NUM_WORDS, WORD1, LEN_CHECK)
! alforce:   FAIL (BUILD_FAIL — f2c::len + .data() on non-class C array)
      PROGRAM MAIN
        USE SCONTR_LIKE
        IMPLICIT NONE
        CHARACTER(LEN=20) :: CHAR_STRING
        INTEGER :: STRING_LEN, NUM_WORDS, IERR
        INTERFACE
          SUBROUTINE PARSE_CHAR_STRING ( CHAR_STRING, STRING_LEN, MAX_WORDS, MWLEN, NUM_WORDS, WORDS, IERR )
            INTEGER :: MAX_WORDS, MWLEN, STRING_LEN, NUM_WORDS, IERR
            CHARACTER(LEN=*), INTENT(IN) :: CHAR_STRING
            CHARACTER(LEN=MWLEN), INTENT(OUT) :: WORDS(MAX_WORDS)
          END SUBROUTINE
        END INTERFACE
        STRING_LEN = 5
        CHAR_STRING = 'HELLO'
        CALL PARSE_CHAR_STRING ( CHAR_STRING, STRING_LEN, 31, LEN(CC_CMD_DESCRIBERS), NUM_WORDS, CC_CMD_DESCRIBERS, IERR )
        PRINT *, 'NUM_WORDS =', NUM_WORDS
        PRINT *, 'WORD1 = [', CC_CMD_DESCRIBERS(1), ']'
        PRINT *, 'LEN_CHECK =', LEN(CC_CMD_DESCRIBERS)
      END PROGRAM
