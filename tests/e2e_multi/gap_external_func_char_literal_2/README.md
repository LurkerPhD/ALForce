# gap_external_func_char_literal_2 — EXTERNAL function + CHARACTER literal
# actual → fallback decl arg count inflated → C++ build fails.
#
# 文件关系:
# - decl.f    (转换)  MODULE GAP_DECL_MOD，子程序 GAP_DECL_SUB 以字面量
#                     'S' 单独赋值调用 EXTERNAL 函数 DLAMCH →
#                     生成 2 参数 fallback 声明 f2c_r8 dlamch_(void*, void*)。
# - main.f    (转换)  子程序 GAP_CALL_SUB USE GAP_DECL_MOD，以表达式
#                     2.0D0*DLAMCH('S') 调用 DLAMCH（仅 1 实参），
#                     include decl.h 后 1 实参对 2 参数声明 → 编译失败。
# - driver.f  (不转换) PROGRAM 入口，调用 GAP_CALL_SUB。
# - stubs.f   (不转换) 提供 DLAMCH_ 符号（native Fortran），供 Fortran 参考
#                      可执行文件与 C++ 可执行文件链接。
#
# 为什么需要多文件: 生产错误来自跨文件交互——MYSTRAN_LAPACK_EXT.f90 生成
# 2 参数 dlamch 声明，EIG_GIV_MGIV.f90 include 该头且以 1 实参调用。
# 单文件无法同时包含「声明生成方」与「1 实参调用方」。
# 为什么 decl.f 用单独赋值: 生产 MYSTRAN_LAPACK_EXT.f90 内
# SAFEMN = DLAMCH('S')（函数单独赋值）触发 decl 生成；表达式形态
# （2.0D0*DLAMCH('S')）不生成 decl（只生成 1 实参调用）。
