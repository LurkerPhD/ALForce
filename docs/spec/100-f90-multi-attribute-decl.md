# F90 多重属性声明解析与生成 (f90_multi_attribute)

## 问题描述

`test/f90_multi_attribute.f90` 使用了 F90 语法将多个属性写在同一个类型声明行中：

```fortran
integer,save :: num          ! 类型 INTEGER + SAVE 属性
integer, dimension(3) :: num  ! 类型 INTEGER + DIMENSION 属性
```

**现象**：
- SAVE 属性完全丢失，变量被生成为普通局部变量而非 `static`
- DIMENSION 属性的维度值被生成为 Literal dict 字符串而非整数

## 修复方案

涉及三处修改：

### 1. 解析器 (parser.py) — 捕获 SAVE 属性

`parse_declaration()` 中循环处理 `,` 后的属性列表时，已有 `ALLOCATABLE`、`OPTIONAL` 等捕获逻辑，但缺少 `SAVE`。添加：

```python
elif attr_upper == "SAVE":
    captured_attrs.append(attr_upper)
```

### 2. 代码生成器 — 合并声明时传播维度 (generator.py)

`_merge_declarations()` 中遍历变量时只检查 `vi.get("dimension", [])`，但 DIMENSION 属性将维度存储在 `stmt.get("dimension", [])` 的声明级别。当变量级别维度为空时，回退读取声明级别维度：

```python
dims = vi.get("dimension", [])
if not dims:
    stmt_dims = stmt.get("dimension", [])
    if stmt_dims:
        dims = stmt_dims
```

### 3. 代码生成器 — 从 attributes 列表收集 SAVE 变量名 (generator.py)

原有代码只检查 `stmt.get("var_type") == "SAVE"`。对于 `integer,save :: num`，`var_type` 是 "INTEGER" 而非 "SAVE"。修改为同时检查 `attributes` 列表：

```python
if stmt.get("var_type") == "SAVE" or "SAVE" in [a.upper() for a in stmt.get("attributes", [])]:
```

### 4. 代码生成器 — 维度值 Literal dict 解析 (generator.py)

在 `_emit_declaration()` 中遍历维度时，`d[0]` 可能是 `{"__type__": "Literal", "value": 3}` 的 dict 而非 int。添加提取逻辑：

```python
if isinstance(val, dict) and val.get("__type__") == "Literal":
    val = val.get("value", 0)
```

同时修改 `_resolve_dim_bound()` 使其也能处理 Literal dict 输入。

## 影响范围

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | +1 行（添加 SAVE 到属性捕获） |
| `deepf2c/codegen/generator.py` | ~25 行（维度传播 + save_names 收集 + Literal dict 提取） |

## 测试结果

```
Phase 1: Convert  → ✓
Phase 2: Configure → ✓
Phase 3: Build C++ → ✓
Phase 4: Compare   → PASS
```
