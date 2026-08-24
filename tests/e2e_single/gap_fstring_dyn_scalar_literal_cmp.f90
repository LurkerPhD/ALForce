! gap_fstring_dyn_scalar_literal_cmp — scalar counterpart of
! gap_fstring_dyn_literal_cmp (array-element version).  A SCALAR automatic-length
! CHARACTER (CHARACTER(LEN=LEN(CHK)) :: S, length from a LEN(*) dummy) is
! lowered to f2c::fstring_dyn.  fstring_dyn has NO operator==/operator!=
! overload for const char*, so `S /= 'Y'` compiles as a POINTER comparison
! via fstring_dyn::operator const char*() — always true for any value.
! A legal 'Y' input therefore trips the error branch and STOP 1.
! (fstring_view and fstring<N> both have const char* overloads — only the
! fstring_dyn path is broken, in both array-element and scalar form.)
!
! Source: MYSTRAN Source/LK1/L1A/ELEPRO.f90 (CHK_FLD validation loop).
! Prod cycle: ELEPRO  Failure: DIFF 103_one_subcase.bdf (21 diffs)
!   *ERROR  1013: PROGRAMMING ERROR IN SUBROUTINE CHK_FLD
!   SUBROUTINE CALLED WITH ILLEGAL VALUE FOR Y = . MUST BE EITHER Y OR N
!
! Fortran: PASS (prints "PASS: S equals Y", exit 0)
! deepf2c: FAIL (S != "Y" pointer-compare -> error branch -> STOP 1)
      PROGRAM GAP_FSTRDYN_SCALARCMP
      CALL GAP_CHECK ( 'Y' )
      END PROGRAM GAP_FSTRDYN_SCALARCMP

      SUBROUTINE GAP_CHECK ( CHK )
      CHARACTER(LEN=*), INTENT(IN) :: CHK
      CHARACTER(LEN=LEN(CHK))      :: S
      S = CHK
      IF (S /= 'Y') THEN
         WRITE(*,*) 'FAIL: S should equal Y'
         STOP 1
      ENDIF
      WRITE(*,*) 'PASS: S equals Y'
      END SUBROUTINE GAP_CHECK
