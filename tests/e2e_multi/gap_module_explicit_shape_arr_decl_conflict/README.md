# gap_module_explicit_shape_arr_decl_conflict

**来源:** `benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90` — 生产循环 stem `LINK1/LINK0.f90`，失败类型 `BUILD_FAIL`（`build_mystran/bisect_logs/068.log`）。

## 为什么需要多文件

单文件无法复现：冲突来自**两个头文件对同一 module 符号的两种类型声明**在同一翻译单元相遇。

- `mod.f90`（module 定义方）— 同时含：
  1. 派生类型变量 `ep`（`type(t1)`）— 使使用方头文件必须 `#include` 定义方头文件（struct 定义）；
  2. explicit-shape 数组 `isolid(6)`、`te(3,3)`。
- `sub.f90`（USE 方）— `use mod, only: ep, isolid, te`。
- `driver.f90` — PROGRAM 入口 + 自检输出。

## 失败机制

pipeline 转换 `mod.f90 + sub.f90` 后：

- `mod.h`（定义方，被 `sub.h` include）把 module 自身的 explicit-shape 数组声明为
  `extern f2c::arr<f2c_integer> F2C_ABI_MODULE(mod, isolid);`
- `sub.h`（USE 方，外部 module 视图）把 USE-imported explicit-shape 数组声明为裸 C 数组
  `extern f2c_integer F2C_ABI_MODULE(mod, isolid)[6];`

同一符号 `__mod_MOD_isolid` 在同一 TU（`sub.cpp`）里被声明成两种类型 →
g++ `conflicting declaration`，与生产 068.log 中 `__model_stuf_MOD_isolid` /
`__model_stuf_MOD_te` 的错误完全一致。

触发 include 的关键是派生类型变量：`sub.h` 的 `extern t1 F2C_ABI_MODULE(mod, ep)`
需要 `struct t1` 定义，因此 `_header_struct_includes` 把 `mod.h` include 进来，
两个声明才在同一 TU 相遇。

## 与已有案例的关系

- `gap_module_arr_decl_conflict` — ALLOCATABLE（deferred-shape）数组：`f2c::arr` vs
  `f2c::fortran_array`（067.log，已修复）。
- 本案例 — explicit-shape 数组：`f2c::arr`（定义方）vs 裸 C 数组 `[]`（USE 方）。
