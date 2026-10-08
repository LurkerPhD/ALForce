! gap_defined_concat_derived_variant — discriminating variant for the
! defined-CONCATENATION fix.
!
! The original case (gap_defined_concat_derived.f90) has one derived-type
! operand and one CHARACTER LITERAL operand.  That shape is satisfied by
! several PROXY fixes, among them "compare the dummies that carry a name and
! let the ones that do not carry a name match anything" — which never has to
! answer what a CHARACTER dummy's type IS, and therefore never discovers that
! the type comparison was reading a field only some type classes have.
!
! This variant closes that escape hatch: a THIRD specific takes an INTEGER
! second dummy, so the comparison has to both (a) match a CHARACTER dummy
! and (b) FAIL to match an INTEGER one.  A permissive proxy binds
! ``TAG_THEN_TEXT`` for ``T // 7`` instead of ``TAG_THEN_INT``, which the
! printed output shows.
!
! The CHARACTER actuals include a VARIABLE as well as a literal, so the
! comparison cannot ride on a literal's spelling.  A plain CHARACTER //
! CHARACTER call is present too: that one must keep the INTRINSIC path (a
! (character,character) specific is forbidden — it "conflicts with intrinsic
! interface", gfortran rejects it), so the fix must not hijack it.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (CPP_BUILD_FAIL on the derived-type calls)

      MODULE M_VCAT
      IMPLICIT NONE
      PRIVATE
      PUBLIC :: TAG, OPERATOR(//)

      TYPE :: TAG
         INTEGER :: N = 0
      END TYPE TAG

      INTERFACE OPERATOR(//)
         MODULE PROCEDURE :: TAG_THEN_TEXT
         MODULE PROCEDURE :: TEXT_THEN_TAG
         MODULE PROCEDURE :: TAG_THEN_INT
      END INTERFACE OPERATOR(//)

      CONTAINS

      ! Result lengths differ per specific (8 / 8 / 4) so a mis-bound
      ! specific shows up in the printed text, not only in the build.
      FUNCTION TAG_THEN_TEXT( LVAL, RVAL ) RESULT( STR )
         TYPE(TAG), INTENT(IN) :: LVAL
         CHARACTER(LEN=*), INTENT(IN) :: RVAL
         CHARACTER(LEN=8) :: STR
         STR = 'T:' // RVAL(1:3)
      END FUNCTION TAG_THEN_TEXT

      FUNCTION TEXT_THEN_TAG( LVAL, RVAL ) RESULT( STR )
         CHARACTER(LEN=*), INTENT(IN) :: LVAL
         TYPE(TAG), INTENT(IN) :: RVAL
         CHARACTER(LEN=8) :: STR
         STR = LVAL(1:3) // ':T'
      END FUNCTION TEXT_THEN_TAG

      FUNCTION TAG_THEN_INT( LVAL, RVAL ) RESULT( STR )
         TYPE(TAG), INTENT(IN) :: LVAL
         INTEGER, INTENT(IN) :: RVAL
         CHARACTER(LEN=4) :: STR
         IF ( LVAL%N + RVAL == 42 ) THEN
            STR = 'OK42'
         ELSE
            STR = 'BAD '
         END IF
      END FUNCTION TAG_THEN_INT

      END MODULE M_VCAT

      PROGRAM GAP_DEFINED_CONCAT_DERIVED_VARIANT
      USE M_VCAT, ONLY : TAG, OPERATOR(//)
      IMPLICIT NONE
      TYPE(TAG) :: T
      CHARACTER(LEN=8) :: A, B
      CHARACTER(LEN=8) :: S

      T%N = 7
      A = 'abcde'
      B = 'WXYZ'

      ! derived // character literal
      S = T // 'abc'
      PRINT *, 'OK1:', S
      ! character literal // derived
      S = 'abc' // T
      PRINT *, 'OK2:', S
      ! derived // character VARIABLE (not a literal)
      S = T // A
      PRINT *, 'OK3:', S
      ! derived // INTEGER — must bind the INTEGER specific, not the
      ! CHARACTER one.  This is what a "nameable dummies only" proxy gets
      ! wrong.
      S = T // 35
      PRINT *, 'OK4:', S
      ! CHARACTER // CHARACTER stays intrinsic: no specific may be bound.
      S = A // B
      PRINT *, 'OK5:', S
      END PROGRAM GAP_DEFINED_CONCAT_DERIVED_VARIANT
