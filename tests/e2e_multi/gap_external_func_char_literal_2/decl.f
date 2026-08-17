C gap_external_func_char_literal_2 — 生成 2 参数 fallback 声明的 module 文件。
C GAP_DECL_SUB 以 CHARACTER 字面量实参单独赋值调用 EXTERNAL 函数 DLAMCH，
C 触发 ForwardDeclPass._count_call_args 为字面量实参加隐藏 CHARACTER
C 长度槽（n_args=2），生成 f2c_r8 dlamch_(void*, void*) 声明。
      MODULE GAP_DECL_MOD
      CONTAINS
      SUBROUTINE GAP_DECL_SUB(X)
      REAL*8 :: X
      REAL*8 :: DLAMCH
      EXTERNAL :: DLAMCH
      X = DLAMCH( 'S' )
      RETURN
      END SUBROUTINE GAP_DECL_SUB
      END MODULE GAP_DECL_MOD
