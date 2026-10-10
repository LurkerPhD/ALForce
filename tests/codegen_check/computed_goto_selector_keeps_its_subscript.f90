! CODEGEN_CHECK
! A computed GO TO whose selector is an ARRAY ELEMENT must keep the
! subscript: the emitted `switch` selects on the element, not the array.
!
! Observed in LAPACK's test drivers (64 sites): `slacn2.f:183`
! `GO TO ( 20, 40, 70, 110, 140 )ISAVE( 1 )` emitted `switch (isave)`, and
! `dchkbb.f:550` `GO TO ( 40, 50, 60 )KMAGN( JTYPE )` emitted
! `switch (kmagn)`.  `switch` needs an integer, so where the dropped
! subscript left an array the code does not compile ("switch quantity not
! an integer", 116 error lines); where it left a scalar the same lowering is
! correct, which isolates the defect to the subscript.
!
! The parser's computed-GOTO branch consumed ONE token for the selector
! (`Identifier(name=...)`), so a subscripted or call selector lost
! everything after its first name; it now parses the F2018 11.1.8.2 integer
! EXPRESSION it is.
!
! The pattern is anchored to the caller's selector (`kmagn(jtype)`) rather
! than the bare `switch (` prefix: the defect's `switch (kmagn)` shares that
! prefix, but anchoring keeps the assertion honest if another switch is
! added to the unit.
!
! CHECK: HAS switch (kmagn(jtype))
      SUBROUTINE SEL(KMAGN, JTYPE, R)
      INTEGER JTYPE, KMAGN(3)
      REAL R
      GO TO ( 10, 20, 30 )KMAGN( JTYPE )
   10 R = 1.0
      GO TO 40
   20 R = 2.0
      GO TO 40
   30 R = 3.0
   40 CONTINUE
      RETURN
      END
