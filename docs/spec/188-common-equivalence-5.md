# Fix: `common_equivalence_5` — EQUIVALENCE with COMMON Variable Without Indices

## 问题描述

`test/common_equivalence_5.f` 中，子程序 `sub1` 声明了：

```
integer data(4)
dimension inside(2)
common /scr/ inside
equivalence(data, inside)
```

`inside` 是 COMMON 块变量，`data` 通过 EQUIVALENCE 与 `inside` 共享存储。
`data` (4 个整数) 比 `inside` (2 个整数) 大，多出的元素超出 COMMON 块范围。

C++ 生成的代码将 `data` 声明为独立局部变量，与 `inside` 内存不共享，
导致赋值 `data(i)=20+i` 后，读取 `inside` 仍为 0（COMMON 块零初始化）。

## 根因分析

有三个独立问题：

1. **词法分析器拆分 `inside` 为 `IN` + `side`** (已在 #188 中修复)
   - `IN` 是 `SOFT_KEYWORDS` 中的关键字，`_find_keyword_split()` 将其与后续 `side` 拆分。
   - 修复：在 `_find_keyword_split()` 中跳过 `SOFT_KEYWORDS`，不将它们视为可拆分的关键字前缀。

2. **EQUIVALENCE 组中 COMMON 变量检测缺失 `indices`**
   - `_collect_equivalence_info()` 要求变量有非空 `indices` 才检查 COMMON 归属。
   - `equivalence(data, inside)` 中两个变量均无下标（`indices=[]`），跳过 COMMON 检测。
   - 修复：移除 `indices` 要求，即使无下标也检查 COMMON 归属；未显式下标时默认 `[1]`。

3. **COMMON 数组别名大小不同时类型不兼容**
   - `_emit_equivalence_refs()` 尝试将 `data(4)` 引用为 `common_arr<f2c_integer, 4>& data = inside;`
   - 但 `inside` 是 `common_arr<f2c_integer, 2>`，类型参数 N 不同，编译失败。
   - 修复：当别名大小与 COMMON 基变量不同时，使用 `reinterpret_cast` 从 COMMON 原始缓冲区获取指针：
     ```cpp
     f2c_integer* data = reinterpret_cast<f2c_integer*>(scr_ + 0);
     ```
   - 为此，`_emit_common_refs()` 将 COMMON 变量的偏移量保存到 `self._common_var_offsets` / `self._common_var_to_block`，供 `_emit_equivalence_refs()` 使用。

## 修改文件

- `deepf2c/lexer/lexer.py`: `_find_keyword_split()` 跳过 `SOFT_KEYWORDS`
- `deepf2c/codegen/generator.py`:
  - `_emit_common_refs()`: 保存 `var_offsets`/`var_to_block`/`var_types` 到实例变量
  - `_collect_equivalence_info()`: 无 `indices` 也检查 COMMON 归属
  - `_emit_equivalence_refs()`: 别名与 COMMON 基变量大小不同时，使用 `reinterpret_cast` 从 COMMON 缓冲区获取指针

## 影响范围

- 受影响的测试：`common_equivalence_5`（从 DIFF 转为 PASS）
- 回归检查：`common_equivalence_{1,2,3,4}`, `common_equivalence_simple_{1,2}` 仍为 PASS
- 6 个相关算例均通过验证

## 状态

- [x] `common_equivalence_5` PASS
- [x] 回归测试通过
