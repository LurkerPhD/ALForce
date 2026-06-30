# 修复 ENTRY 共享数组被错误包裹 F2C_ABI_PROC 的问题

## 问题描述

NASTRAN 文件 `mis/sdr1a.f` 包含两个子程序入口：`SDR1A` 和 `SDR1D`（通过 `ENTRY` 声明），它们共享局部数组 `MCB(7)`。当 `CALL RDTRL(MCB)` 被转换时，`MCB` 被错误地包裹了 `F2C_ABI_PROC(MCB)`，展开为 `mcb_`，导致编译错误：

```
sdr1a.cpp:144:62: error: 'mcb_' was not declared in this scope
    F2C_ABI_PROC(rdtrl)(reinterpret_cast<void*>(F2C_ABI_PROC(mcb)));
```

### 根因分析

1. 对于包含 `ENTRY` 声明的 Fortran 子程序，DeepF2C 将共享局部变量提升为文件作用域的 `static f2c::arr<T>`，函数体内通过 `auto& mcb = _f2c_shared_*_mcb;` 引用
2. 由于 `MCB(2)` 在解析时被识别为 `FunctionCall`（解析器在声明解析前不知道 `MCB` 是数组），`mcb` 被加入 `_current_func_call_names`
3. 生成器在 `_emit_call` 的回调检测逻辑中检查 `mcb`：它在 `_current_func_call_names` 中，但因为是 `auto&` 引用而未注册到 `_local_var_types` 或 `_emitted_vars`，导致误判为函数指针回调，加上了 `F2C_ABI_PROC`

## 修改内容

### `src/codegen/generator.py`

在 `_emit_function` 和 `_emit_entry` 等函数中，所有 `auto& vn = _f2c_shared_*_vn;` 和 `auto& vn = _f2c_save_*_vn;` 的 emit 位置后，添加 `self._emitted_vars.add(vn)`，确保变量名注册到已发射集合，防止回调检测逻辑误判。

涉及 5 处修改：
- `_emit_function` 中的 entry_save_names 和 entry_shared_locals 发射
- `_emit_entry` (contained subroutine) 中的 entry_shared_locals 发射
- `_emit_entry_body` 中的 parent_save_names 和 entry_shared_locals 发射
- `_emit_func_entry_body` 中的 entry_save_names 和 entry_shared_locals 发射

## 验收

- 新增 `tests/gap_sdr1a_rdtrl.f` 最小案例，gfortran 输出 `50`
- C++ 转换后编译运行输出也为 `50`
- NASTRAN `mis/sdr1a` C++ 构建 + 基准测试通过（132/132 PASS）
- 全量回归（i4 + i8）：731/731 PASS, 0 FAIL, 0 DIFF
