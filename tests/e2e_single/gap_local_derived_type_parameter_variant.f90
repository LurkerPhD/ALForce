! gap_local_derived_type_parameter_variant — a derived-type PARAMETER must
! materialize its components by COMPONENT: keyword association by name, in the
! type's DECLARATION order, with the component's OWN DECLARED DEFAULT (not
! zero, not the constructor's source position) for an omitted one.
!
! Companion of gap_local_derived_type_parameter (that case pins "a
! derived-type PARAMETER gets a real declaration").  This one separates the
! candidate implementations of the value that declaration carries:
!
!   (a) braced init from the constructor's actuals IN SOURCE ORDER
!   (b) zero-fill of the omitted components (`{10, 0, 12}`)
!   (c) keyword association by COMPONENT NAME in DECLARATION order, an
!       omitted component keeping its declared default, and a trailing run of
!       omitted components left to C++'s own default member initializers
!
! Only (c) is the language rule (F2018 7.5.10.2: a keyword actual names the
! component it initializes wherever it sits; a component the constructor does
! not mention keeps its default initialization, F2018 7.5.10.1).  BAND is
! declared LO, MID, HI with NON-ZERO defaults 3, 4, 5 — so a zero-filled
! omission is visible — and both constructors below write their keyword
! actuals in a different order, omit MID, and (for L) omit the TRAILING HI too:
!
!              (a) source order   (b) zero-fill   (c) the rule
!   B = {10, 4, 12}   {10, 12, 0}      {10, 0, 12}    {10, 4, 12}
!   L = {3, 20, 5}    {20, 0, 0}       {0, 20, 0}     {20} -> LO 3, HI 5
!
! The trailing case is the other half: writing an element for HI would
! override its default (5) with that element, so `L` must stop after MID.
!
! The component values are constant expressions over a named constant
! (BASE+2, 2*BASE), not literals, so a fold that only carries literals
! through also shows up here.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (CPP_BUILD_FAIL: undeclared identifiers)

      MODULE M_BAND
      IMPLICIT NONE
      TYPE :: BAND
         INTEGER :: LO  = 3
         INTEGER :: MID = 4
         INTEGER :: HI  = 5
      END TYPE BAND
      INTEGER, PARAMETER :: BASE = 10

! Module-scope constant: keyword actuals out of declaration order, MID omitted.
      TYPE(BAND), PARAMETER :: B = BAND( HI = BASE + 2, LO = BASE )

      CONTAINS

      FUNCTION MK() RESULT(R)
      TYPE(BAND) :: R
! Procedure-local constant: LO and the TRAILING HI omitted.
      TYPE(BAND), PARAMETER :: L = BAND( MID = 2 * BASE )
      R = L
      END FUNCTION MK

      END MODULE M_BAND

      PROGRAM GAP_LOCAL_DT_PARAM_VARIANT
      USE M_BAND
      IMPLICIT NONE
      TYPE(BAND) :: R
      R = MK()
      IF (B%LO == 10 .AND. B%MID == 4 .AND. B%HI == 12 .AND. &
          R%LO == 3 .AND. R%MID == 20 .AND. R%HI == 5) THEN
         PRINT *, 'OK: derived-type parameters bound by component', &
            B%LO, B%MID, B%HI, R%LO, R%MID, R%HI
      ELSE
         PRINT *, 'FAIL: ', &
            B%LO, B%MID, B%HI, R%LO, R%MID, R%HI
      END IF
      END PROGRAM GAP_LOCAL_DT_PARAM_VARIANT
