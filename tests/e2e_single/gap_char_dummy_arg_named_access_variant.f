C gap_char_dummy_arg_named_access_variant.f — discriminating variant of
C gap_char_dummy_arg_named_access.f.
C
C The base gap test covers a CHARACTER*(*) dummy argument whose name is the
C Fortran/C keyword ACCESS being consumed by an OPEN statement.  The hidden
C CHARACTER-length ABI slot for such a dummy is named `_f2c_len_<name>`; the
C slot's inner name must derive from the SAME source on every side:
C   - the callee signature reserves the slot (unit_hir / entry_hir /
C     CONTAINS-lambda declarations),
C   - the void*-deref block references the slot and declares the per-call
C     resolved-length local `_f2c_len_<name>_safe`,
C   - an expression-form call forwarding the dummy references that
C     resolved-length local via hidden_len_safe_name.
C When the dummy name needs C++ escaping (`access` → `access_` because
C `access` is a POSIX <unistd.h> function), a proxy fix that aligns only ONE
C side (e.g. stripping the trailing `_` in the deref block, or aligning only
C the signature declaration) passes the base test but leaves the expression-
C form forwarding broken: the deref local would be `_f2c_len_access__safe`
C (escaped) while the call site references `_f2c_len_access_safe` (raw), or
C vice versa.
C
C This variant calls the escaped-name assumed-char dummy through BOTH the
C CALL-statement path and an expression-form function call (the latter routes
C through hidden_len_safe_name).  Only a single name-derivation authority
C keyed on the C++-safe dummy name passes both; each proxy fix fails one.
C
C Fortran:  PASS (opens the file, writes, exit 0)
C alforce:  must PASS after the root-cause fix
      PROGRAM GAP_ACCESS_VARIANT
      CALL SUB('SEQUENTIAL')
      PRINT *, 'GAP_ACCESS_VARIANT OK'
      END

      SUBROUTINE SUB(ACCESS)
      CHARACTER*(*) ACCESS
      INTEGER IS, N
      N = LENSTR(ACCESS)
      WRITE(*,*) 'lenstr:', N
      OPEN(10, FILE='gap_access_variant.dat', STATUS='REPLACE',
     &     FORM='UNFORMATTED', ACCESS=ACCESS, ACTION='WRITE',
     &     IOSTAT=IS)
      WRITE(10) N
      CLOSE(10, STATUS='DELETE')
      END

      INTEGER FUNCTION LENSTR(S)
      CHARACTER*(*) S
      INTEGER I
      I = 0
      DO WHILE (I .LT. LEN(S))
         I = I + 1
      END DO
      LENSTR = I
      END
