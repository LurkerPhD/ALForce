! gap_local_param_intrinsic_expr_variant — a MODEL inquiry in a local PARAMETER
! must fold from the ARGUMENT's declared kind, not from the file's default.
!
! The gap case (`gap_local_param_intrinsic_expr`) asks for one value, and one
! value is exactly what the two proxy fixes below also produce, so it cannot
! tell them apart.  This variant makes the kind VISIBLE instead:
!
!   INTEGER(4), INTENT(IN) :: V ; INTEGER, PARAMETER :: L4 = RANGE(V) + 1
!   INTEGER(8), INTENT(IN) :: V ; INTEGER, PARAMETER :: L8 = RANGE(V) + 1
!
!  1. "Fold RANGE from the FILE's default INTEGER width."  Correct Fortran
!     gives 10 and 19 (RANGE is 9 at INTEGER(4), 18 at INTEGER(8)); the proxy
!     gives 10 and 10 under -i4, and 19 and 19 under -i8.  Check (K1) fails
!     under either config — the two widths must stay distinct in BOTH.
!  2. "Fold RANGE from the DECLARATION's own kind."  Both constants are
!     declared bare INTEGER, so the declaration's kind IS the file default —
!     the same collapse as (1), and (K1) fails the same way.  The argument is
!     the authority (F2018 16.9.166: RANGE(INTEGER(k) ...) is a property of
!     the ARGUMENT's kind), never the constant being defined.
!  3. "Keep RANGE's argument REAL."  RANGE(1.0) is 37, so (K1) reads 38/38 —
!     also caught.
!
! (K2) pins the OTHER half of the fix: the fold (src/param_expr, used by
! ParamCollectPass) and the statement-level runtime call must agree, because
! both sides of `D1 == RANGE(1) + 1` describe the same number.  They only
! agree once a bare literal argument is given the file's default kind on the
! call side too — under -i8 the fold said 20 while the bare `int` literal
! made the runtime answer 10.
!
! Fortran:   PASS (prints OK twice, at -i4 and at -fdefault-integer-8)
! alforce (before the fix): the PARAMETER was never emitted at all — every use
!                           of it named an undeclared identifier.
      MODULE M_KIND_RANGE
      IMPLICIT NONE
      CONTAINS
      INTEGER FUNCTION L4_OF( V )
         INTEGER(4), INTENT(IN) :: V
         INTEGER, PARAMETER :: L4 = RANGE(V) + 1
         L4_OF = L4
      END FUNCTION L4_OF
      INTEGER FUNCTION L8_OF( V )
         INTEGER(8), INTENT(IN) :: V
         INTEGER, PARAMETER :: L8 = RANGE(V) + 1
         L8_OF = L8
      END FUNCTION L8_OF
      INTEGER FUNCTION D1_OF( )
         INTEGER, PARAMETER :: D1 = RANGE(1) + 1
         D1_OF = D1
      END FUNCTION D1_OF
      END MODULE M_KIND_RANGE

      PROGRAM GAP_LOCAL_PARAM_INTRINSIC_EXPR_VARIANT
      USE M_KIND_RANGE, ONLY : L4_OF, L8_OF, D1_OF
      IMPLICIT NONE
      INTEGER :: A, B
      A = L4_OF(1_4)
      B = L8_OF(1_8)
      PRINT *, 'L4 =', A, ' L8 =', B
      IF (A == 10 .AND. B == 19) THEN
         PRINT *, 'OK: RANGE folded from each argument kind'
      ELSE
         PRINT *, 'FAIL: RANGE folded from the wrong kind'
      END IF
      IF (D1_OF() == RANGE(1) + 1) THEN
         PRINT *, 'OK: fold and runtime inquiry agree'
      ELSE
         PRINT *, 'FAIL: fold and runtime inquiry disagree'
      END IF
      END PROGRAM GAP_LOCAL_PARAM_INTRINSIC_EXPR_VARIANT
