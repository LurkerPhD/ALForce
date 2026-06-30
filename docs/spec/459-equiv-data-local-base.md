# 修复: 局部 EQUIVALENCE 的基变量带 DATA 初始化时未声明

## 问题描述

当 Fortran 代码中存在局部变量的 `EQUIVALENCE`（不涉及 COMMON 块），且基变量带有 `DATA` 初始化时，生成的 C++ 代码缺少该基变量的声明。

例如：

```fortran
EQUIVALENCE (ZERO, IZERO)
DATA ZERO / 0.0 /
```

生成的 C++ 代码：
```cpp
// EQUIVALENCE aliases
f2c_integer& izero = *reinterpret_cast<f2c_integer*>(&zero);
```

但 `zero` 变量从未被声明，导致编译错误：`'zero' was not declared in this scope`。

## 根因

`_collect_stmt_names` 在处理 `Equivalence` 和 `DataStmt` 节点时不会提取变量名。因此 `zero` 不会出现在隐式变量集合 `implicit` 中。同时，`zero` 没有被显式声明（它是隐式类型 REAL），且其名字出现在 `EQUIVALENCE` 语句中，在 `_emit_entry_shared_locals` 中被 `equiv_names` 过滤掉。

结果：`zero` 既不在隐式变量中，也没有显式声明，完全被遗漏。

## 修复方案

在 `_emit_subroutine` 和 `_emit_body_directives` 中的隐式变量声明循环之后，添加对 EQUIVALENCE 基变量的处理：

遍历 `equiv_map` 的所有条目，检查基变量（`_bname`）：
- 不是 COMMON 变量
- 尚未被声明（不在 `self._emitted_vars` 中）
- 在 `data_map` 中有对应的 DATA 初始化值

如果满足条件，生成对应的声明语句，并将 DATA 初始值合并到声明中。

## 修改文件

- `src/codegen/generator.py`:
  - `_emit_subroutine` 方法：在隐式声明循环后（约第 6472 行），_emit_equivalence_refs 之前添加 EQUIVALENCE 基变量声明逻辑
  - `_emit_body_directives` 方法：同样的位置添加相同逻辑

## 测试用例

新增 `tests/equiv_data_local.f` 测试用例，覆盖此场景：
- 局部 `EQUIVALENCE (ZERO, IZERO)`
- `DATA ZERO / 0.0 /`
- 通过 `IZERO` 写入数据并输出
