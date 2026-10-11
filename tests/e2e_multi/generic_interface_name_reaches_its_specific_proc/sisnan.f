C 与模块过程**同名**的顶层外部函数 (连接名 sisnan_ vs
C __la_xisnan_MOD_sisnan) —— 它就是"include 错头"的那一半: 调用方发射的是
C 模块 mangled 名, 必须 include 模块头, 而不是这个同名顶层过程的头。
      LOGICAL FUNCTION SISNAN( X )
      REAL               X
      SISNAN = X.NE.X
      END
