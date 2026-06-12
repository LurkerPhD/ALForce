# 修复：CONTAINS Function 中 `_is_function` 状态未恢复导致子程序错误生成 return

## 问题描述

测试 `contains_func_in_if.f` 中，子程序 `foo()` 包含一个通过 CONTAINS 定义的内部函数 `func_name(aa)`。在 C++ 代码生成过程中，父级子程序 `foo` 被错误地生成了 `return _result_val;` 语句，导致编译错误 `'_result_val' was not declared in this scope`。

## 根因分析

在 `_emit_contained_subprogram_as_lambda()` 方法中，生成内部函数（CONTAINS subprogram）的 lambda 表达式时，第 3395-3396 行修改了以下两个状态：

```python
self.current_function = name.lower()
self._is_function = (stype == "Function")
```

但在该方法末尾恢复父级状态时（第 3627-3642 行），`_is_function` 和 `current_function` **没有被恢复**到父级的值。这导致：

- lambda 生成完毕后，`self._is_function` 仍然是 `True`（因为是 Function 类型的 contained subprogram）
- 父级子程序 `foo` 的 `return` 语句处理时（第 6761-6764 行），由于 `_is_function == True`，错误地生成了 `return _result_val;`
- 但 `_result_val` 只在该 lambda 内部声明，在子程序 `foo` 的作用域中不存在

## 修复方案

在 `_emit_contained_subprogram_as_lambda()` 中：

1. 在保存父级状态时，增加保存 `_is_function` 和 `current_function`
2. 在恢复父级状态时，恢复这两个属性

### 文件变更

**`deepf2c/codegen/generator.py`**

- 在 `_emit_contained_subprogram_as_lambda()` 的保存状态块中增加：
  ```python
  saved_is_function = getattr(self, '_is_function', False)
  saved_current_function = getattr(self, 'current_function', '')
  ```

- 在恢复状态块中增加：
  ```python
  self._is_function = saved_is_function
  self.current_function = saved_current_function
  ```

## 影响范围

- ✅ `contains_func_in_if` — 从 C++编译失败 → PASS
- 其他含有 CONTAINS 的测试可能间接受益于状态的正确恢复
- `contains_func_in_sub`、`contains_sub_in_sub`、`contains_sub_in_sub2`、`contains_func_in_func`、`contains_sub_in_func`、`contains_sub_in_if_loc` 等仍存在其他问题未解决
