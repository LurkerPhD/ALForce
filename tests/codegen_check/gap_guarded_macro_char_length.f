C CODEGEN_CHECK
C Provenance: benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_write.F
C   line 888: `character*(MAX_NELS) text` inside test_nf_rename_att, where
C   MAX_NELS is defined in the companion header tests.inc inside its
C   `#ifndef UD_TESTS_INC / #define MAX_NELS 64 / #endif` include guard.
C
C Failure (netcdf-fortran nf_test CRASHED, suite exited 8): the generated
C   test_write.cpp declares `f2c::fstring<1> text;` instead of width 64, and
C   also folds `len(text)` to 1.  The hidden character length passed to
C   nf_get_att_text is therefore 1, so only the first character is read back
C   and test_nf_rename_att reports five `nf_get_att_text: unexpected value`
C   failures (one per character attribute longer than one byte).
C
C Root cause: a CHARACTER length given by a macro defined under a #ifndef
C   guard is not resolved to a guarded/constant length; the declaration falls
C   back to the bare-CHARACTER default length 1.  An unguarded `#define` of
C   the same macro folds to `f2c::fstring<64> text;` correctly.
C
C A correct conversion must not emit the length-1 fallback for `text`.
C CHECK: NOT f2c::fstring<1> text;
#ifndef GAP_CHAR_LEN_GUARD
#define GAP_CHAR_LEN_GUARD
#define GAP_CHAR_LEN_MACRO 64
#endif
      PROGRAM GAPGUARDEDMACROLEN
      IMPLICIT NONE
      CHARACTER*(GAP_CHAR_LEN_MACRO) TEXT
      INTEGER N
      N = LEN(TEXT)
      IF (N .EQ. 64) THEN
         PRINT *, 'PASS', N
      ELSE
         PRINT *, 'FAIL', N
      END IF
      END
