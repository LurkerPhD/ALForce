C gap_external_func_char_literal_2 — module 文件生成 EXTERNAL 函数 DLAMCH
C 的 2 参数 fallback 声明；调用方文件 include 该头后以 1 实参调用 → BUILD_FAIL
C Source: benchmarks/MYSTRAN/Source/LK4/EIG_GIV_MGIV.f90
C   (USE MYSTRAN_LAPACK_EXT; ABSTOL = TWO*DLAMCH( 'S' ))
C Prod cycle: EIG_GIV_MGIV  Failure: BUILD_FAIL
C   'too few arguments to function f2c_r8 dlamch_(void*, void*)'
C
C 生产机制（跨文件交互）:
C   MYSTRAN_LAPACK_EXT.f90 内 SAFEMN = DLAMCH('S')（函数单独赋值，
C   CHARACTER 字面量实参）→ ForwardDeclPass 生成 2 参数 fallback 声明
C   f2c_r8 dlamch_(void*, void*) 写入 MYSTRAN_LAPACK_EXT.h。
C   EIG_GIV_MGIV.f90 USE MYSTRAN_LAPACK_EXT 并调用其中的过程
C   （如 DSBGVX_GIV_MGIV）→ 生成的 EIG_GIV_MGIV.cpp include 该 .h，
C   自身 ABSTOL = TWO*DLAMCH('S') 调用只生成 1 实参 f2c_arg("S")
C   → 1 实参对 2 参数声明 → g++ 编译错误。
C
C 本案例用两个文件复现同一代码生成路径：
C   decl.f（转换）— GAP_DECL_MOD 内 GAP_DECL_SUB 以字面量实参调用
C                       DLAMCH（单独赋值）→ 生成 2 参数 decl 的头
C   main.f  （转换）— USE GAP_DECL_MOD 并 CALL GAP_DECL_SUB（触发 include
C                       decl.h），再以表达式 2.0D0*DLAMCH('S') 调用 DLAMCH
C                       （1 实参）→ include 后编译失败
C stubs.f 提供 DLAMCH_ 符号供 Fortran 参考与 C++ 可执行文件链接。
C
C Fortran:   PASS (输出 GAP OK: X= 2.0E-300)
C alforce:   FAIL (main.cpp: 'too few arguments to dlamch_(void*, void*)' — C++ 构建失败)
      SUBROUTINE GAP_CALL_SUB(Y)
      USE GAP_DECL_MOD
      REAL*8 :: Y
      REAL*8 :: DLAMCH, X
      EXTERNAL :: DLAMCH
      CALL GAP_DECL_SUB(X)
      Y = 2.0D0 * DLAMCH( 'S' )
      RETURN
      END
