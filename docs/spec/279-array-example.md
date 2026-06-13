# fix: array_example — 数组传递与子程序调用

## 问题描述

`test/array_example.f` 是一个包含数组传递和子程序调用的 Fortran 77 测试案例。其功能为：

1. 主程序 `array_example` 定义长度为 5 的整型数组 `numbers` 并初始化
2. 调用子程序 `process_array(numbers, N)` 将数组各元素乘以 2
3. 打印修改前后的数组内容

该案例原本标记为 `⚠ 输出不一致 (DIFF)`，但在当前版本的 deepf2c 中已经可以正确转换并输出一致。

## 修改方案

无需修改代码。deepf2c 现有的功能已能正确处理该案例：

- 数组声明和初始化：`f2c_integer numbers[5] = {0}` 正确映射，元素赋值通过 1-based → 0-based 转换
- 数组作为子程序参数：通过 `void*` 参数策略传递数组指针，子程序内部用 `static_cast<f2c_integer*>` 恢复类型
- 数组打印：通过 `f2c::ido` lambda 表达式遍历数组元素进行 list-directed 输出
- DO 循环：正确生成 `for (i = 1; i <= size; i += 1)` 形式

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | `array_example` 从 `⚠ 输出不一致` 移至 `✅ 已完成` |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean array_example
Phase 5: Compare ... PASS array_example

$ python3 run.py --fc gfortran --int8 --real8 --compare-mode live array_example
Phase 5: Compare ... PASS array_example
```
