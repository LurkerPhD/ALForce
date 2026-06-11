# DO循环嵌套共享标签（do_label）

## 问题描述

`test/do_label.f` 包含三个 DO 循环结构，其中第二个结构使用了共享标签的嵌套模式：

```fortran
do 20 num=1,2
  do 20 num2=3,4
    write(6, *) num, num2
20 continue
```

这是合法的 Fortran 语法：内外两层 DO 循环共享同一个标签 `20`，`20 continue` 同时终止两个循环。

### C++ 编译失败原因

1. **标签重复**：生成的 C++ 代码中 `label_20:` 在同一个函数中出现两次——一次在外层 DO 循环前，一次在内层 DO 循环体内的 `20 continue` 语句处，导致编译错误 `duplicate label 'label_20'`。

2. **AST 嵌套错误**：解析器将共享标签的内层 DoLoop 添加为外层 DoLoop 的 body 成员后，没有正确终止外层循环，导致后续的 `do 40` 也被错误地归入外层 `do 20` 的 body 中。生成的 C++ 代码中 `do 40` 嵌套在 `do 20` 内部，输出与 Fortran 不符（多输出 6 行）。

## 修复方案

### 修改1: `deepf2c/parser/parser.py` — `_parse_do_body()` 方法

**问题**: 当内层 DO 循环共享外层终止标签时，内层 `parse_do()` 会消耗终止标签（如 `20 continue`），但外层 `_parse_do_body()` 的终止检查仅检查独立的 `LABEL` token，未检查嵌套 DoLoop 自身的标签。因为 `do 20 num2=...` 前没有 LABEL token，`label` 变量为 0，`0 == 20` 为 False，外层循环未终止。

**关键代码行**: 第 271 行

```python
# 修改前
if end_label and label == end_label:
    break

# 修改后
stmt_label = getattr(stmt, 'label', 0) or 0
if end_label and (label == end_label or stmt_label == end_label):
    break
```

新增 `getattr(stmt, 'label', 0)` 检查：当解析 `do 20 num2=...` 返回的 DoLoop 节点自带 `label=20` 时，外层循环也能正确判断终止。

### 修改2: `deepf2c/codegen/generator.py`

**问题**: 即使 AST 修正后，内层 DO 循环体内的 `20 continue` 语句节点仍保留 `label=20`。代码生成时该标签会作为 `label_20:` 发出，而外层 DO 循环前也发出了 `label_20:`，导致 C++ 编译错误。

**修复**: 在生成器中维护 `_used_labels` 集合，每个函数/子程序入口重置。`_emit_statement()` 在发出标签前检查是否已被使用。

**修改说明**:

1. `__init__`（第 69 行）: 新增 `self._used_labels: set = set()`
2. `_emit_function`（第 2786 行附近）: 新增 `self._used_labels = set()`
3. `_emit_subroutine`（第 2295 行附近）: 新增 `self._used_labels = set()`
4. `_emit_subroutine_entry`（第 2673 行附近）: 新增 `self._used_labels = set()`
5. `_emit_statement`（第 3029 行附近）: 发射标签前检查 `_used_labels`:
   ```python
   if label not in self._used_labels:
       self._used_labels.add(label)
       self._emit(f"label_{label}:")
   ```

## 影响范围

- **新增 PASS**: `do_label`
- **无回归风险**: 仅当同一作用域内出现重复标签时影响行为，这在合法 Fortran 中只发生在共享标签的嵌套 DO 循环场景

## 生成代码对比

### 修改前 (编译失败)
```cpp
label_20:                              // 外层 DO
for (f2c_integer num = 1; num <= 2; num += 1) {
    for (f2c_integer num2 = 3; num2 <= 4; num2 += 1) {
        f2c::write(6), num, num2;
        label_20:                      // 重复标签！编译错误
    }
    label_40:                          // do_40 错误嵌套在 do_20 内
    for (f2c_integer num = 1; num <= 2; num += 1) {
        ...
    }
}
```

### 修改后 (PASS)
```cpp
label_20:                              // 外层 DO
for (f2c_integer num = 1; num <= 2; num += 1) {
    for (f2c_integer num2 = 3; num2 <= 4; num2 += 1) {
        f2c::write(6), num, num2;
    }                                  // 重复标签被抑制
}                                      // do_40 在外层 DO 外
label_40:
for (f2c_integer num = 1; num <= 2; num += 1) {
    ...
}
```
