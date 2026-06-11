# Fix: Add f2c_dcomplex arithmetic operators and CONJG dispatch

## 问题

`DOUBLE COMPLEX` 类型 (`f2c_dcomplex`) 缺少算术运算符重载，
导致 `offdia * dconjg(offdia)` 等表达式无法编译。同时 `CONJG`
内建函数被硬编码为 `f2c::conjg`（接受 `f2c_complex&`），
当实参为 `f2c_dcomplex` 时类型不匹配。

## 修复

1. `runtime/common.h` — 新增 `f2c_dcomplex` 全套算术运算符:
   `+`, `-`, `*`, `/` (dcomplex-dcomplex, dcomplex-double, double-dcomplex,
   dcomplex-int, int-dcomplex)
2. `codegen/generator.py` — 在 `_emit_function_call` 和 `_expr_str` 的
   `FunctionCall` 分支中，`CONJG` 遇到 `f2c_dcomplex` 类型实参时
   自动使用 `f2c::dconjg`
3. `codegen/generator.py` — 当实变量目标接收复数值表达式时自动提取 `.r`:
   检查目标变量类型和值表达式是否涉及 complex 引用

## 影响

- build fix: `compex2realdouble` (now DIFF — Fortran 使用未初始化局部变量)
