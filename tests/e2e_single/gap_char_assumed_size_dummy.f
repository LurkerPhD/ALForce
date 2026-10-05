C gap_char_assumed_size_dummy — passing a CHARACTER*1 assumed-size array
C dummy (IFMT(*)) on to another routine: the void* ABI prologue derefs the
C parameter to `f2c::fstring<1>* ifmt` (raw pointer), but the call site
C emits `ifmt.data()` — request for member 'data' in 'ifmt', which is of
C pointer type 'f2c::fstring<1>*'.
C
C Source: NASTRAN-95 mds/wrtfmt.f (SUBROUTINE WRTFMT(IOUT,NWDS,IFMT);
C CHARACTER*1 IFMT(*); CALL FORWRT(IFMT,IOUT,NWDS)).
C
C Fortran:   PASS (no output)
C alforce:   FAIL (CPP_BUILD_FAIL — 'data' in pointer type)
      SUBROUTINE WRTFMT ( IOUT, NWDS, IFMT )
      CHARACTER*1  IFMT(*)
      CALL FORWRT ( IFMT, IOUT, NWDS )
      END
      SUBROUTINE FORWRT ( IFMT, IOUT, NWDS )
      CHARACTER*1  IFMT(*)
      INTEGER IOUT, NWDS
      END
      PROGRAM GAP_CHAR_ASSUMED_SIZE_DUMMY
      CALL WRTFMT(1, 2, 'X')
      END
