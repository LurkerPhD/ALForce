! gap_char_literal_quote_constant.f90 — a one-character Fortran CHARACTER
! literal compared against a single character, when its VALUE is a quotation
! mark or a backslash, is emitted as an invalid C++ character constant.
!
! Source: benchmark/017-toml-f/toml-f/test/compliance/json_lexer.f90
!   subroutine next_string:
!       ch = lexer%chunk(pos:pos)                  ! a 1-char substring
!       if (ch == '"') exit                        ! :259 — a '"' literal
!       ... lexer%chunk(pos:pos) == '"' .and. ...  ! :267
!   and src/tomlf/de/lexer.f90 (:525)
!       character(1, tfc) :: backslash = achar(92, tfc)
!       escape = ch == char_kind%backslash
!   A lexer that scans TOML/JSON strings must compare the current character
!   against the quote characters themselves, so this shape is what a real
!   project demands.
!
! Root cause:
!   The operands of such a comparison are lowered by
!   `src/lowering/expr_hir.py::_as_char_lit` — the point that renders a
!   Fortran CHARACTER value as a C++ CHARACTER CONSTANT so it can be
!   compared with the plain `char` that `s(J)` yields.
!
!   A Fortran character literal is first lowered to a C++ STRING literal
!   (`_lower_char_literal`), so its content arrives C-escaped: `\` -> `\\`
!   and `"` -> `\"`, but an apostrophe is left bare.  `_as_char_lit` then
!   built the character constant by bracketing that interior with two
!   apostrophes and NEVER escaped it for a character constant, so a literal
!   whose value is an apostrophe came out as
!       s(1) == '''        <-- two apostrophes: an EMPTY character constant
!   and g++ rejected the whole file:
!       error: empty character constant
!   (When the value was `"` or `\` the helper declined the literal
!   altogether, and the comparison fell back to `s(J:J) == "\""` — which
!   happened to compile only because the runtime also defines a
!   substr_proxy-versus-const char* comparison.)
!
!   A C++ character constant that holds an apostrophe is spelled '\''.  That
!   is exactly the rule the assignment path already applies
!   (`stmt_hir._char_literal_single_quote`, which emits `q = '\''`), so the
!   two paths now read ONE escaping rule instead of two that can drift.
!
! Uses stdout to demonstrate: every comparison is reported and counted.
!
! Fortran: PASS (prints GAP PASS x7, exit 0)
! alforce: FAIL (BUILD_FAIL — `error: empty character constant`)
      PROGRAM GAP_CHAR_LITERAL_QUOTE_CONSTANT
      IMPLICIT NONE
      CHARACTER(LEN=3) :: S, T, U, V
      INTEGER :: NBAD

      NBAD = 0
      S = 'a"b'     ! a double quote in the MIDDLE  (control)
      T = 'a''b'    ! an apostrophe in the MIDDLE, doubled-quote spelling
      U = 'a\b'     ! a backslash in the MIDDLE
      V = 'aab'     ! no quote at all                (control)

      ! ── control: the plain case that always worked ──
      CALL GAP_CHECK ( V(1:1) == 'a', 'plain-a         ', NBAD )

      ! ── control: a literal that CONTAINS a quote but is longer than one
      ! character.  Already correct, so "has a quote" alone cannot be red. ──
      CALL GAP_CHECK ( S == 'a"b', 'middle-quote    ', NBAD )

      ! ── a one-character literal whose VALUE is a double quote ──
      CALL GAP_CHECK ( S(2:2) == '"', 'value-dquote    ', NBAD )
      ! ── ... and that same character is not an apostrophe ──
      CALL GAP_CHECK ( .NOT. (S(2:2) == ''''), 'dquote-not-apos ', NBAD )

      ! ── a one-character literal whose VALUE is an apostrophe, spelled with
      !    the doubled quote.  THE RED CASE. ──
      CALL GAP_CHECK ( T(2:2) == '''', 'value-apostrophe', NBAD )
      CALL GAP_CHECK ( .NOT. (T(2:2) == '"'), 'apos-not-dquote ', NBAD )

      ! ── a one-character literal whose VALUE is a backslash ──
      CALL GAP_CHECK ( U(2:2) == '\', 'value-backslash ', NBAD )

      IF (NBAD == 0) THEN
         WRITE(*,'(A)') 'GAP PASS all cases'
      ELSE
         WRITE(*,'(A)') 'GAP FAIL one or more cases'
      ENDIF
      END PROGRAM GAP_CHAR_LITERAL_QUOTE_CONSTANT

      SUBROUTINE GAP_CHECK ( GOT, TAG, NBAD )
      IMPLICIT NONE
      LOGICAL,INTENT(IN)           :: GOT
      CHARACTER(LEN=*),INTENT(IN)  :: TAG
      INTEGER,INTENT(INOUT)        :: NBAD
      IF (GOT) THEN
         WRITE(*,'(A,A)') 'GAP PASS ', TAG
      ELSE
         NBAD = NBAD + 1
         WRITE(*,'(A,A)') 'GAP FAIL ', TAG
      ENDIF
      END SUBROUTINE GAP_CHECK
