# 458 — 注册 ENTRY 数组参数的类型到 `_local_var_types`

## 问题描述

当一个包含 `ENTRY` 的子程序/函数中，`ENTRY` 入口的数组参数被传递给另一个被调用子程序时，第二次调用（以及之后的所有调用）会将这个数组参数错误地包装为 `F2C_ABI_PROC(arr)` 而不是 `&arr`，导致编译错误。

### 触发条件

1. 一个主入口（如 `SHCSGD`）包含一个 `ENTRY`（如 `SHCSGS`）
2. `ENTRY` 有数组参数（如 `REAL TUBS(9)`）
3. `ENTRY` 体内**两次或多次**调用同一个子程序（如 `GMMATS`），并将数组参数传递给它
4. 第一次调用：`CALL GMMATS(TUBS, ...)` → 正确生成 `&tubs`
5. 第二次调用：`CALL GMMATS(TUBS, ...)` → 错误生成 `reinterpret_cast<void*>(F2C_ABI_PROC(tubs))`

### 根因

在 `_emit_subroutine_entry` 中，`ENTRY` 数组参数通过 `cast_lines` 生成了正确的 `f2c::arr<T>` 包装代码（如 `f2c::arr<f2c_real> tubs(...)`），但**没有在 `_local_var_types` 中注册**该变量的类型。

当 `_emit_call` 处理已知子程序的参数时（第二次调用，`gmmats` 已进入 `_known_subroutines`），在 `_emit_call` 第 10413 行的回调检测中：

```python
if arg_name in self._current_func_call_names 
   and arg_name not in self._emitted_vars 
   and arg_name not in self._local_var_types:
```

由于 `tubs` 不在 `_local_var_types` 中，三个条件全部为真，代码错误地将 `tubs` 当作函数回调，生成 `reinterpret_cast<void*>(F2C_ABI_PROC(tubs))`。

而在第一次调用时，`gmmats` 走的是**未知子程序路径**（第 10289-10386 行），该路径没有回调检测逻辑，直接回退到 `else` 分支生成 `&tubs`，所以第一次调用是正确的。

## 修复

在 `src/codegen/generator.py` 的 `_emit_subroutine_entry` 中，在设置 `ENTRY` 数组参数后添加类型注册：

```python
self._local_var_types[pname_low] = ptype
```

这样当已知子程序路径处理参数时，`tubs` 在 `_local_var_types` 中，回调检测条件 `arg_name not in self._local_var_types` 为假，代码不会进入回调分支，而是走到正常的数组参数处理逻辑。

## 影响文件

- `src/codegen/generator.py` — 在 `_emit_subroutine_entry` 中为数组参数添加 `_local_var_types` 注册
- `tests/gap_entry_array_param.f` — 新增最小测试案例
- `tests/gap_entry_array_param_gfortran.txt` — gfortran 参考输出
- `tests/gap_entry_array_param_ifort.txt` — ifort 参考输出

## 验证

- NASTRAN-95 `mis/shcsgd`: C++ 构建通过，全部 132 个基准测试 PASS
- 回归测试（I4）：731/731 PASS, 0 FAIL, 0 DIFF
- 回归测试（I8）：731/731 PASS, 0 FAIL, 0 DIFF
