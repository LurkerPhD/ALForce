! gap_char_view_concat_write.f90 — concatenating a CHARACTER(LEN=*) dummy with
! string literals as a WRITE-statement data item inside a CONTAINS subroutine.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/SURFACE_FIT.f90
! EDD cycle: SURFACE_FIT  Failure: BUILD_FAIL
!   build_mystran/bisect_logs/023.log
!
! The failing source line (inside CONTAINS subroutine DEB_SURFACE_FIT):
!   WRITE(OUNT(2),'(A)') ' DEBUG 175 results from subr SURFACE_FIT'//MESSAGE//':'
! lowered to:
!   f2c::write(ount(2), "(A)"), std::string(" DEBUG 175 ...") + message + std::string(":")
! where MESSAGE (CHARACTER(LEN=*), host-associated into the contained routine)
! is f2c::fstring_view.  Unlike fstring<N> / fstring_dyn, fstring_view declares
! NO operator+ overloads, so g++ rejects std::string + fstring_view and
! fstring_view + std::string.
!
! This case drives the concat as a WRITE data item (the exact SURFACE_FIT form)
! and places it inside a CONTAINS subroutine so the generated code is a lambda
! capturing the fstring_view dummy — mirroring the real source.  The sibling
! gap_char_view_concat drives the same missing-operator+ gap via assignment to
! a fixed-length local.
!
! Fortran:   PASS (compiles & runs under all 4 suite configs; self-check GAP PASS)
! deepf2c:   FAIL (CPP_BUILD_FAIL — fstring_view has no operator+)
      PROGRAM GAP_CHAR_VIEW_CONCAT_WRITE
      CALL SUB1 (6, 'hello')
      END

      SUBROUTINE SUB1 ( UNIT, MSG )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: UNIT
      CHARACTER(LEN=*), INTENT(IN) :: MSG
      CALL DEB_IT
      CONTAINS
         SUBROUTINE DEB_IT
         WRITE(UNIT,'(A)') 'A:'//MSG//':B'
         IF ( ('A:'//MSG//':B') == 'A:hello:B' ) THEN
            PRINT *, 'GAP PASS'
         ELSE
            PRINT *, 'GAP FAIL'
         ENDIF
         END SUBROUTINE DEB_IT
      END SUBROUTINE SUB1
