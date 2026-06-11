# Array Constructor (数组构造器) 赋值

## 背景

Fortran 数组构造器语法 `(/1, 2, 3, 4, 5/)` 用于给数组整体赋值。
编译器将构造器值依次填入数组元素。F77固定格式中支持跨行续写（行尾 `*`）。

## 问题

直接生成 `int_array = {1, 2, 3, 4, 5};` 在 C++ 中非法，因为已声明的 C 数组不支持用 initializer list 赋值。

## 解决方案

分两种情况处理 ArrayConstructor 赋值：

1. **首次使用合并声明**：若变量尚未发射（在 `_pending_merge_decls` 中），合并声明与初始化：
   ```cpp
   f2c_integer arr[5] = {1, 2, 3, 4, 5};
   ```

2. **已声明数组**：使用临时数组 + `std::copy`：
   ```cpp
   { f2c_integer const _f2c_tmp[] = {1, 2, 3, 4, 5}; std::copy(&_f2c_tmp[0], &_f2c_tmp[0] + 5, &arr[0]); }
   ```

## 涉及文件

- `deepf2c/codegen/generator.py` — `_emit_assignment()` 中 ArrayConstructor 分支

## 测试

- `test/array_assign.f` — 基础数组构造器赋值 + 隐含DO输出
