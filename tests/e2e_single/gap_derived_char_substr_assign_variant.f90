! gap_derived_char_substr_assign_variant — ALLOCATABLE CHARACTER array member
! slice assignment must stay an ARRAY SLICE (arr.slice), NOT a substring write.
!
! Discriminates against the proxy fix for gap_derived_char_substr_assign:
! a fix keyed on "member has no fixed extents" would mistake an ALLOCATABLE
! character array member (f2c::arr<fstring<N>>, runtime extents) for a scalar
! CHARACTER member and emit o.c.write_substr(...) — which f2c::arr has no
! member for, so the C++ fails to compile.  The authority is the member's
! CppType: only a non-array CppStringType member is a substring target.
!
      PROGRAM GAPDERIVEDCHARSUBSTRVAR
      IMPLICIT NONE
      TYPE CHARARR
        CHARACTER(LEN=8), ALLOCATABLE :: COLA(:)
        INTEGER                      :: COLB
      END TYPE
      TYPE(CHARARR) :: SH
      INTEGER :: I
      ALLOCATE(SH%COLA(25))
      DO I = 1, 25
         SH%COLA(I) = '        '
      END DO
      SH%COLA(1:3) = 'BAR'
      SH%COLB = 2
      WRITE(*,'(A,1X,I1)') SH%COLA(1), SH%COLB
      WRITE(*,'(A,1X,I1)') SH%COLA(2), SH%COLB
      WRITE(*,'(A,1X,I1)') SH%COLA(3), SH%COLB
      IF (SH%COLA(1) == 'BAR     ' .AND. &
          SH%COLA(2) == 'BAR     ' .AND. &
          SH%COLA(3) == 'BAR     ') THEN
         WRITE(*,*) 'OK'
      ELSE
         WRITE(*,*) 'FAIL'
      ENDIF
      END
