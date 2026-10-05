! gap_char_array_descriptor_abi — callee side of the repro
! Source: benchmarks/MYSTRAN/Source/UTIL/SORT_INT3_CHAR2.f90 (converted, PASS)
!
! The two CHARACTER ARRAY dummies CARRAY1/CARRAY2 are declared CHARACTER(LEN=*):
! assumed-length CHARACTER arrays.  alforce converts this file too (mirroring
! SORT_INT3_CHAR2.f90 being PASS in the MYSTRAN edd loop), so its signature —
! is_assumed_char params at indices 6 and 7 — is registered in callee_signatures
! and drives the caller-side ABI classification of the actual arguments.
!
! The classification: for the CALLER (DRIVER.f90) the actuals ETYPE/EOFF are
! whole CHARACTER arrays matching assumed-length CHARACTER array dummies, which
! CallABIClassifierPass labels arg_abi = "char_star" (idx in ac_set).  The
! char_star wrap path (abi/call_lowering.py _wrap_char_star_lvalue) then lowers
! a cross-file module ALLOCATABLE array to .data() — but fortran_array has no
! .data() member (its first gfortran-descriptor field is a `void* data` data
! member) -> "expression cannot be used as a function" BUILD_FAIL.
      SUBROUTINE SORTI ( CALLING_SUBR, MESSAG, NSIZE, IARRAY1, IARRAY2, IARRAY3, CARRAY1, CARRAY2 )
      USE GAP_CHAR_ARR_MOD, ONLY: LONG
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(IN)    :: CALLING_SUBR
      CHARACTER(LEN=*), INTENT(IN)    :: MESSAG
! Integer dummies are INTEGER(LONG) to match the INTEGER(LONG=4) actuals in
! GAP_CHAR_ARR_MOD — the MYSTRAN original SORT_INT3_CHAR2.f90 declares them
! INTEGER(LONG).  A default-INTEGER dummy would be 8 bytes under -i8 while
! the actual is 4 bytes (KIND mismatch, Fortran undefined behavior) and the
! sort reads/writes out of bounds -> garbage output in the i8 reference.
      INTEGER(LONG), INTENT(IN)       :: NSIZE
      INTEGER(LONG), INTENT(INOUT)    :: IARRAY1(NSIZE)
      INTEGER(LONG), INTENT(INOUT)    :: IARRAY2(NSIZE)
      INTEGER(LONG), INTENT(INOUT)    :: IARRAY3(NSIZE)
      CHARACTER(LEN=*), INTENT(INOUT) :: CARRAY1(NSIZE)
      CHARACTER(LEN=*), INTENT(INOUT) :: CARRAY2(NSIZE)
      INTEGER :: I, J
      INTEGER :: IDUM1, IDUM2, IDUM3
      CHARACTER(LEN=LEN(CARRAY1)) :: CDUM1
      CHARACTER(LEN=LEN(CARRAY2)) :: CDUM2
! Simple bubble sort on IARRAY1, carrying the other arrays along
      DO I = 1, NSIZE - 1
         DO J = I + 1, NSIZE
            IF (IARRAY1(I) > IARRAY1(J)) THEN
               IDUM1 = IARRAY1(I); IARRAY1(I) = IARRAY1(J); IARRAY1(J) = IDUM1
               IDUM2 = IARRAY2(I); IARRAY2(I) = IARRAY2(J); IARRAY2(J) = IDUM2
               IDUM3 = IARRAY3(I); IARRAY3(I) = IARRAY3(J); IARRAY3(J) = IDUM3
               CDUM1 = CARRAY1(I); CARRAY1(I) = CARRAY1(J); CARRAY1(J) = CDUM1
               CDUM2 = CARRAY2(I); CARRAY2(I) = CARRAY2(J); CARRAY2(J) = CDUM2
            END IF
         END DO
      END DO
      WRITE(*,*) 'SORTI: called by ', TRIM(CALLING_SUBR), ' for ', TRIM(MESSAG)
      DO I = 1, NSIZE
         WRITE(*,'(I6,1X,I6,1X,I6,1X,A,1X,A)') IARRAY1(I), IARRAY2(I), IARRAY3(I), CARRAY1(I), CARRAY2(I)
      END DO
      END SUBROUTINE SORTI
