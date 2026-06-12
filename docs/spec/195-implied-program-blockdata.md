# 修复 implied_program 被误跳过的问题

## 问题

当 Fortran 文件包含隐式主程序（没有 `PROGRAM` 语句）时，解析器会创建一个名为 `implied_program` 的 `Program` 节点。此前代码生成器的 `_emit_unit()` 方法无条件跳过了所有名为 `implied_program` 的单元（`if unit_type == "Program" and name == "implied_program": return`），导致：

1. **`blockdata_named.f`** — BLOCK DATA + 隐式主程序（EXTERNAL + COMMON + WRITE），主程序代码完全丢失，只有 BLOCK DATA 初始化被生成
2. **`blockdata_unnamed.f`** — 同上，含未命名 BLOCK DATA
3. **`cycle_exit.f`**、**`data_16.f`**、**`implied_program.f`**、**`implied_trailing_program.f`** — 使用隐式主程序的文件
4. **`len_trim.f`** — 使用隐式主程序的文件，管道转换阶段即失败

所有使用隐式主程序（无 `PROGRAM` 语句）的测试因此都受到影响。

## 修复方案

### `deepf2c/codegen/generator.py`

第 1647 行：将无条件跳过改为仅当 `implied_program` 的 `body` 为空时才跳过：

```python
# before:
if unit_type == "Program" and name == "implied_program":
    return

# after:
if unit_type == "Program" and name == "implied_program":
    body = unit.get("body", [])
    if not body:
        return
```

### 相关文件

- `deepf2c/codegen/generator.py` — 仅此一处修改

### 影响

| 测试 | 修改前 | 修改后 |
|------|--------|--------|
| `test/blockdata_named.f` | ❌ C++编译失败 | ✅ PASS |
| `test/blockdata_unnamed.f` | ❌ C++编译失败 | ✅ PASS |
| `test/cycle_exit.f` | ❌ C++编译失败 | ✅ PASS |
| `test/data_16.f` | ❌ C++编译失败 | ✅ PASS |
| `test/implied_program.f` | ❌ C++编译失败 | ✅ PASS |
| `test/implied_trailing_program.f` | ❌ C++编译失败 | ✅ PASS |
| `test/len_trim.f` | ❌ convert失败 | ✅ PASS |
