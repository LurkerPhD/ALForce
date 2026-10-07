! gap_allocatable_scalar_owning_variant — discriminates the scalar-ALLOCATABLE
! fix against a fix keyed on the SHAPES the primary case happens to use.
!
! The primary case (gap_allocatable_scalar_owning) exercises a DERIVED TYPE
! and a deferred-length CHARACTER.  A fix that recognized only those two
! forms — "a derived-type scalar" or "f2c::fortran_char" — would pass it and
! still drop the attribute for an INTRINSIC scalar, which is the same
! construct: `integer, allocatable :: e` has exactly the same ALLOCATE /
! DEALLOCATE / ALLOCATED / auto-allocate-on-assignment semantics, and the
! same descriptor state.  The discriminator is the ELEMENT TYPE: the rule is
! a declared ATTRIBUTE (scalar + ALLOCATABLE), not the shape of the element.
!
! Every use the primary case covers is repeated here over INTEGER / REAL:
!   * an auto-allocated local (bare assignment),
!   * ALLOCATE / DEALLOCATE / ALLOCATED on a local,
!   * ALLOCATABLE dummies (INTENT(OUT) / INTENT(IN) / INTENT(INOUT)) and
!     passing the actual across the ABI,
!   * ALLOCATABLE scalar components of a derived type, allocated and freed
!     through `%`.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (CPP_BUILD_FAIL — 'f2c_i4' / 'struct box'
!            has no member named 'resize' / no matching call to 'allocated')

MODULE GAP_ALLOC_SCALAR_VAR_M
  IMPLICIT NONE

  TYPE :: BOX
     INTEGER, ALLOCATABLE :: IDATA
     REAL,    ALLOCATABLE :: RDATA
  END TYPE BOX

CONTAINS

  SUBROUTINE SET_INT(V, N)
    INTEGER, ALLOCATABLE, INTENT(OUT) :: V
    INTEGER, INTENT(IN) :: N
    ALLOCATE(V)
    V = N
  END SUBROUTINE SET_INT

  LOGICAL FUNCTION HAS_INT(V)
    INTEGER, ALLOCATABLE, INTENT(IN) :: V
    HAS_INT = ALLOCATED(V)
  END FUNCTION HAS_INT

  SUBROUTINE BUMP(V)
    INTEGER, ALLOCATABLE, INTENT(INOUT) :: V
    IF (ALLOCATED(V)) V = V + 1
  END SUBROUTINE BUMP

  SUBROUTINE FREE_INT(V)
    INTEGER, ALLOCATABLE, INTENT(INOUT) :: V
    IF (ALLOCATED(V)) DEALLOCATE(V)
  END SUBROUTINE FREE_INT

END MODULE GAP_ALLOC_SCALAR_VAR_M

PROGRAM GAP_ALLOC_SCALAR_VAR
  USE GAP_ALLOC_SCALAR_VAR_M
  IMPLICIT NONE
  INTEGER, ALLOCATABLE :: E
  REAL, ALLOCATABLE :: X
  TYPE(BOX) :: B

  PRINT *, 'initial', ALLOCATED(E)
  E = 7                       ! intrinsic assignment allocates (F2018 10.2.1.3)
  PRINT *, 'assigned', ALLOCATED(E), E
  CALL BUMP(E)
  PRINT *, 'bumped', E
  CALL FREE_INT(E)
  PRINT *, 'freed', ALLOCATED(E)
  CALL SET_INT(E, 42)
  PRINT *, 'dummy', HAS_INT(E), E

  ALLOCATE(X)
  X = 2.5
  PRINT *, 'real', ALLOCATED(X), X
  DEALLOCATE(X)
  PRINT *, 'real freed', ALLOCATED(X)

  ALLOCATE(B%IDATA, B%RDATA)
  B%IDATA = 3
  B%RDATA = 1.5
  PRINT *, 'member', ALLOCATED(B%IDATA), B%IDATA, B%RDATA
  DEALLOCATE(B%IDATA, B%RDATA)
  PRINT *, 'member freed', ALLOCATED(B%IDATA), ALLOCATED(B%RDATA)
END PROGRAM GAP_ALLOC_SCALAR_VAR
