# fix: pointer_target — 修复数组段指针赋值 `parr => arr(2:4)`

## 问题描述

`test/pointer_target.f90` 中的数组段指针赋值 `parr => arr(2:4)` 生成错误的 C++ 代码：

```fortran
real, pointer :: parr(:)
parr => arr(2:4)
write(6, '(3f5.1)') parr
```

生成的 C++ 代码为：

```cpp
parr.assign(1, arr[1]);
```

这导致 `parr` 只包含了1个元素（`arr[1]`），且 `data_` 指针为 `nullptr`，输出缺失两行：

```
  20.0 30.0 40.0    ← 丢失
F                     ← 丢失（associated 检查）
```

## 原因分析

`_emit_pointer_assignment()` 中处理 `ArrayRef` 的代码（`generator.py` 约 7043-7058 行）错误地假设 `indices` 是一个扁平列表。对于 `arr(2:4)`，AST 的 `indices` 结构为：

```json
"indices": [[{"value": 2, ...}, {"value": 4, ...}]]
```

即 `indices` 是一个包含一个子列表的列表（表示1维范围）。原代码检查 `len(indices) >= 2`（期望 `[{lo}, {hi}]`），但实际 `len(indices) == 1`，所以落入 `len(indices) == 1` 分支，将 `indices[0]` 视为单个元素引用而非范围。

## 修改方案

修改 `codegen/generator.py` 中的 `_emit_pointer_assignment()` 的 `ArrayRef` 分支，检查 `indices[0]` 是否为列表（表示范围）：

```python
# 旧代码
if indices and len(indices) >= 2:    # 永远不成立
    lo = indices[0].get("value", 1)
    hi = indices[1].get("value", 1)
    ...
elif indices and len(indices) == 1:  # 错误地进入此分支
    lo = indices[0].get("value", 1)
    ...

# 新代码
if indices and len(indices) >= 1:
    idx0 = indices[0]
    if isinstance(idx0, list) and len(idx0) >= 2:
        # arr(lo:hi) - 数组段
        lo = idx0[0].get("value", 1)
        hi = idx0[1].get("value", 1)
        offset = int(lo) - 1
        count = int(hi) - int(lo) + 1
        self._emit(f"{tgt_name}.assign(&{val_name}[{offset}], &{val_name}[{offset}] + {count});")
    elif isinstance(idx0, dict):
        # arr(i) - 单个元素
        lo = idx0.get("value", 1)
        offset = int(lo) - 1
        self._emit(f"{tgt_name}.assign(1, {val_name}[{offset}]);")
```

## 变更文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/codegen/generator.py` | Bug fix: 修复 `ArrayRef` 索引结构判断逻辑 |

## 测试结果

```
python3 run.py --int8 --real8 --clean pointer_target --run diff --fc ifort

Phase 4: Run & compare (1 tests)
    [1/1] PASS pointer_target
```

同时验证了已有指针相关测试（`f90_pointer_associate`、`f90_pointer_nullify`、`f90_pointer_allocate`、`f90_pointer_deallocate`、`f90_pointer_slice`）和常规测试（`add_reals`、`array_ops`、`do_enddo`）均不受影响。
