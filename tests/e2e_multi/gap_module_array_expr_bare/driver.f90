! gap_module_array_expr_bare — native Fortran 入口（不转换），自检输出。
PROGRAM GAP_DRIVER
  IMPLICIT NONE
  INTEGER :: K
  DO K = 1, 3
    CALL GAP_S(K)
  ENDDO
END PROGRAM GAP_DRIVER
