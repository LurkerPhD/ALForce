! gap_module_array_expr_bare — converted module 的数组变量，在 using unit 中
! 仅作为表达式操作数（IF 条件比较）被读取、从未作为赋值右值出现时，lowering
! 生成 bare name 而非 F2C_ABI_MODULE 前缀引用 → BUILD_FAIL。
!
! 来源: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03 (ELMTYP 字符数组) +
!       benchmarks/MYSTRAN/Source/LK9/L92/OFP3_STRE_NO_PCOMP.f90
!       IF (ETYPE(J) == ELMTYP(I)) THEN   ← ELMTYP(I) 只在比较中被读取
! Prod cycle: OFP3_STRE_NO_PCOMP  Failure: BUILD_FAIL
!   OFP3_STRE_NO_PCOMP.cpp:171:61: error: 'elmtyp' was not declared in this scope
!   （同时生成的 extern 声明是 F2C_ABI_MODULE(model_stuf, elmtyp)[...]，与
!     bare name `elmtyp(i)` 不匹配）
!
! Root cause: 批量转换（module 与 using unit 都在转换列表）时，module 的数组
! 变量进入 global_symbols 并标记 is_array=True。using unit 里 `ELMTYP(I)` 被
! 解析为 HirFunctionCall，lowering 的 `_lower_function_call` 命中
! `if sym and sym.is_array` 走 `_lower_array_as_call`，发出 bare name `elmtyp(i)`
! 而非 F2C_ABI_MODULE 前缀引用。数组变量一旦在 using unit 中被赋值（作为赋值
! 右值），其 global_symbols 条目会被清空（is_array=False），从而走 external-
! module 数组路径并正确发出 F2C_ABI_MODULE 前缀引用 —— 这解释了同一 USE 语句里
! NUM_SEi(I)（被赋值）正确、ELMTYP(I)（仅被读取）错误。
!
! Fortran:   PASS（打印 MATCH）
! deepf2c:   FAIL（build: 'elmtyp' not declared in this scope）
MODULE GAP_M
  IMPLICIT NONE
  CHARACTER(LEN=8) :: ELMTYP(3) = (/'BAR     ','BEAM    ','BUSH    '/)
END MODULE GAP_M
