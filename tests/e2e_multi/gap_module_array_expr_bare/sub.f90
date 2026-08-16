! gap_module_array_expr_bare — converted unit 仅在 IF 条件比较中读取 USE 导入的
! module 数组元素（从未作为赋值右值出现），触发 bare name 而非
! F2C_ABI_MODULE 前缀引用 → BUILD_FAIL。
SUBROUTINE GAP_S(I)
  USE GAP_M, ONLY : ELMTYP
  IMPLICIT NONE
  INTEGER, INTENT(IN) :: I
  IF (ELMTYP(I) == 'BAR     ') THEN
    WRITE(*,*) 'MATCH'
  ENDIF
END SUBROUTINE GAP_S
