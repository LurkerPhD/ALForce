! param_constexpr_scope — the PARAMETER emission contract.
!
! A PARAMETER is a NAMED COMPILE-TIME CONSTANT (F2018 19.3.1), not mutable
! storage, and its scope is the declaring program unit.  deepf2c used to
! emit every PARAMETER as `static T x = ...;` at FILE scope, which lost the
! per-unit scope (two units declaring `K` collapsed into one object).
!
! Contract as ruled 2026-10-01:
!   - PARAMETER declared in a MODULE      -> file-scope `constexpr`
!   - PARAMETER ARRAY (any scope)         -> `static f2c::array<T>`, NOT
!     `constexpr T x[n]`.  The object form keeps the 1-based `operator()`,
!     so subscripts read exactly as in the Fortran (`id(i)`, `ssv(ll)`) —
!     a bare C array would force every use site to `id[i-1]` and ripple
!     through the corpora (measured: MYSTRAN's TPLT2/ORDER_GAUSS).  A class
!     is not a literal type, so this genuinely cannot be constexpr; the
!     subscript consistency is worth more than the constexpr spelling.
!   - PARAMETER SCALAR in a program unit  -> still `static` (open, see below)
!
! Why the unit-scope SCALAR stays `static` — RULED 2026-10-01, do not "fix"
! this back to constexpr.  `d491f9a3` measured that a `constexpr` PARAMETER
! whose ADDRESS ESCAPES (passed by reference, so `&k` must be non-const
! `void*`) costs 3.25% of MYSTRAN's CPU: the const qualification changes
! GCC's inlining decision and spills the accumulator.  That commit dropped
! `constexpr` for ALL unit PARAMETERs because there was nothing to tell the
! escaping ones apart, and it recorded the cost as "a lost guard rail, not
! a behaviour change" — a write to a PARAMETER would now compile, but legal
! Fortran never writes one.
!
! The ruling accepts that trade as-is.  Separating the two cases would need
! a new address-escape analysis (escaping -> `static`, value-only ->
! `constexpr`); a `static` that never escapes still folds to an immediate
! on a value read (measured identical: 85.38M vs 85.40M instructions), so
! correctness and readability are both unaffected.  Not worth the analysis.
!
! C CODEGEN_CHECK
! C CHECK[I4]: NOT constexpr f2c_i4 m
! C CHECK[I8]: NOT constexpr f2c_i8 m
! C CHECK[I4]: HAS static f2c_i4 m = 3;
! C CHECK[I8]: HAS static f2c_i8 m = 3;
! C CHECK: HAS constexpr f2c_r8 alpha = 2.5
!   (no trailing `;`: the emitter spells the literal `2.5E0`, so
!    `2.5;` never appears — the assertion pinned the literal suffix
!    rather than the fact that alpha IS constexpr)
! C CHECK[I4]: HAS static f2c::array<f2c_i4> kp = {2, 3, 4}
! C CHECK[I8]: HAS static f2c::array<f2c_i8> kp = {2, 3, 4}
!   (width-qualified: the default INTEGER is 4 or 8 bytes per the build, so
!    the element type differs.  Both sides are written — pinning one spelling
!    in both builds was the defect that made the other build fail.)
MODULE PC_SCOPE_MOD
  USE ISO_C_BINDING
  IMPLICIT NONE
  ! module-scope PARAMETER: shared by the module's entities, so file scope.
  REAL(8), PARAMETER :: ALPHA = 2.5D0
  ! CHARACTER / COMPLEX / LOGICAL / arrays keep the OBJECT form: C++
  ! constexpr requires a literal type and a constant expression, which these
  ! do not provide through the runtime wrappers.
  CHARACTER(4), PARAMETER :: TAG = 'ABCD'
  COMPLEX(8),   PARAMETER :: ZED = (1.0D0, 2.0D0)
  LOGICAL,      PARAMETER :: FLAG = .TRUE.
  INTEGER,      PARAMETER :: KP(3) = (/2, 3, 4/)
END MODULE PC_SCOPE_MOD

SUBROUTINE PC_SCOPE_SUB(N)
  USE PC_SCOPE_MOD, ONLY : ALPHA, TAG, FLAG
  IMPLICIT NONE
  INTEGER, INTENT(IN) :: N
  ! unit-scope PARAMETER: visible to this unit and its CONTAINS children
  ! only, so it is emitted INSIDE the unit body.
  INTEGER, PARAMETER :: M = 3
  REAL(8) :: A(M)
  INTEGER :: I

  DO I = 1, M
    A(I) = DBLE(I) * ALPHA
  END DO

  IF (SIZE(A) == M .AND. TAG(1:2) == 'AB' .AND. FLAG) THEN
    WRITE(*,'(A,F6.2)') 'OK ', A(M)
  ELSE
    WRITE(*,'(A)') 'BAD'
  END IF
END SUBROUTINE PC_SCOPE_SUB

PROGRAM PC_SCOPE_MAIN
  IMPLICIT NONE
  CALL PC_SCOPE_SUB(3)
END PROGRAM PC_SCOPE_MAIN
