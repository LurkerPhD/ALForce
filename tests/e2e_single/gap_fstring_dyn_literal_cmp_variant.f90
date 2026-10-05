! gap_fstring_dyn_literal_cmp_variant — discriminating variant:
! forces every direction of the fstring_dyn comparison family, so any
! proxy fix fails on at least one of them:
!   1. literal on the LEFT  ('Y' /= S)  — kills a lowering-side rewrite
!      that only special-cases "dyn op literal" operand order, and kills
!      a runtime fix that adds only the member const char* operators.
!   2. relational operator (S <= 'A')  — kills a fix that adds only
!      operator== / operator!=.
!   3. cross-type vs LEN=* dummy (A(2) /= CHK_Y, A(2) is fstring_dyn and
!      CHK_Y is fstring_view)          — kills a fix that adds only the
!      const char* / char overloads.
!   4. array element both operand orders (A(3) /= CHK_N, 'N' /= A(3)).
!
! Fortran: PASS (prints "PASS: all dyn literal/cross-type comparisons
!                correct", exit 0) under gfortran and ifort, i4 and i8.
! alforce (this fix): PASS — fstring_dyn gains the full comparison
!                interface (const char*, char, fstring_view, fstring<M>
!                plus reversed free operators), matching fstring_view.
      PROGRAM GAP_FSTRDYN_LITCMP_VAR
      CALL GAP_CHECK ( 'Y', 'N' )
      END PROGRAM GAP_FSTRDYN_LITCMP_VAR

      SUBROUTINE GAP_CHECK ( CHK_Y, CHK_N )
      CHARACTER(LEN=*), INTENT(IN) :: CHK_Y, CHK_N
      CHARACTER(LEN=LEN(CHK_Y))    :: S
      CHARACTER(LEN=LEN(CHK_Y))    :: A(2:3)
      INTEGER                      :: I
      S = CHK_Y
      A(2) = CHK_Y
      A(3) = CHK_N
      IF ('Y' /= S) THEN
         WRITE(*,*) 'FAIL: reverse literal on left'
         STOP 1
      ENDIF
      IF (.NOT. (S == 'Y')) THEN
         WRITE(*,*) 'FAIL: == literal'
         STOP 1
      ENDIF
      IF (S <= 'A') THEN
         WRITE(*,*) 'FAIL: relational <= literal'
         STOP 1
      ENDIF
      IF (A(2) /= CHK_Y) THEN
         WRITE(*,*) 'FAIL: dyn vs assumed-length dummy'
         STOP 1
      ENDIF
      IF (A(3) /= CHK_N) THEN
         WRITE(*,*) 'FAIL: array element vs assumed-length dummy'
         STOP 1
      ENDIF
      IF ('N' /= A(3)) THEN
         WRITE(*,*) 'FAIL: array element reverse literal'
         STOP 1
      ENDIF
      DO I = 2, 3
         IF (A(I) < 'A') THEN
            WRITE(*,*) 'FAIL: array element relational < literal'
            STOP 1
         ENDIF
      ENDDO
      WRITE(*,*) 'PASS: all dyn literal/cross-type comparisons correct'
      END SUBROUTINE GAP_CHECK
