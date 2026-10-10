C CODEGEN_CHECK
C 与模块过程**同名**的顶层外部函数 (连接名 sisnan_ vs
C __la_xisnan_MOD_sisnan) —— 它才是 include 错头的那一半。
      LOGICAL FUNCTION SISNAN( X )
      REAL               X
      SISNAN = X.NE.X
      END
