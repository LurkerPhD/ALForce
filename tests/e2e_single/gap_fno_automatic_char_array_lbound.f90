! gap_fno_automatic_char_array_lbound — under -fno-automatic, a local
! automatic-length CHARACTER array with a non-1 lower bound
! (CHARACTER(LEN=LEN(x)) :: A(2:9)) is hoisted to file-scope static storage
! as `static f2c::arr<f2c::fstring_dyn> a((9)-(2)+1);` but the set_lbound
! call that normalises the Fortran 2..9 indices is NOT emitted on the static
! (SAVE) declaration path.  The array is then indexed with the raw Fortran
! subscripts, so a(9) reads/writes _data[8] past the 8-element buffer ->
! heap corruption / SIGSEGV inside f2c::fstring_dyn::assign (memcpy).
! The non-static path is correct (emits a.set_lbound(0, 2)), so the bug is
! specific to the -fno-automatic hoisting.
!
! Source: MYSTRAN Source/LK1/L1A/ELEPRO.f90
!   CHARACTER(LEN=LEN(CHK_FLD2)) :: CHK_FLD_ARRAY(2:9)
!   CHK_FLD_ARRAY(2) = CHK_FLD2 ; ... ; CHK_FLD_ARRAY(9) = CHK_FLD9
! Prod cycle: ELEPRO  Failure: CRASHED 103_one_subcase.bdf (1.1s)
!   bt: elepro_ -> f2c::fstring_dyn::assign -> __memcpy SIGSEGV
!
! NEEDS_FNO_AUTOMATIC
! Fortran: PASS (prints ARR2=/ARR9= for both Y and N calls)
! deepf2c: FAIL (runtime SIGSEGV — a(9) writes past the 8-element array)
      PROGRAM GAP_FNO_AUTO_LBOUND
      CHARACTER(LEN=1) :: Y = 'Y'
      CHARACTER(LEN=1) :: N = 'N'
      CALL GAP_FILL ( Y, Y, Y, Y, Y, Y, Y, Y )
      CALL GAP_FILL ( N, N, N, N, N, N, N, N )
      END PROGRAM GAP_FNO_AUTO_LBOUND

      SUBROUTINE GAP_FILL ( STR2, STR3, STR4, STR5, STR6, STR7, STR8, STR9 )
      CHARACTER(LEN=*), INTENT(IN) :: STR2, STR3, STR4, STR5, STR6, STR7, STR8, STR9
      CHARACTER(LEN=LEN(STR2))     :: ARR(2:9)
      ARR(2) = STR2
      ARR(3) = STR3
      ARR(4) = STR4
      ARR(5) = STR5
      ARR(6) = STR6
      ARR(7) = STR7
      ARR(8) = STR8
      ARR(9) = STR9
      WRITE(*,*) 'ARR2=', ARR(2), ' ARR9=', ARR(9)
      END SUBROUTINE GAP_FILL
