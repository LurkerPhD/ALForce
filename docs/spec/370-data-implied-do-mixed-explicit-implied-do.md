# fix: data_implied_do — DATA语句混合显式元素与隐含DO的代码生成修复

## 问题描述

`test/data_implied_do.f` 的第二个 DATA 语句包含混合的显式数组元素引用和隐含DO循环：

```fortran
data nums2(1), nums2(2), (nums2(i), i=3,4), nums2(5)
     &       /1, 2, 3, 4, 5/
```

解析阶段正确识别了 4 个 target（2 个显式 ArrayRef + 1 个 ImpliedDo + 1 个显式 ArrayRef）和 5 个 value。但代码生成阶段 `_emit_data()` 在 `has_implied` 分支中，遍历 targets 时遇到非 `ImpliedDo` 类型的 target 直接 `continue` 跳过，导致显式元素赋值丢失：

```cpp
// 错误生成的代码：只保留了隐含DO部分
{
    f2c_integer _di_i = 3;
    { f2c_integer i = _di_i; nums2[(i - 1)] = 1; }  // 值应为3，但值1被错误分配给隐含DO
    _di_i += 1;
    { f2c_integer i = _di_i; nums2[(i - 1)] = 2; }  // 值应为4，但值2被错误分配给隐含DO
}
```

输出差异：
```
Fortran:  1  2  3  4  5
C++:      0  0  1  2  0
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_emit_data()` 方法中，修改 `has_implied` 分支的混排处理逻辑：

**修改前**：混排分支中，非 `ImpliedDo` 类型的 target 被 `continue` 跳过，其对应的 value 也被跳过。

**修改后**：混排分支中，对每个 target 判断类型：
- 若为 `ImpliedDo`：按原有逻辑计算出 value 数量并调用 `_emit_data_single_implied_do()`
- 否则（`ArrayRef`、`Identifier` 等）：消耗 1 个 value，直接生成赋值语句

```python
# 原代码（问题代码）
for tgt in targets:
    if tgt.get("__type__", "") != "ImpliedDo":
        continue  # ← 显式元素被丢弃
    n_vals = self._implied_do_value_count(tgt)
    chunk = values[val_offset:val_offset + n_vals]
    self._emit_data_single_implied_do(tgt, chunk)
    val_offset += n_vals

# 修改后
for tgt in targets:
    tt = tgt.get("__type__", "") if isinstance(tgt, dict) else ""
    if tt == "ImpliedDo":
        n_vals = self._implied_do_value_count(tgt)
        chunk = values[val_offset:val_offset + n_vals]
        self._emit_data_single_implied_do(tgt, chunk)
        val_offset += n_vals
    else:
        # 显式元素消耗1个value
        if val_offset < len(values):
            self._emit(f"{self._expr_str(tgt)} = {self._expr_str(values[val_offset])};")
            val_offset += 1
```

同时将单 target 的 ImpliedDo 判断从 `len(targets) == 1` 收紧为 `len(targets) == 1 and targets[0].get("__type__", "") == "ImpliedDo"`，避免混排误入单 target 分支。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | `_emit_data()` 混排分支：非 ImpliedDo target 生成显式赋值而不是跳过 |

## 测试结果

```
$ python3 run.py data_implied_do --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS data_implied_do

Overall PASS
```

已 PASS 的 `data_08`、`data_09`、`data_10`、`data_18`、`data_27` 回归测试均通过，未受本次修改影响。
