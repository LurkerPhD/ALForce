# gap_module_array_whole_arg

跨文件测试：转换后的子程序把 USE 导入的、来自**跨文件模块**的 ALLOCATABLE
（deferred-shape）数组作为**整数组实际参数**传给另一个子程序时，alforce 把实参降低为
`.data()`（`CppDataRef`），但使用方单元对该数组的 `extern` 声明是
`f2c::fortran_array<T,N>`（原生 Fortran 描述符视图，只有 `base()`、没有 `data()`），
g++ 报 `error: expression cannot be used as a function`。

## 触发机制

- `mod.f90` 在 `f2c_convert.txt` 中列出 → 流水线把 `gap_arr_mod` 当作已转换模块，
  `_record_module_var` 把 `IV` 以 `is_array=True` 注册进全局符号表 →
  `CallABIClassifierPass` 把整数组实参分类为 `"array"` → lowering 发射 `.data()`。
- 但混合构建里 `mod.f90` 仍以原生 Fortran 编译，其链接符号是数组描述符，
  使用方单元（`sub.f90`）的 `extern` 声明因 `is_assumed_shape and module_name`
  被发射为 `f2c::fortran_array`（描述符）而非 `f2c::arr`。
- 两个路径对同一符号用了不同视图类型 → `.data()` 在描述符上不存在 → 编译失败。

## 文件关系

- `mod.f90` — 定义 `gap_arr_mod`，含 `INTEGER, ALLOCATABLE :: IV(:)`。在转换列表中
  （供类型解析），但混合构建中以原生 Fortran 编译。
- `sub.f90` — 被转换单元：`CALL SUM_ARR(IV, N)`（整数组实参）触发 bug。
- `driver.f90` — 原生入口，`ALLOCATE` + 调用 `FILL_ARRAYS`。
- `f2c_convert.txt` — `mod.f90` + `sub.f90` 都列出；`mod.f90` 仅用于类型解析，
  实际以原生编译。

## 来源

`benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90`：
`USE SPARSE_MATRICES, ONLY : I_KLL, J_KLL, SYM_KLL, ...`，
`CALL MATADD_SSS_NTERM (NDOFL, 'KLL', NTERM_KLL, I_KLL, J_KLL, SYM_KLL, ...)`。
生产循环失败：BUILD_FAIL（`error: expression cannot be used as a function`）。
