! gap_fstring_dyn_literal_cmp — a CHARACTER array whose declared length comes
! from a LEN(*) dummy (CHARACTER(LEN=LEN(CHK2)) :: A(2:9)) is lowered to
! f2c::arr<f2c::fstring_dyn>.  fstring_dyn has NO operator==/operator!=
! overload for const char*, so `A(i) /= 'Y'` compiles as a POINTER comparison
! via fstring_dyn::operator const char*() — always true for any value.
! Every legal 'Y'/'N' input therefore trips the error branch and STOP 1.
! (fstring_view and fstring<N> both have const char* overloads — only the
! fstring_dyn path is broken.)
!
! Source: MYSTRAN Source/LK1/L1A/ELEPRO.f90 (CHK_FLD validation loop).
! Prod cycle: ELEPRO  Failure: DIFF 103_one_subcase.bdf (21 diffs)
!   *ERROR  1013: PROGRAMMING ERROR IN SUBROUTINE CHK_FLD
!   SUBROUTINE CALLED WITH ILLEGAL VALUE FOR Y = . MUST BE EITHER Y OR N
!
! Fortran: PASS (prints "PASS: all CHK_FLD values are Y or N", exit 0)
! deepf2c: FAIL (A(i) != "Y" pointer-compare -> error branch -> STOP 1)
      PROGRAM GAP_FSTRDYN_LITCMP
      CALL GAP_CHECK ( 'Y', 'N', 'Y', 'N', 'Y', 'N', 'Y', 'N' )
      END PROGRAM GAP_FSTRDYN_LITCMP

      SUBROUTINE GAP_CHECK ( CHK2, CHK3, CHK4, CHK5, CHK6, CHK7, CHK8, CHK9 )
      CHARACTER(LEN=*), INTENT(IN) :: CHK2, CHK3, CHK4, CHK5, CHK6, CHK7, CHK8, CHK9
      CHARACTER(LEN=LEN(CHK2))     :: CHK_FLD_ARRAY(2:9)
      INTEGER                      :: I
      CHK_FLD_ARRAY(2) = CHK2
      CHK_FLD_ARRAY(3) = CHK3
      CHK_FLD_ARRAY(4) = CHK4
      CHK_FLD_ARRAY(5) = CHK5
      CHK_FLD_ARRAY(6) = CHK6
      CHK_FLD_ARRAY(7) = CHK7
      CHK_FLD_ARRAY(8) = CHK8
      CHK_FLD_ARRAY(9) = CHK9
      DO I = 2, 9
         IF ((CHK_FLD_ARRAY(I) /= 'Y') .AND. (CHK_FLD_ARRAY(I) /= 'N')) THEN
            WRITE(*,*) 'FAIL: CHK_FLD_ARRAY(', I, ') is neither Y nor N'
            STOP 1
         ENDIF
      ENDDO
      WRITE(*,*) 'PASS: all CHK_FLD values are Y or N'
      END SUBROUTINE GAP_CHECK
