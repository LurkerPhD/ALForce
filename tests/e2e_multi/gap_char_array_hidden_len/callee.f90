! gap_char_array_hidden_len — CHARACTER array dummy drops hidden length arg
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1U/GET_SETID.f90 -> STOKEN.f90
!   GET_SETID calls STOKEN(SUBR_NAME, CARD1, ..., TOKTYP, TOKEN, ERRTOK,
!   THRU, EXCEPT); STOKEN declares TOKTYP/TOKEN as CHARACTER(8) arrays and
!   ERRTOK as CHARACTER(LEN=LEN(TOKSTR)).
!
! Prod failure: CRASHED (every MYSTRAN benchmark deck, 0.1s) after GET_SETID
!   was converted to C++ while STOKEN stayed Fortran:
!   "Fortran runtime error: Actual string length is shorter than the
!    declared one for dummy argument 'errtok' (3/257)"
!
! Root cause: the gfortran ABI reserves a hidden CHARACTER length slot for
!   EVERY CHARACTER dummy in argument-list order — including CHARACTER
!   arrays.  alforce's needs_hidden_char_len() omits the slot for array
!   dummies, so the length slots shift: the assumed-length scalar after the
!   array receives the NEXT scalar's length.  Here TOKTYP(3) is an array
!   (no hidden len from alforce) so ERRTOK receives THRU's length (3)
!   instead of its own 20 -> LEN(ERRTOK)=3, 'HELLO_MSG' truncates to 'HEL'.
!
! MYSTRAN's -fcheck=all turns this into a hard runtime error; without that
!   flag the mis-alignment still truncates -> DIFF.
!
! Minimal repro: callee.f90 (Fortran, not converted) + caller.f90 (converted
!   to C++).  caller.cpp passes (20, 3) as hidden lens; gfortran reads them
!   in dummy order (TOKTYP, ERRTOK, THRU) so ERRTOK gets 3.

      SUBROUTINE CALLEE ( TOKTYP, ERRTOK, THRU )
      CHARACTER(8)      :: TOKTYP(3)
      CHARACTER(LEN=*)  :: ERRTOK
      CHARACTER(3)      :: THRU
      WRITE(*,*) 'LEN(ERRTOK)=', LEN(ERRTOK)
      ERRTOK = 'HELLO_MSG'
      WRITE(*,*) 'ERRTOK=[', ERRTOK, ']'
      THRU = 'on '
      WRITE(*,*) 'THRU=[', THRU, ']'
      END
