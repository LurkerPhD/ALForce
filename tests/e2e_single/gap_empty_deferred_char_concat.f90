! gap_empty_deferred_char_concat.f90 — concatenating an EMPTY deferred-length
! CHARACTER allocatable (`CHARACTER(LEN=:), ALLOCATABLE`) with a fixed-length
! CHARACTER constant.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   json_value_print (:6257,:6492)
!       character(kind=CK,len=:),allocatable :: s_indent
!       s_indent = CK_''                      ! :6323 — empty on this path
!       s = s_indent//true_str                ! :6492 — true_str = CK_'true'
!   self-checked by jf_test_26.
!
! Root cause:
!   `s_indent` is a deferred-length ALLOCATABLE, lowered to f2c::fortran_char;
!   `true_str` is a `character(len=*),parameter`, lowered to f2c::fstring<4>.
!   alforce emits
!       s = s_indent + F2C_ABI_MODULE(json_parameters, true_str);
!   f2c::fstring<N>'s concat friends for a raw C string take `const char*`, and
!   f2c::fortran_char has an implicit `operator const char*()`.  The LEFT
!   operand therefore binds through that conversion and its width is measured
!   by `std::string(a)` — i.e. strlen over the descriptor's buffer, which is
!   sized to the DATA and is NOT NUL-terminated.  A LEN of 0 then contributes
!   whatever bytes happen to follow in memory, so
!       jf_test_26 printed `  "inputs.l": <4 garbage bytes>true,`
!   instead of `  "inputs.l": true,`.
!
!   The declared LEN is the authority: each operand contributes its own LEN,
!   never a strlen through operator const char*().
!
! This test exercises, against a non-empty fstring<4> constant `t = 'true'`:
!   empty deferred-length on the LEFT   `a//t`  → 'true'
!   empty deferred-length on the RIGHT  `t//a`  → 'true'
!   NON-empty deferred-length on the LEFT   (control) → 'abtrue'
!   NON-empty deferred-length on the RIGHT  (control) → 'abtrue'
!   BOTH operands empty                     (control) → ''
! The empty cases give the descriptor a storage byte that is not a NUL, so a
! strlen-based width is guaranteed to walk past LEN — that is what the corpus
! hit by luck.
!
! Fortran: PASS (prints GAP PASS x5, exit 0)
! alforce: FAIL (DIFF — the empty operand contributes trailing garbage)
      PROGRAM GAP_EMPTY_DEFERRED_CHAR_CONCAT
      IMPLICIT NONE
      CHARACTER(LEN=:),ALLOCATABLE :: A, B, S
      CHARACTER(LEN=*),PARAMETER   :: T = 'true'
      INTEGER :: NBAD

      NBAD = 0

      ! ── EMPTY deferred-length on the LEFT, non-empty on the RIGHT ──
      ! The descriptor has held a value before, so its storage byte is not a
      ! NUL and a strlen-based width cannot stop at the declared LEN of 0.
      A = 'XY'
      A = ''
      S = A//T
      CALL GAP_CHECK ( S, 'true', 'empty-left   ', NBAD )

      ! ── EMPTY deferred-length on the RIGHT ──
      S = T//A
      CALL GAP_CHECK ( S, 'true', 'empty-right  ', NBAD )

      ! ── control: NON-empty deferred-length on the LEFT ──
      B = 'ab'
      S = B//T
      CALL GAP_CHECK ( S, 'abtrue', 'nonempty-left', NBAD )

      ! ── control: NON-empty deferred-length on the RIGHT ──
      S = T//B
      CALL GAP_CHECK ( S, 'trueab', 'nonempty-rght', NBAD )

      ! ── control: BOTH operands empty ──
      S = A//A
      CALL GAP_CHECK ( S, '', 'both-empty   ', NBAD )

      IF (NBAD == 0) THEN
         WRITE(*,'(A)') 'GAP PASS all cases'
      ELSE
         WRITE(*,'(A)') 'GAP FAIL one or more cases'
      ENDIF
      END PROGRAM GAP_EMPTY_DEFERRED_CHAR_CONCAT

      SUBROUTINE GAP_CHECK ( GOT, WANT, TAG, NBAD )
      IMPLICIT NONE
      CHARACTER(LEN=*),INTENT(IN)    :: GOT, WANT, TAG
      INTEGER,INTENT(INOUT)          :: NBAD
      IF (GOT == WANT) THEN
         WRITE(*,'(A,A,A,A,A)') 'GAP PASS ', TAG, ' got=[', GOT, ']'
      ELSE
         NBAD = NBAD + 1
         WRITE(*,'(A,A,A,A,A)') 'GAP FAIL ', TAG, ' got=[', GOT, ']'
      ENDIF
      END SUBROUTINE GAP_CHECK
