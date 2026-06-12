# EQUIVALENCE 语句支持 — COMMON数组与局部数组完全等价

## 问题描述

在 Fortran 中，`EQUIVALENCE` 语句可以让数组与另一个数组共享同一段内存。当 COMMON 块中的数组（如 `nums(4)`）与局部 DIMENSION 数组（如 `numse(4)`）等价时（`equivalence(nums, numse)`），生成的 C++ 代码存在两个问题：

1. **标量引用错误**：代码生成器将 `numse` 映射为 `nums[0]` 的标量引用（`f2c_integer& numse = nums[(1 - 1)]`），而实际上 `numse` 是一个包含 4 个元素的数组
2. **语句函数误判**：由于 `numse` 的维度信息未注册到 `_declared_dims`，导致 `numse(i) = 10 + i` 被误判为 Fortran 语句函数定义（statement function），生成了 lambda 而不是数组元素赋值

## 修复思路

### 修改 1: `_emit_equivalence_refs` — 识别全数组等价别名

在 `codegen/generator.py` 的 `_emit_equivalence_refs` 方法中，当 COMMON 基变量存在数组维度别名时 (`alias_dims` 非空且默认索引为 `[1]`)，生成 `common_arr<T, N>&` 引用而非标量引用。

```python
# 原代码（错误）
f2c_integer& numse = nums[(1 - 1)];

# 新代码（正确）
f2c::common_arr<f2c_integer, 4>& numse = nums;
```

同时将别名数组的维度注册到 `_declared_dims`，以支持后续的数组访问和输出。

### 修改 2: 维度信息扫描 — 包含裸 DIMENSION 声明

在 `_emit_equivalence_refs` 和 `_emit_program` 的 `body_dims` 扫描中，去掉了对 `var_type == ""`（即裸 DIMENSION 语句）的跳过：

- `if vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA", ""):` → `if vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA"):`
- `stmt.get("var_type") not in ("COMMON", "PARAMETER", "")` → `stmt.get("var_type") not in ("COMMON", "PARAMETER")`

这样裸 `DIMENSION numse(4)` 声明中的维度信息能被正确收集到。

## 涉及文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 在 `_emit_equivalence_refs` 中添加 COMMON 数组全别名处理；放宽维度扫描过滤条件 |

## 影响状态

- `test/common_equivalence_1.f` — ✅ PASS（原 DIFF）
- 其他 EQUIVALENCE + COMMON 测试（common_equivalence_2~5, common_equivalence_simple_3~6）可能也受益于该修复，但未逐个验证
