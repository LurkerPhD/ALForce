# 122 — `passing_arrays_2`: 非标准下标数组别名参数与回调误判修复

## 问题描述

`test/passing_arrays_2.f` 定义了一个子程序 `sub(nums1, nums2)`，两个形参分别具有非标准起始下标：
- `nums1(0:1)`：起始下标 0
- `nums2(2:4, -1:2)`：起始下标 2 和 -1

主程序声明 `dimension nums(12)`（默认 1-based）后调用 `call sub(nums, nums)`，
将同一个数组传递给子程序的两个形参（内存别名）。之后通过隐式 DO 循环输出数组所有元素。

该案例在 PROGRESS.md 中标记为 `C++编译失败 (build)`，原因是生成的 C++ 代码将变量名
错误地大写为 `NUMS`，而 C++ 中声明的变量名是 `nums`，导致编译错误。

## 根因分析

问题出在 `codegen/generator.py` 的 `_emit_call` 方法中（第 4301 行附近）。

### 错误链路

1. 主程序的隐式 DO 循环 `(nums(i), i=1,12)` 在解析时生成一个 `FunctionCall` 节点
   （`__type__: "FunctionCall", name: "nums"`），因为数组引用 `nums(i)` 被解析器
   当作了函数调用。

2. 生成器中的 `_collect_func_call_names()` 方法递归遍历整个 `body`，将遇到的
   所有 `FunctionCall` 和 `Call` 节点的名称收集到 `_current_func_call_names` 集合中。

3. 当后面处理 `call sub(nums, nums)` 的参数时，`_emit_call` 检查每个参数名是否在
   `_current_func_call_names` 中。由于 `"nums"` 在 ImpliedDo 中被收集为函数调用名，
   条件成立，代码走入了"函数作为回调参数"的分支：

   ```python
   if arg_name in self._current_func_call_names:
       mangled = self._mangle_name(arg_name)  # "nums" → "NUMS"
       arg_strs.append(f"reinterpret_cast<void*>({mangled})")
       continue
   ```

4. 这生成了 `SUB(reinterpret_cast<void*>(NUMS), reinterpret_cast<void*>(NUMS))`，
   而实际声明的变量是 `f2c_integer nums[12]`（小写），导致 `NUMS` 未定义。

### 本质缺陷

`_current_func_call_names` 包含了因数组引用被误解析为 `FunctionCall` 而混入的变量名。
当这些名称实际指向一个已知变量（在 `_emitted_vars` 或 `_local_var_types` 中已注册），
不应被视为回调函数。

## 修复方法

在 `codegen/generator.py` 的 `_emit_call` 方法中，给回调函数判定条件增加排除项：
如果一个名称虽然在 `_current_func_call_names` 中，但它同时也是已发射的变量
（在 `_emitted_vars` 或 `_local_var_types` 中），则不将其视为回调函数，
而是走常规的参数传递路径（通过 `&` 取地址）。

```python
# Before (line 4301):
if arg_name in self._current_func_call_names:

# After:
if arg_name in self._current_func_call_names and arg_name not in self._emitted_vars and arg_name not in self._local_var_types:
```

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/codegen/generator.py` | 修复 `_emit_call` 中的回调误判条件 |
| `PROGRESS.md` | `[ ]` → `[x]`，更新统计表格 |
| `docs/spec/122-passing-arrays-2.md` | 新增 |

## 影响状态

- **passing_arrays_2**: `C++编译失败 (build)` → **PASS** ✅
