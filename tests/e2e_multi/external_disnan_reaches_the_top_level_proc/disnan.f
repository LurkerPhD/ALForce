C 顶层外部 LOGICAL FUNCTION DISNAN (连接名 disnan_)。模块 LA_XISNAN 里有一个
C **同名**的子程序 (连接名 __la_xisnan_MOD_disnan) —— 两个不同的符号。
C `EXTERNAL DISNAN` 的调用方要的是前者, 所以它必须 include 声明 disnan_ 的头。
C
C 迁移自 tests/unit/test_name_may_have_several_definers.py (2026-10-11);
C 文本判据在
C tests/codegen_check_multi/external_name_gets_the_external_header。
      LOGICAL FUNCTION DISNAN( DIN )
      DOUBLE PRECISION   DIN
      DISNAN = DIN.NE.DIN
      END
