C     gap_param_array_subscript_variant — discriminating variant for
C     gap_param_array_subscript.  Two guards against proxy fixes:
C       (1) DIFFERENT NAME: the PARAMETER array is named KD (not ID) so a
C           name-keyed special case (e.g. "if c_name == 'id'") fails — the
C           subscript must be classified structurally.
C       (2) UNIT SCOPING: another unit declares a SAME-NAMED local array KD
C           (not a PARAMETER); its subscripts must keep operator() (the
C           f2c::arr wrapper), never a bare-C [] routed through a
C           project-wide param-globals name set (the unit-scoped symbol
C           table is the sole authority — the call-argument side of this
C           lesson is gap_param_global_name_shadow).
C
C     Fortran:   PASS (POLLUTER prints 1 2 3 4, USER prints 2 3 5 7)
C     alforce:   must PASS after the structural fix
      PROGRAM MAIN
      IMPLICIT NONE
      CALL POLLUTER()
      CALL USER()
      END
      SUBROUTINE POLLUTER
      IMPLICIT NONE
      INTEGER KD(4)
      INTEGER A(12,12)
      INTEGER I
      PARAMETER (KD = (/3, 4, 5, 9/))
      DO I = 1, 4
        A(KD(I), KD(I)) = I
      END DO
      WRITE(*, '(4I3)') A(3,3), A(4,4), A(5,5), A(9,9)
      END
      SUBROUTINE USER
      IMPLICIT NONE
      INTEGER KD(4)
      INTEGER I
      KD(1) = 2
      KD(2) = 3
      KD(3) = 5
      KD(4) = 7
      WRITE(*, '(4I3)') (KD(I), I = 1, 4)
      END
