# 54: CONTAINS 子程序改为 C++ Lambda 生成

## 问题描述

原实现将 Fortran CONTAINS 子程序（内部过程）生成为独立的 `extern "C"` ABI 兼容函数，宿主变量（父过程局部变量）通过额外的 `void* _p_host_<name>` 参数传递。这导致：

- 代码冗余：生成大量额外的参数传递模板
- 可读性差：`void*` 转型代码随着宿主变量增多变得复杂
- 不符合 C++ 风格：Fortran 的内部过程天然具有闭包语义

## 修改方案

将 SUBROUTINE/FUNCTION 的 CONTAINS 子程序生成为 C++ Lambda（`[&]` 捕获），宿主变量自动通过捕获访问，无需显式参数传递。

### 关键决策

- **SUBROUTINE/FUNCTION CONTAINS** → Lambda（新行为）
- **MODULE CONTAINS** → 保留独立函数（不变），因为模块过程可从外部调用

### 生成效果对比

原生成（contains_sub_in_sub.f）:
```cpp
void FOO() {
    f2c_integer cc = {0};
    // ... body ...
    BAR(&_f2c_arg_1, &bb, &cc);  // &cc = _p_host_cc
}

void BAR(void* _p_a, void* _p_b, void* _p_host_cc) {
    f2c_integer& cc = *static_cast<f2c_integer*>(_p_host_cc);
    // ...
}
```

新生成:
```cpp
void FOO() {
    f2c_integer cc = {0};

    auto BAR = [&](void* _p_a, void* _p_b) -> void {
        f2c::fstring<5>& a = *static_cast<f2c::fstring<5>*>(_p_a);
        f2c_integer& b = *static_cast<f2c_integer*>(_p_b);
        // cc captured via [&]
        f2c::write(6), "bar:", a, b, cc;
        cc = 123;
        f2c::write(6), "bar:", a, b, cc;
    };
    // ... body ...
    BAR(&_f2c_arg_1, &bb);  // no &cc needed
}
```

## 文件变更

### `deepf2c/codegen/generator.py`

1. **新增方法 `_emit_contained_subprogram_as_lambda()`** — 生成 CONTAINS 子程序为 Lambda：
   - 保存/恢复父状态变量（`_char_vars`, `_tmp_counter`, `_emitted_vars` 等）
   - 只生成子程序自身参数（无宿主变量）
   - 支持 Subroutine 和 Function 类型
   - Function 类型使用 `-> return_type` 返回类型及 `_result_val`
   - 接收 `parent_vars` 参数避免宿主变量在 lambda 内重复声明

2. **修改 `_emit_subroutine()`** — 添加 `contained_subs` 参数，在局部变量声明后插入 lambda 定义

3. **修改 `_emit_function()`** — 同上，添加 `contained_subs` 参数

4. **修改 `_emit_unit()`** — 删除原来的 CONTAINS 子程序后置发射代码，改为将 `contained_subs` 传给父函数调用

5. **修改前向声明** — 仅保留 Module CONTAINS 子程序的前向声明，Subroutine/Function CONTAINS 不再需要

6. **修改 `_get_call_host_args()`** — 返回空列表（宿主变量已通过 `[&]` 捕获）

7. **修改头文件发射** — 仅在头文件中注册 Module CONTAINS 子程序

8. **删除 `_contained_parent_vars`** 预处理 — 不再需要计算宿主变量列表

9. **删除头文件中的 `_p_host_*` 参数** — 不再需要

## 影响

- **正向影响**：CONTAINS 子程序代码更简洁、更符合 C++ 风格
- **影响范围**：
  - `contains_sub_in_sub` — PASS ✓
  - `contains_sub_in_sub2` — PASS ✓
  - `contains_sub_in_if` — PASS ✓
  - `contains_sub_in_if_loc` — PASS ✓
  - `contains_conflict_name` — PASS ✓
- **回归测试**：全部 565 测试通过，无新 FAIL/DIFF
