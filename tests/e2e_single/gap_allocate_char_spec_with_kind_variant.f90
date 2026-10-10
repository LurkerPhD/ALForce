PROGRAM GAP_ALLOCATE_CHAR_SPEC_WITH_KIND_VARIANT
! Discriminating variant for the ALLOCATE CHARACTER type-spec.
!
! The defect is that the parser reads the char-selector as the single
! specifier ``LEN=`` instead of as a selector LIST (F2018 R721).  The
! obvious proxy fix reads the list as "KIND first, then LEN" — skip the
! KIND selector, then require a LEN selector.  That accepts the production
! spelling and fails everywhere the list is not that one shape, so this
! case pins the LIST, not one spelling of it:
!
!   1. (KIND=CK)         — KIND is the ONLY selector; the character length
!                          is then the default 1 (F2018 7.4.4.2).  A
!                          "skip KIND, then require LEN" fix has nothing to
!                          read, restores the token position and re-parses
!                          the statement as an allocation of the TYPE NAME
!                          ``character`` — the emitted ``character.resize``
!                          is a call on an undeclared identifier.
!   2. (LEN=4, KIND=CK)  — the LEN-first alternative (R721 form 2).  A fix
!                          that only looks for KIND in first position never
!                          recognises the spec.
!   3. (KIND=CK, LEN=4)  — the production spelling, WITH an array shape:
!                          json_value_module.F90:9664 writes
!                          ``allocate( character(kind=CK,len=max_len) :: vec(count) )``.
!                          The type-spec LEN is the ELEMENT length and the
!                          shape is the ELEMENT COUNT — two different
!                          resizes, so a fix that swallows the shape into
!                          the type-spec loses the array.
!   4. (10, CK)          — the POSITIONAL char-selector (R721 form 2 with
!                          the kind unkeyed).  Only the first positional
!                          selector is the length; reading the second as the
!                          length again sizes the string by the KIND value.
   IMPLICIT NONE
   INTEGER, PARAMETER :: CK = 1
   INTEGER :: I
   CHARACTER(KIND=CK,LEN=:), ALLOCATABLE :: KONLY
   CHARACTER(KIND=CK,LEN=:), ALLOCATABLE :: LENFIRST
   CHARACTER(KIND=CK,LEN=:), ALLOCATABLE :: VEC(:)
   CHARACTER(KIND=CK,LEN=:), ALLOCATABLE :: POSNL

   ALLOCATE(CHARACTER(KIND=CK) :: KONLY)
   WRITE(*,*) LEN(KONLY)

   ALLOCATE(CHARACTER(LEN=4, KIND=CK) :: LENFIRST)
   WRITE(*,*) LEN(LENFIRST)

   ALLOCATE(CHARACTER(KIND=CK,LEN=4) :: VEC(3))
   DO I = 1, 3
      VEC(I) = 'abcd'
   END DO
   WRITE(*,*) SIZE(VEC)
   WRITE(*,*) TRIM(VEC(2))

   ALLOCATE(CHARACTER(10, CK) :: POSNL)
   WRITE(*,*) LEN(POSNL)
END PROGRAM GAP_ALLOCATE_CHAR_SPEC_WITH_KIND_VARIANT
