! gap_char_array_init_single_quotes_variant — 判别变体
! 来源: 模块级 CHARACTER 数组构造器初始化 (混合 implied-DO + 字面量)。
! 代理修法(只把 HirLiteral 分支的 str(elem.value) 换成双引号渲染、不改
! _expand_const_implied_do)在 implied-DO 展开分支上仍会输出 Fortran 单引号
! 拼写 ({'A0', 'A0', ...}), 退化为 fstring(char) 的全空格条目, 本测试即失败。
! 根因修复(所有元素统一走 expr_to_str 权威渲染)使两条分支都输出 C++ 双引号
! 字符串字面量, 本测试通过。
!
! Fortran:   通过 (gfortran 编译并运行, exit 0, 输出 PASS)
! alforce:   修复前失败 (implied-DO 字符元素为单引号 multi-char 字面量)
      MODULE GAP_CHAR_ARR_VARIANT
      IMPLICIT NONE
      INTEGER :: I
      CHARACTER(2) :: TAG(6) = (/ ('A0', I=1,2), ('B0', I=1,2), 'C0', 'D0' /)
      END MODULE GAP_CHAR_ARR_VARIANT

      PROGRAM GAP_CHAR_ARRAY_INIT_SINGLE_QUOTES_VARIANT
      USE GAP_CHAR_ARR_VARIANT, ONLY : TAG
      IMPLICIT NONE
      INTEGER :: I
      LOGICAL :: OK
      CHARACTER(2) :: EXPECT
      OK = .TRUE.
      DO I = 1, 6
         IF (I <= 2) THEN
            EXPECT = 'A0'
         ELSEIF (I <= 4) THEN
            EXPECT = 'B0'
         ELSEIF (I == 5) THEN
            EXPECT = 'C0'
         ELSE
            EXPECT = 'D0'
         ENDIF
         IF (TAG(I)(1:2) /= EXPECT) OK = .FALSE.
      ENDDO
      IF (OK) THEN
         PRINT *, 'PASS: variant mixed constructor values'
      ELSE
         PRINT *, 'FAIL: variant wrong array value'
      ENDIF
      END PROGRAM GAP_CHAR_ARRAY_INIT_SINGLE_QUOTES_VARIANT
