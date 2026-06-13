# fix: pointer_associate_bound — 修复数组段指针赋值 `parr => arr(lo:)` 无上界时上界解析

## 问题描述

`test/f90_pointer_associate.f` 中 `p => a(3:)` 的指针赋值生成错误的 C++ 代码。

```fortran
real, pointer :: p(:)
real, target  :: a(5)
p => a(3:)   ! p 指向 a 的第 3 到第 5 个元素
```

生成的 C++ 代码为：

```cpp
p.assign(&a[2], &a[2] + -1);
```

这导致 `p` 的 `size_` 被设为 -1（无效值），因为 `count = hi - lo + 1 = 1 - 3 + 1 = -1`（上界误设为 1）。

## 原因分析

`_emit_pointer_assignment()` 中处理 `ArrayRef` 的代码在 `arr(lo:)` 情形时，AST 的 `indices` 结构为：

```json
"indices": [[{"value": 3}, null]]
```

即 `idx0[1]` 为 `null`（无显式上界）。原代码执行：

```python
hi = idx0[1].get("value", 1) if isinstance(idx0[1], dict) else 1
```

由于 `None` 不是 `dict`，`hi` 被设为默认值 `1`，导致 `count = 1 - 3 + 1 = -1`。

## 修改方案

修改 `codegen/generator.py` 中 `_emit_pointer_assignment()` 的 `ArrayRef` 分支，当 `idx0[1]` 为 `None` 时，从 `_declared_dims` 中查询目标数组的声明上界：

```python
# 旧代码
hi = idx0[1].get("value", 1) if isinstance(idx0[1], dict) else 1

# 新代码
hi_node = idx0[1]
if isinstance(hi_node, dict):
    hi = hi_node.get("value", 1)
else:
    # No explicit upper bound (e.g., a(lo:)) — use declared upper bound
    val_dims = self._get_var_dim(val_name)
    if val_dims and len(val_dims) >= 1:
        d0 = val_dims[0]
        if isinstance(d0, list):
            if len(d0) >= 2:
                hi = int(d0[1])  # [lo, hi] format
            elif len(d0) == 1:
                hi = int(d0[0])  # [size] format — upper bound = size
            else:
                hi = int(lo)
        else:
            hi = int(lo)
    else:
        hi = int(lo)
```

对于 `real, target :: a(5)`，维度存储为 `[[5]]`，表示大小为 5（默认下界 1），因此 `hi = 5`，`count = 5 - 3 + 1 = 3`，生成正确的代码：

```cpp
p.assign(&a[2], &a[2] + 3);
```

## 变更文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/codegen/generator.py` | Bug fix: 修复 `arr(lo:)` 无显式上界时上界误设为 1 的问题 |

## 测试结果

```
python3 run.py --int8 --real8 --clean f90_pointer_associate --run diff --compare-mode live --fc ifort
Phase 5: Run & compare (1 tests)
    [1/1] PASS f90_pointer_associate
```

同时验证了已有指针相关测试（`f90_pointer_nullify`、`f90_pointer_allocate`、`f90_pointer_deallocate`、`f90_pointer_slice`、`pointer_target`）均不受影响。

```
python3 run.py --int8 --real8 --clean f90_pointer_nullify f90_pointer_allocate f90_pointer_deallocate f90_pointer_slice pointer_target --run diff --fc ifort
All 5 tests PASS
```
