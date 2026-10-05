!     gap_char2d_substr_assign — consumer subroutine (see mod.f90 header).
!     Assigns a substring of one element of each 2-D character array from
!     the module, exactly like LOADE.f90 does:
!       OU4_PART_MAT_NAMES(I,1)(1:) = ' '
!       OU4_PART_VEC_NAMES(I,1)(1:) = ' '
!       OU4_PART_VEC_NAMES(I,2)(1:) = ' '
!     alforce emits `ou4_part_mat_names(i, 1).write_substr(...)` against a
!     flat extern C array -> compile error.
      SUBROUTINE GAP_SUB
      USE GAP_CHAR2D_MOD, ONLY: OU4_PART_MAT_NAMES, OU4_PART_VEC_NAMES
      IMPLICIT NONE
      INTEGER :: I
      DO I = 1, 33
         OU4_PART_MAT_NAMES(I,1)(1:) = ' '
         OU4_PART_VEC_NAMES(I,1)(1:) = ' '
         OU4_PART_VEC_NAMES(I,2)(1:) = ' '
      ENDDO
      IF (LEN_TRIM(OU4_PART_MAT_NAMES(1,1)) == 0) THEN
         PRINT *, 'PASS: 2-D char array substring assignment ok'
      ELSE
         PRINT *, 'FAIL: 2-D char array substring assignment wrong'
      ENDIF
      END
