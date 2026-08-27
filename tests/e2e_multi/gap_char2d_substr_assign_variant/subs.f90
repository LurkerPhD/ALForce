!     gap_char2d_substr_assign_variant — consumer subroutine (see mod.f90
!     header).  Exercises element substring WRITE on a 0-based 2-D module
!     character array (columns 0 and 2) and element substring READ
!     (OU4_PART_MAT_NAMES(0,1)(1:2) == 'AB').
!
!     deepf2c must render flat column-major subscripts
!     `ou4_part_mat_names[(col - 0) * 33 + (row - 0)]` on both paths —
!     never `ou4_part_mat_names(i, j)` (no operator() on a flat extern C
!     array) and never an assumed 1-based lower bound.
      SUBROUTINE GAP_SUB_VARIANT
      USE GAP_CHAR2D_VARIANT_MOD, ONLY: OU4_PART_MAT_NAMES
      IMPLICIT NONE
      INTEGER :: I
      DO I = 0, 32
         OU4_PART_MAT_NAMES(I, 0)(1:) = ' '
         OU4_PART_MAT_NAMES(I, 2)(1:) = ' '
      ENDDO
      OU4_PART_MAT_NAMES(0, 1) = 'ABCD'
      IF (OU4_PART_MAT_NAMES(0, 1)(1:2) == 'AB') THEN
         IF (LEN_TRIM(OU4_PART_MAT_NAMES(0, 0)) == 0) THEN
            PRINT *, 'PASS: 2-D char array element substring r/w ok'
         ELSE
            PRINT *, 'FAIL: element clear wrong'
         ENDIF
      ELSE
         PRINT *, 'FAIL: element substring read wrong'
      ENDIF
      END
