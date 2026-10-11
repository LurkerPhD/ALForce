C 顶层外部 LOGICAL FUNCTION SISNANX (连接名 sisnanx_)。模块 LA_XISNANX 里
C 有一个**同名**的子程序 (连接名 __la_xisnanx_MOD_sisnanx) —— 两个不同的符号。
C `EXTERNAL SISNANX` 的调用方要的是前者, 所以它必须 include 声明 sisnanx_ 的头,
C 哪怕它同时 `USE` 了 LA_XISNANX。
C
C 返回 .FALSE., 与模块内的同名者 (.TRUE.) 相区分 —— 打印出来的那个字母就是
C "调用落到了哪个定义者" 的判据。
      LOGICAL FUNCTION SISNANX( X )
      DOUBLE PRECISION X
      SISNANX = .FALSE.
      END
