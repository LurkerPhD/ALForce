! gap_fno_automatic_dummy_extent_array — a local automatic array whose
! explicit-shape extent references a dummy (INTENT(IN)) argument.  Under
! -fno-automatic deepf2c hoists the local to file-scope static storage, but
! the array's extent still references the dummy-argument name, which only
! exists inside the function body -> the file-scope declaration references an
! undeclared identifier -> BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_FEMAP_STRE_VECS.f90
!   SUBROUTINE WRITE_FEMAP_STRE_VECS (..., NUM_FEMAP_ROWS, ...)
!   INTEGER(LONG), INTENT(IN) :: NUM_FEMAP_ROWS
!   INTEGER(LONG) :: ELEM_NUMS(NUM_FEMAP_ROWS)
!   REAL(DOUBLE)   :: ELEM_VEC(NUM_FEMAP_ROWS)
! Prod cycle: WRITE_FEMAP_STRE_VECS  Failure: BUILD_FAIL
!   WRITE_FEMAP_STRE_VECS.cpp: error: 'num_femap_rows' was not declared in this scope
!   (static f2c::arr<f2c_i4> elem_nums(num_femap_rows); /
!    static f2c::arr<f2c_r8> elem_vec(num_femap_rows);)
!
! Root cause: under -fno-automatic every local is marked SAVE and hoisted to
! file-scope static storage.  A local automatic array whose extent is a dummy
! argument is hoisted as `static f2c::arr<T> a(n);` at file scope, but the
! dummy `n` is only materialised inside the function body
! (`const f2c_i4& n = ...`), so the file-scope initializer references an
! out-of-scope name -> compile error.
!
! NEEDS_FNO_AUTOMATIC
! Fortran: PASS (prints PASS)
! deepf2c: FAIL (build: 'n' was not declared in this scope)
      SUBROUTINE FILL_ARR(N)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: N
      INTEGER :: A(N)
      INTEGER :: I
      DO I = 1, N
         A(I) = I
      ENDDO
      IF (A(N) .EQ. N) THEN
         WRITE(*,'(A)') 'PASS'
      ELSE
         WRITE(*,'(A)') 'FAIL'
      ENDIF
      RETURN
      END

      PROGRAM GAP_AUTO_ARRAY
      IMPLICIT NONE
      CALL FILL_ARR(5)
      END
