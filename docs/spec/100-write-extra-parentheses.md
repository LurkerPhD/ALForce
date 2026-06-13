# fix: write_extra_parentheses — I/O list paren grouping flattened in parser

## 问题描述

`test/write_extra_parentheses.f` 包含了大量在 WRITE I/O 列表中带括号的分组表达式，例如：

```fortran
write(6, '(2i5)') (-i*3, -j*4)
write(6, '(3i5)') (-i*3, (-j*4, -k*7))
write(6, '(3i5)') ((-i*3, (-j*4, -k*7)))
write(6, '(4i5)') (-i*3, (-j*4, (-k*7, -l*8)))
write(6, '(4i5)') ((-i*3, -j*4), (-k*7, -l*8))
write(6, '(4i5)') i1(-i*3), (-j*4, (-k*7, -l*8))
```

在 Fortran 中，I/O 列表中的括号仅用于分组（grouping），不会创建复数。但解析器将 `(-i*3, -j*4)` 通过 `parse_expression()` 解析为复数 Literal（`lit_type="COMPLEX"`），导致生成的 C++ 代码为：

```cpp
f2c::write(6, "(2i5)"), f2c_complex{(-(i * 3)), (-(j * 4))};
```

编译时报错：`cannot convert 'f2c_complex' to 'f2c_r4'` 及 narrowing conversion 警告。

## 修改方案

修改 `deepf2c/parser/parser.py` 中 `_parse_io_list()` 方法：

当 `_try_parse_implied_do()` 返回 `None`（不是 implied-DO），且当前 token 是 `(` 时，不再调用 `parse_expression()`，而是：

1. `self.advance()` 消费 `(`
2. 递归调用 `self._parse_io_list()` 解析括号内的逗号分隔项
3. `self.expect(TokenKind.DELIMITER, ")")` 消费 `)`
4. 将内层 items `extend` 到外层 items（扁平化）

这样 `(-i*3, -j*4)` 会被正确拆解为两个独立的表达式 `-(i*3)` 和 `-(j*4)`，`(-i*3, (-j*4, -k*7))` 会被拆解为三个表达式。

生成的正确 C++ 代码：

```cpp
f2c::write(6, "(2i5)"), (-(i * 3)), (-(j * 4));
f2c::write(6, "(3i5)"), (-(i * 3)), (-(j * 4)), (-(k * 7));
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/parser/parser.py` | `_parse_io_list()` 中 `(` 非 implied-DO 分支：改用递归 `_parse_io_list()` + flatten，替代 `parse_expression()` 复数解析 |

## 测试结果

```
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] write_extra_parentheses ... ✓
Phase 2: CMake configure ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_write_extra_parentheses_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS write_extra_parentheses
```

回归测试通过（8 个 I/O 相关测试均 PASS）：

```
Phase 3: Build C++ executables (8 tests)
  8 built
Phase 4: Run & compare (8 tests)
    [1/8] PASS write_extra_parentheses
    [2/8] PASS write
    [3/8] PASS write_1
    [4/8] PASS write_star
    [5/8] PASS write_fmt_double
    [6/8] PASS write_format
    [7/8] PASS write_implied_do_1
    [8/8] PASS write_implied_do_2
```
