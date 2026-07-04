# 修复：子程序名与变量名重名导致 DATA 初始化丢失

## 问题描述

当 Fortran 变量的名字与另一个文件中定义的子程序名相同时，DeepF2C 生成器
在 `_emit_subroutine`、`_emit_program` 和 `_emit_function` 三个路径中，会
因为变量名匹配 `_known_subroutines` 而跳过 `data_map` 检查，直接将变量初
始化为 `{0}`，而非从 DATA 语句中获取正确的 Hollerith 值。

### 示例

```fortran
C mis/asdmap.f — 变量 CASE 有 DATA 初始化
      DATA CASE / 4HCASE /

C mis/case.f — 另一文件定义 SUBROUTINE CASE
      SUBROUTINE CASE
```

生成的 C++ 代码中：
- 修复前：`f2c_integer case_ = {0};`
- 修复后：`static f2c_integer case_ = f2c::hollerith<f2c_integer>("CASE");`

### 影响范围

- NASTRAN-95 中的 `mis/asdmap.f`：变量 `CASE` 和 `STEP`
  均与其它文件的子程序重名，导致 DATA 值 `4HCASE` 和 `4HSTEP` 丢失

## 修改文件

1. `src/codegen/generator.py`
   - `_emit_subroutine` (行 ~6740)：在 `_known_subroutines` 路径中添加
     `data_map` 检查
   - `_emit_program` (行 ~5398)：同上
   - `_emit_function` (行 ~8184)：同上

2. `tests/gap_variable_shadow_subroutine.f`：新增最小回归测试

## 修复逻辑

在三个 `_emit_*` 方法中，当变量名在 `_known_subroutines` 中且不作为
当前作用域的函数调用名出现时，仍然需要先检查 `data_map`。如果
`data_map` 中有该变量的 DATA 值，则使用 DATA 值初始化（加 `static`
关键字）；否则才使用 `{0}` 兜底。
