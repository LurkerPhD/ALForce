C gap_integer_prefix_var_assign_variant.f -- 判别变体
C
C 代理修法（把 INTEGER 追加进 lexer 的 _NON_SPLIT_KEYWORDS 黑名单）只修
C 得了 INTEGER 前缀标识符；REALS 以另一个类型关键字 REAL 开头，代理修法
C 下仍会被 _find_keyword_split 拆成 REAL + S，把
C     REALS = 'Y'
C 误解析为声明 "REAL S = 'Y'"（与 gap_integer_prefix_var_assign 同类
C BUILD_FAIL）。根因修复（词法层不拆分连续字母数字串，关键字/名字消歧
C 由语法层回溯完成）对所有类型关键字前缀标识符通用，本变体必须 PASS。
      PROGRAM GAP_INTEGER_PREFIX_VAR_ASSIGN_VARIANT
      IMPLICIT NONE
      CHARACTER(1) :: REALS = 'X'
      REALS = 'Y'
      IF (REALS == 'Y') THEN
         PRINT *, 'RESULT: Y'
      ELSE
         PRINT *, 'RESULT: OTHER'
      ENDIF
      END
