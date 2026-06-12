# GOTO targeting DO loop terminal: emit `continue` instead of `goto label_X`

## 问题描述

当 Fortran 程序中的 `GOTO` 语句目标标签是某个 `DO` 循环的终端语句时（例如 `do 40 ... 40 continue`），在 C++ 翻译中，现有的处理方式是将 `GOTO` 直接转为 `goto label_X`。然而，由于代码生成器将标签 `label_X` 放置在了 `for` 循环的上方（在 `_emit_statement` 中统一处理），这导致 `goto label_X` 会跳转到 `for` 循环的初始化之前，形成**无限循环**或错误的行为。

以 `test/goto_spaghetti.f` 为例：

```fortran
do 40 j=1,2
  if (j .eq. 2) goto 40
  write(6, *) 'loop j is', j
40 continue
```

原来的翻译结果：
```cpp
label_40:
for (f2c_integer j = 1; j <= 2; j += 1) {
    if (f2c_logical(j == 2)) {
        goto label_40;  // 跳转到 for 循环上方，重新初始化 j=1！
    }
    f2c::write(6), "loop j is", j;
}
```

正确做法：当 `goto` 的目标标签是外层 `DO` 循环的标签时，应该翻译成 C++ 的 `continue` 语句，效果等同于 Fortran 中跳转到循环终端后继续迭代。

## 修改方案

### 修改文件

- **`deepf2c/codegen/generator.py`**
  - 在构造函数中新增 `self._do_loop_labels: set` 跟踪当前作用域中活动的 DO 循环标签
  - 在 `_emit_do()` 中：进入循环体前 `add(label)`，退出后 `discard(label)`
  - 在 `_emit_goto()` 中：当 `target_label` 属于 `_do_loop_labels` 时，发射 `continue;` 而非 `goto label_N;`

### 改动细节

1. **`generator.py:74`** — 新增成员变量
   ```python
   self._do_loop_labels: set = set()  # labels of enclosing DO loops
   ```

2. **`generator.py:_emit_do()`** — 在循环前后 push/pop 标签
   ```python
   if label:
       self._do_loop_labels.add(label)
   # ... for loop ...
   if label:
       self._do_loop_labels.discard(label)
   ```

3. **`generator.py:_emit_goto()`** — 判断目标是否在 DO 循环标签中
   ```python
   if label and label in self._do_loop_labels:
       self._emit("continue;")
   else:
       self._emit(f"goto label_{label};")
   ```

## 影响范围

- **PASS**: `goto_spaghetti` — 原为 C++ 编译失败/无限循环问题
- **无回归**: `goto_back`, `goto_last_do`, `goto_forms`, `assign_goto`, `goto_computed` 均保持 PASS
- **不涉及**: `goto_target_before_else` 是已有问题（标签在 IF 块内部，不是 DO 循环终端），不受此变更影响

## 已验证

```
[1/6] PASS goto_spaghetti
[2/6] PASS goto_back
[3/6] PASS goto_last_do
[4/6] PASS goto_forms
[5/6] PASS assign_goto
[6/6] PASS goto_computed
```

## 状态

✅ 已完成
