# fix: dimension_redeclare_variable — DIMENSION 语句重声明变量为数组

## 问题描述

`test/array_declaration_1.f` 测试 Fortran 中通过 `DIMENSION` 语句将已声明的标量重新声明为数组：

```fortran
      program prog
        integer a(2, 2), b
        dimension b(2,2)
        a = 45
        print*,a

        a(2,2) = a(2,2)-3
        print*,a

        b = a
        print*,b

      end
```

这里 `integer a(2, 2), b` 将 `b` 声明为 INTEGER 标量，但接下来的 `dimension b(2,2)` 将 `b` 重新声明为二维数组。生成 C++ 时，必须正确合并维度信息，使 `b` 被声明为数组而非标量。

Fortran 输出：
```
45                    45                    45
                    45
                    45                    45                    45
                    42
                    45                    45                    45
                    42
```

## 修改方案

无需修改代码。已有 `_merge_declarations()` 函数（`codegen/generator.py` 第 3120 行）已经正确处理此模式：

1. 遍历 body 中所有 Declaration 语句
2. 对每个变量按名称收集：类型（INTEGER/REAL 等）、维度、char_len
3. 当遇到同一变量的第二个声明且新声明有维度而旧没有时（第 3162-3164 行），合并维度

```python
# Merge dimensions: if new decl has dims but old didn't, add them
if dims and not merged[vname]["dimension"]:
    merged[vname]["dimension"] = dims
```

生成的 C++ 代码：

```cpp
f2c_integer a[(2) * (2)] = {0};
f2c_integer b[(2) * (2)] = {0};
std::fill(&a[0], &a[0] + 2 * 2, 45);
```

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| 无 | 已有 `_merge_declarations()` 处理此类模式 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean array_declaration_1
...
[1/1] PASS array_declaration_1
```
