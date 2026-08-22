! gap_char_array_hidden_len — driver side of the repro
! Source: benchmarks/MYSTRAN/Source/LK1/L1U/GET_SETID.f90 (calls STOKEN)
! Prod failure: CRASHED — see callee.f90 header for the full analysis.
!
! deepf2c converts this file to C++ and emits
!   callee(toktyp.data(), errtok.data(), thru.data(), 20, 3)
! (hidden lens only for scalar CHARACTER args, in actual-arg order).
! gfortran-compiled callee.f90 expects lens for EVERY CHARACTER dummy in
! dummy order (TOKTYP, ERRTOK, THRU) -> ERRTOK receives 3 -> LEN(ERRTOK)=3
! -> 'HELLO_MSG' truncated to 'HEL' -> DIFF vs the Fortran reference.
      PROGRAM MAIN
      CHARACTER(LEN=8)  :: TOKTYP(3)
      CHARACTER(LEN=20) :: ERRTOK
      CHARACTER(LEN=3)  :: THRU
      TOKTYP(1) = 'INTEGER'
      TOKTYP(2) = 'REAL   '
      TOKTYP(3) = 'CHAR   '
      CALL CALLEE( TOKTYP, ERRTOK, THRU )
      WRITE(*,*) 'BACK: ERRTOK=[', ERRTOK, ']'
      WRITE(*,*) 'BACK: THRU=[', THRU, ']'
      END
