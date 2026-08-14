! gap_module_char_array_index — 驱动程序 (native Fortran, 不转换)。
PROGRAM GAP_DRIVER
  IMPLICIT NONE
  INTEGER :: K, N
  CHARACTER(LEN=8) :: C
  DO K = 1, 3
    CALL GAP_S(K, N, C)
    WRITE(*,*) N, C
  ENDDO
END PROGRAM GAP_DRIVER
