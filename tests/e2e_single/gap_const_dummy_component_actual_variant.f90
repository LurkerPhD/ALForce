! gap_const_dummy_component_actual_variant — discriminates "an INTENT(IN)
! dummy's descriptor component may be forwarded" against the two proxy fixes
! that would satisfy the primary case alone.
!
! The primary case (gap_const_dummy_component_actual) forwards the component
! to ONE callee, whose dummy is a plain `integer, intent(in) :: ival`.  Two
! proxy fixes make it compile and run:
!
!   * strip the `const` at the call site (``const_cast`` / an adapter that
!     only removes cv-qualifiers) — compiles, and passes the primary case,
!     because that callee wants exactly the object `&comp` names;
!   * keep the pre-existing ``&comp`` spelling and cast it to ``void*``.
!
! Both are proxies: they keep the ADDRESS OF THE DESCRIPTOR, which is only
! the right object when the DUMMY is itself ALLOCATABLE/POINTER.  Fortran's
! argument association is decided by the dummy (F2018 15.5.2.4) — gfortran
! emits ``plain (t.iv)`` for a plain dummy and ``descd (&t.iv)`` for an
! ALLOCATABLE one — so the discriminating axis is the CALLEE'S DECLARATION,
! and the variant asserts BOTH directions on the SAME component:
!
!   * ``CALL PLAIN_VAL(T%IVAL, ...)`` — a plain scalar dummy receives the
!     TARGET.  A descriptor address read as an INTEGER is a value that is
!     not 42, so the "keep the address" proxies fail here.
!   * ``CALL DESC_VAL(T%IVAL, ...)`` — an ALLOCATABLE dummy receives the
!     DESCRIPTOR.  A fix that unconditionally unwraps to the target would
!     fail here instead.
!
! The component is reached through BOTH an INTENT(IN) derived-type dummy (a
! ``const T&`` alias) and an INTENT(IN) POINTER dummy (a ``const
! f2c::scalar_ptr<T>&`` alias), because those are the two const shapes the
! primary case uses.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (BUILD_FAIL — the plain-dummy calls did not
!            compile at all: 'const void*' to 'void*'; and the pre-fix
!            spelling that DID compile passed the descriptor where a plain
!            dummy reads the target, printing values that are not 42)

MODULE GAP_CONST_DUMMY_COMPONENT_VAR_M
  IMPLICIT NONE

  TYPE :: HOLDER
     INTEGER, ALLOCATABLE :: IVAL
  END TYPE HOLDER

CONTAINS

  ! A PLAIN scalar dummy: its effective argument is the TARGET, so this
  ! callee binds the stored integer itself.
  SUBROUTINE PLAIN_VAL(I, R)
    INTEGER, INTENT(IN) :: I
    INTEGER, INTENT(OUT) :: R
    R = I
  END SUBROUTINE PLAIN_VAL

  ! An ALLOCATABLE dummy: its effective argument is the DESCRIPTOR, so this
  ! callee binds the descriptor object.
  SUBROUTINE DESC_VAL(A, R)
    INTEGER, ALLOCATABLE, INTENT(IN) :: A
    INTEGER, INTENT(OUT) :: R
    R = A
  END SUBROUTINE DESC_VAL

  ! Forwards the component of an INTENT(IN) derived-type dummy (bound
  ! ``const T&`` by the ABI deref block) to BOTH dummy forms.
  SUBROUTINE VIA_VALUE(T, RP, RD)
    TYPE(HOLDER), INTENT(IN) :: T
    INTEGER, INTENT(OUT) :: RP, RD
    CALL PLAIN_VAL(T%IVAL, RP)
    CALL DESC_VAL(T%IVAL, RD)
  END SUBROUTINE VIA_VALUE

  ! The same, through an INTENT(IN) POINTER dummy (``const
  ! f2c::scalar_ptr<HOLDER>&``).
  SUBROUTINE VIA_POINTER(P, RP, RD)
    TYPE(HOLDER), POINTER, INTENT(IN) :: P
    INTEGER, INTENT(OUT) :: RP, RD
    CALL PLAIN_VAL(P%IVAL, RP)
    CALL DESC_VAL(P%IVAL, RD)
  END SUBROUTINE VIA_POINTER

END MODULE GAP_CONST_DUMMY_COMPONENT_VAR_M

PROGRAM GAP_CONST_DUMMY_COMPONENT_VAR
  USE GAP_CONST_DUMMY_COMPONENT_VAR_M
  IMPLICIT NONE
  TYPE(HOLDER), TARGET :: T
  TYPE(HOLDER), POINTER :: Q
  INTEGER :: OK, RP, RD

  OK = 0
  ALLOCATE(T%IVAL)
  T%IVAL = 42
  Q => T

  RP = 0
  RD = 0
  CALL VIA_VALUE(T, RP, RD)
  IF (RP == 42 .AND. RD == 42) OK = OK + 1

  RP = 0
  RD = 0
  CALL VIA_POINTER(Q, RP, RD)
  IF (RP == 42 .AND. RD == 42) OK = OK + 1

  IF (OK == 2) THEN
     WRITE(*, '(A)') 'PASS: the dummy declares which object an allocated &
                      &component hands over'
  ELSE
     WRITE(*, '(A,I0,A,I0,A,I0)') 'FAIL: value=', RP, ' desc=', RD, &
                                  ' ok=', OK
  END IF
END PROGRAM GAP_CONST_DUMMY_COMPONENT_VAR
