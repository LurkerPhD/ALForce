! gap_const_dummy_substring_actual_variant — discriminates "a substring
! actual hands over a REGION OF ITS PARENT'S STORAGE, with the SUBSTRING's
! own length" against the proxy fixes that would satisfy the primary case
! (gap_const_dummy_substring_actual) alone.
!
! The primary case forwards `path(1:1)` to a callee whose CHARACTER dummy is
! `intent(in)` and only compares one character.  Several proxy fixes make it
! compile and print PASS:
!
!   * hand the callee the section VALUE's data() with the const stripped
!     (a const_cast / cv-stripping adapter) — compiles, and agrees with the
!     primary case because that callee only READS;
!   * copy the substring into a fresh temporary and pass the temporary;
!   * hand over the parent AND the parent's declared length.
!
! All three are proxies.  Fortran associates the actual with the dummy by
! REFERENCE (F2018 15.5.2.4) and the hidden length is the ACTUAL's, so two
! facts follow — asserted here on the same lower-bound-carrying substring the
! primary case uses:
!
!   * OVERWRITE(S(2:3)) — the callee declares `intent(inout)`, so it DEFINES
!     its dummy and the write must land in the PARENT: gfortran prints
!     S=[aZZdefgh].  A temporary-copy proxy silently discards the write (the
!     temporary dies at the end of the call) and fails HERE.
!   * TAKE(T2(2:4), L) — the length slot carries the SUBSTRING's own length,
!     LEN(T2(2:4)) = 3 — never the parent's (5).  A fix that passes the
!     parent's length fails HERE.
!
! The definability is the CALLEE's answer, never the caller's: the primary
! case's own dummy is `intent(in)`, and the same parent is read-only there.
!
! Fortran:  PASS (compiles & runs; self-check prints PASS)
! alforce:  FAIL before the fix (BUILD_FAIL — `const void*` to `void*` on
!           the INTENT(IN) substring actual of the primary case; and, on the
!           other shapes, the callee read the PARENT's length where
!           LEN(T2(2:4)) is 3)

MODULE GAP_CONST_DUMMY_SUBSTRING_VAR_M
  IMPLICIT NONE
CONTAINS
  ! A DEFINABLE (INTENT(INOUT)) CHARACTER dummy: the actual is associated
  ! with it by reference, so the substring hands over a region of its
  ! parent's storage and this write lands there.
  LOGICAL FUNCTION OVERWRITE(C)
    CHARACTER(LEN=*), INTENT(INOUT) :: C
    C = 'ZZ'
    OVERWRITE = .TRUE.
  END FUNCTION OVERWRITE

  ! A READ through an INTENT(IN) dummy: L must be the SUBSTRING's length.
  LOGICAL FUNCTION TAKE(P, L)
    CHARACTER(LEN=*), INTENT(IN) :: P
    INTEGER, INTENT(OUT) :: L
    L = LEN(P)
    TAKE = (P == 'bcd')
  END FUNCTION TAKE
END MODULE

PROGRAM GAP_CONST_DUMMY_SUBSTRING_VAR
  USE GAP_CONST_DUMMY_SUBSTRING_VAR_M
  IMPLICIT NONE
  CHARACTER(LEN=8) :: S, T2
  INTEGER :: OK, L
  LOGICAL :: T
  OK = 0
  S = 'abcdefgh'
  IF (OVERWRITE(S(2:3))) CONTINUE
  IF (S == 'aZZdefgh') OK = OK + 1
  T2 = 'xbcde'
  L = 0
  T = TAKE(T2(2:4), L)
  IF (T .AND. L == 3) OK = OK + 1
  IF (OK == 2) THEN
     WRITE(*,'(A)') 'PASS: a substring actual hands its parent region over'
  ELSE
     WRITE(*,'(A,I0,A,A,A,I0)') 'FAIL ok=', OK, ' S=[', S, '] L=', L
  END IF
END PROGRAM GAP_CONST_DUMMY_SUBSTRING_VAR
