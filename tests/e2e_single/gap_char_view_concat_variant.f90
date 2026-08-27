! gap_char_view_concat_variant.f90 — concatenating an assumed-length
! CHARACTER(LEN=*) dummy with a fixed-length CHARACTER variable (no literal
! operand), via the Fortran `//` operator.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/SURFACE_FIT.f90 (sibling of
! gap_char_view_concat / gap_char_view_concat_write).
!
! Discriminant variant: the sibling tests drive the concat exclusively with
! string LITERALS on both sides of the dummy, which the lowering wraps in
! std::string(...):
!     'A:' // MSG // ':B'   →   std::string("A:") + msg + std::string(":B")
! A literal-only lowering special case (e.g. keying on "fstring_view is
! adjacent to a literal" in constant_fold_string_concat) would compile those
! two but miss THIS case, where a fixed-length CHARACTER local is
! concatenated with the assumed-length dummy and NO literal is involved:
!     PREFIX // MSG   →   prefix + msg   (fstring<10> + fstring_view)
! and
!     MSG // SUFFIX   →   msg + suffix   (fstring_view + fstring<5>)
! Both require the RUNTIME operator+ family on fstring_view to resolve, and
! they are emitted with no std::string wrap — so the fix must live in the
! runtime (fortran_string.h), not in lowering literal folding.
!
! Fortran:   PASS (compiles & runs under all 4 suite configs)
! deepf2c:   FAIL without the runtime fstring_view operator+ family
!            (CPP_BUILD_FAIL — no operator+ for fstring<10>+fstring_view /
!            fstring_view+fstring<5>).
      PROGRAM GAP_CHAR_VIEW_CONCAT_VARIANT
      CALL SUB1 ('hello')
      END

      SUBROUTINE SUB1 ( MSG )
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(IN) :: MSG
      CHARACTER(LEN=10) :: PREFIX
      CHARACTER(LEN=5) :: SUFFIX
      CHARACTER(LEN=20) :: OUT
      PREFIX = 'pre-'
      OUT = PREFIX // MSG
      IF (OUT(1:15) == 'pre-      hello') THEN
         PRINT *, 'GAP PASS case1'
      ELSE
         PRINT *, 'GAP FAIL case1 got=', TRIM(OUT)
      ENDIF
      SUFFIX = 'tail'
      OUT = MSG // SUFFIX
      IF (OUT(1:10) == 'hellotail') THEN
         PRINT *, 'GAP PASS case2'
      ELSE
         PRINT *, 'GAP FAIL case2 got=', TRIM(OUT)
      ENDIF
      END SUBROUTINE SUB1
