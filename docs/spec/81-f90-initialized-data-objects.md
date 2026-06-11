# Fix: Support initialized data objects with scalar broadcast and array arithmetic

## 问题

测试 `f90_initialized_data_objects.f90` 编译失败且有输出不一致问题：

1. **C++ 编译失败**: 数组运算 `counter2 + 2` 生成的 arr1d 包装器变量名 `_f2c_arr_res` 重复声明；且 arr1d 尺寸计算仅 1（应为 2 或 3）。
2. **C++ 编译失败**: `arr1d<T> + int` 模板推导失败，因 `--int8` 模式下 `T = long` 而字面量 `2` 为 `int`。
3. **输出不一致**: `integer :: counter2(2) = 1` 应广播标量到所有元素，但 C++ 数组初始化 `{1}` 仅设第一个元素。

## 修复

### runtime/array.h
- 将标量操作符的模板参数从 `T` 改为独立的 `typename S`，并使用 `std::enable_if_t<std::is_arithmetic_v<S>>` 限制为算术类型。
- 在操作体中使用 `static_cast<T>(s)` 确保类型安全。
- 对 arr1d、arr2d、arr3d 的 +、-、*、/ 操作符均做同样修改。

### codegen/generator.py
- 使用 `self._tmp_counter` 为每个数组运算生成唯一的 `_f2c_arr_res_N` 变量名。
- 修复 arr1d 尺寸计算：`isinstance(d[0], str)` → `isinstance(d[0], (str, int))`。
- 数组标量初始化广播：当数组有标量初始化值时，重复该值填充所有元素（如 `counter2[2] = 1` → `{1, 1}`）。

## 文件变更

- `deepf2c/runtime/array.h` — 标量操作符模板支持异构类型
- `deepf2c/codegen/generator.py` — 唯一变量命名、尺寸计算、标量广播

## 影响

- PASS: `f90_initialized_data_objects`
