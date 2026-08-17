# gap_module_array_explicit_shape

跨文件测试：转换后的 PROGRAM 把 USE 导入的、来自**跨文件模块**的 ALLOCATABLE
（deferred-shape）数组作为**整数组实际参数**传给显式形状（explicit-shape）dummy
时，deepf2c 把实参降低为 `&F2C_ABI_MODULE(mod, arr)`（**descriptor 地址**），
而 callee 期望的是**裸 data 指针** → callee 把内容写进 descriptor 前 8 字节
（data 指针 + offset 被两个 int32 覆盖）→ 后续读取数组元素解引用垃圾指针 →
**SIGSEGV（CRASHED）**。

## 触发机制（根因链）

1. PROGRAM 里**先读取** module 数组的**元素**（`I_A(1) = 0` 之前的 `I_A(I)` 读取、
   `I_A(I)` 循环读取）——HIR 把数组元素读取建模为 `HirFunctionCall('i_a')`。
2. `SymbolCollectorPass._annotate_unit_usage`（Phase 1）此时 **`module_use_pass`
   尚未运行**（Phase 2）→ `gs.get('i_a')` 返回 None → 在 unit scope **mint 一个
   `is_array=False` 的局部符号**，遮蔽了后续注册的 module 数组符号。
3. `CallABIClassifierPass` 用 `gs.get('i_a')`（unit scope 优先）→ 拿到 mint 的
   `is_array=False` 符号 → 把实参分类为 **`"scalar"`**。
4. `wrap_call_arg(abi="scalar")` → `CppAddrOf` → `&i_a`。而数组实参应走
   `abi="array"` + `is_descriptor_view` → `i_a.base()`（data 指针）。
5. 混合构建中 module 保持 native Fortran：`__mod_sparse_m_MOD_i_a` 是
   **gfortran 数组描述符**（`f2c::fortran_array`，40B header）。`FILL_MAT` 按
   data 指针写入 → 覆盖 descriptor 的 `data`（8B）+ `offset`（8B）→ 下一次
   `I_A(I)` 从被污染的 `data` 读取 → SIGSEGV。

对照：`I_KMSMn`（只作**赋值目标** `I_KMSMn(I) = ...`，HIR 建模为 HirArrayRef 写）
不触发 mint → 正确分类 `"array"` → `.base()`。这解释了真实产物中
`I_KLL/J_KLL/KLL/I_MLL/J_MLL/MLL/I_KMSMn → .base()` 而
`I_KMSM/J_KMSM/KMSM → &` 的现象。

## 文件关系

- `MOD_SPARSE_M.f90` — 定义 `MOD_SPARSE_M`，含 `INTEGER, ALLOCATABLE :: I_A(:)`、
  `J_A(:)`、`REAL(8), ALLOCATABLE :: A(:)`。在转换列表中（仅类型解析），
  混合构建中以原生 Fortran 编译（descriptor 符号）。
- `FILL_MAT.f90` — 原生 callee，显式形状 dummy（`I_C(NROWS+1)` 等，期望 data 指针）。
- `GAP_MODULE_ARRAY_EXP.f90` — 被转换单元：`USE MOD_SPARSE_M, ONLY : I_A, J_A, A`
  + 数组元素读取（mint 触发）+ `CALL FILL_MAT(..., I_A, J_A, A)` 整数组实参。
- `f2c_convert.txt` — `MOD_SPARSE_M.f90`（仅类型解析）+ `GAP_MODULE_ARRAY_EXP.f90`。

## 来源

`benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90`（edd 循环
CRASHED，EB-GUYAN-03-LANCZOS）：`CALL MATADD_SSS(... KMSM, NTERM_KMSM,
I_KMSM, J_KMSM, KMSM)` 中 `I_KMSM/J_KMSM/KMSM`（行 249 数组元素引用触发 mint）
生成 `&F2C_ABI_MODULE(sparse_matrices, i_kmsm)`，而 `I_KLL/J_KLL/KLL` 生成
`.base()`。MATADD_SSS 把 `NTERM_KMSM` 等写进 `__sparse_matrices_MOD_i_kmsm`
descriptor → `__sparse_matrices_MOD_i_kmsm.data` 变成 `0x0000000300000001` →
`I_KMSM(I)` 读取崩溃。

## 验证

- Fortran: `GAP_SELFCHECK_PASS`（exit 0）。
- deepf2c: 生成 `&F2C_ABI_MODULE(mod_sparse_m, i_a)`（descriptor 地址）→
  混合构建运行时 CRASHED（与 EB-GUYAN-03-LANCZOS 同型）。
