# 修复 CHARACTER 数组 DIMENSION+类型分离声明的问题

## 问题描述

`test/f90_assign_character_array_at_decl.f90` 中，Fortran 源代码将数组的 `DIMENSION` 和 `CHARACTER` 类型分两条语句声明：

```fortran
dimension BULKRC_rcard(BULKRC_rchara)
Character, save:: BULKRC_rcard*2='1'
```

生成的 C++ 代码错误地将变量类型推断为 `f2c_real`（隐式REAL类型），导致编译失败。问题根源在于代码生成器未能正确处理分离声明的类型合并。

## 根因分析

### 1. `_merge_declarations` 未能合并类型信息

在 `_emit_program` 中，声明语句会先经过 `_merge_declarations()` 合并。但合并逻辑中，当处理到第二条 CHARACTER 声明时，`var_type='CHARACTER'` 没有被传播到已合并的变量条目中——只检查了 `vi.get("var_type")`（变量级别类型），该值为空字符串，而语句级别的 `var_type='CHARACTER'` 未被合并。

**影响文件**: `deepf2c/codegen/generator.py`
- `_merge_declarations()`: 当后续声明有更具体的类型（如 CHARACTER）时，更新 `types[vname]` 和 `merged[vname]["var_type"]`

### 2. DIMENSION-only 声明过早发射

在 `_emit_declaration` 中，当处理 `var_type=''`（DIMENSION-only）的声明时，变量被标记为已发射（`_emitted_vars`），导致后续 CHARACTER 声明被跳过。

**影响文件**: `deepf2c/codegen/generator.py`
- `_emit_declaration()`: 对于 DIMENSION-only 声明（`not var_type and dims`），仅记录维度后跳过，让后续类型声明处理变量发射

### 3. `_collect_param_values` 未捕获 PARAMETER 值

`Integer, Parameter:: BULKRC_rchara = 10` 被解析器生成为 `var_type='INTEGER'`（而非 `'PARAMETER'`），导致 `_collect_param_values` 无法收集该常量值，维度解析 `BULKRC_rchara` 失败。

**影响文件**: `deepf2c/codegen/generator.py`
- `_collect_param_values()`: 同时检查 `var_type == "PARAMETER"` 和其他有 `initial_value` 的类型声明

### 4. CHARACTER 数组初始化缺少花括号

CHARACTER 数组 + 字符串初始化时，生成的 `="1"` 缺少花括号，导致 C++ 编译错误 "array must be initialized with a brace-enclosed initializer"。

**影响文件**: `deepf2c/codegen/generator.py`
- `_emit_declaration()`: 对 CHARACTER 数组使用花括号初始化 `={"1"}`，并对所有元素复制初始值

## 修改的文件

### `deepf2c/codegen/generator.py`

1. **`_merge_declarations()`** (line ~2936)：添加类型传播逻辑，当后续声明有更具体的类型（CHARACTER/INTEGER/REAL 等）时，更新已合并变量的 `var_type`

2. **`_collect_param_values()`** (line ~1336)：扩展参数值收集逻辑，同时检查 `var_type == "PARAMETER"` 和其他有 `initial_value` 的声明（如 `var_type='INTEGER'`）

3. **`_emit_declaration()`** (line ~8084)：添加 DIMENSION-only 声明跳过逻辑，仅记录维度不发射变量，避免 `_emitted_vars` 阻塞后续类型声明

4. **`_emit_declaration()`** (line ~8245)：新增 CHARACTER 数组+字符串初始化分支，使用花括号并复制初始化值到所有元素

5. **`_emit_declaration()`** (line ~8275)：将 CHARACTER 处理中的 `dims` 替换为 `char_dims`（优先使用当前声明维度，回退到 `_declared_dims`）

## 影响状态

- `f90_assign_character_array_at_decl`: ❌ C++编译失败 → ✅ PASS
- 无回归：`f90_assign_char_at_decl` 保持 PASS
