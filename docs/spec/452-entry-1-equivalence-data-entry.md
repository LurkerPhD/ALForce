# entry_1: EQUIVALENCE CHARACTER 数组别名类型 + DATA 初始化跨 ENTRY 传播

## 问题描述

测试案例 `entry_1.f` 包含:
1. `CHARACTER*4 A(28)` 和 `CHARACTER*8 B(14)` 通过 `EQUIVALENCE (A(1), B(1))` 共享内存
2. `CHARACTER*8 ERR` 通过 `DATA ERR / '(ERR)' /` 初始化
3. `ENTRY BUG1` 作为 BUG 的入口点

### 编译失败原因

#### 1. EQUIVALENCE 数组别名类型错误

`_emit_equivalence_refs` 中, CHARACTER 变量通过 `explicit_types` 使用 `_c_type("CHARACTER")` 映射, 返回 `"char"` 而非 `"f2c::fstring<N>"`. 标量别名已有 `var_char_len` 特殊处理, 但数组别名 (`alias_dims and base_dims`) 路径没有类似处理, 导致生成 `char* b = reinterpret_cast<char*>(a.data())`, 随后 `b[(l-1)] = err` 将 `f2c::fstring<8>` 赋给 `char` 类型不匹配.

#### 2. DATA 初始化未传播到 ENTRY 函数

`_emit_subroutine_entry` 中调用 `_emit_declaration(decl, unit=parent)` 时未传入 `data_map`, 导致 ENTRY 函数的变量声明无法获取父过程的 DATA 初始化值, `err` 被生成为 `f2c::fstring<8> err = {}`.

## 修改

### `src/codegen/generator.py`

1. 在 `_emit_equivalence_refs` 的"局部数组别名"路径 (`elif alias_dims and base_dims:`) 中, 添加 `var_char_len` 检查: 当 `c_type == "char"` 且变量有 CHARACTER 长度时, 使用 `f"f2c::fstring<{char_len}>"` 替代.

2. 在 `_emit_subroutine` 中构建 `data_map` 后, 保存到 `self._current_data_map`.

3. 在 `_emit_subroutine_entry` 中调用 `_emit_declaration` 时传入 `data_map=self._current_data_map`.
