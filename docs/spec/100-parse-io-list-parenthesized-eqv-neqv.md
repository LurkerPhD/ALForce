# fix: `_parse_io_list` — parenthesized expression with trailing .EQV./.NEQV. operator

## 问题描述

测试用例 `test/logical_eqv_neqv.f90` 被标记为输出不一致（DIFF）。Fortran 代码如下：

```fortran
program test_logical_eqv_neqv
  implicit none
  logical :: a, b

  a = .true.
  b = .true.
  write(6, '(a, l1)') 'T EQV T:', a .eqv. b
  write(6, '(a, l1)') 'T NEQV T:', a .neqv. b

  b = .false.
  write(6, '(a, l1)') 'T EQV F:', a .eqv. b
  write(6, '(a, l1)') 'T NEQV F:', a .neqv. b

  a = .false.
  b = .false.
  write(6, '(a, l1)') 'F EQV F:', a .eqv. b
  write(6, '(a, l1)') 'F NEQV F:', a .neqv. b

  ! Combined logical expressions
  a = .true.
  b = .false.
  write(6, '(l1)') (a .and. b) .eqv. .false.
  write(6, '(l1)') (.not. a) .eqv. b
  write(6, '(l1)') (a .or. b) .neqv. (a .and. b)
end program test_logical_eqv_neqv
```

生成的 C++ 输出中，简单表达式（如 `a .eqv. b`）正确映射为 `a == b`，但复合表达式中的 `.EQV.` / `.NEQV.` 被遗漏。例如 `(a .and. b) .eqv. .false.` 被生成为了 `(a && b)` 而非 `(a && b) == f2c_logical(0)`。

## 修改方案

根因在 `deepf2c/parser/parser.py` 的 `_parse_io_list()` 方法中。该方法在处理 I/O 列表（如 `WRITE`/`PRINT` 的表达式列表）时，遇到 `(` 会先尝试 implied-DO 解析，若不匹配则作为 I/O 分组（括号内为独立表达式列表）处理并将其展开为平铺的子项。但在复合表达式 `(a .and. b) .eqv. .false.` 中，`(a .and. b)` 被误解析为 I/O 分组，导致后续的 `.EQV. .false.` 无法被识别（`.` 开头的操作符无法作为独立表达式起始），两者被丢弃。

修改方案：在完成 I/O 分组解析（包括 `)` 的消耗）后，检查下一个 token 是否为二元操作符（即具有大于 0 的优先级）。如果是，说明该括号不是 I/O 分组，而是更大表达式的一部分，需要回退 position 并使用 `parse_expression()` 重新完整解析。

```python
# 修改前
self.advance()  # consume '('
inner_items = self._parse_io_list()
self.expect(TokenKind.DELIMITER, ")")
items.extend(inner_items)
continue

# 修改后
saved_pos = self.pos  # position at '('
self.advance()  # consume '('
inner_items = self._parse_io_list()
self.expect(TokenKind.DELIMITER, ")")
# Check if next token is a binary operator (expression continues)
next_tok = self.peek()
next_op = next_tok.value.upper() if next_tok.kind == TokenKind.OPERATOR else ""
if next_op in self._PREC and self._PREC[next_op] > 0:
    # Parentheses are part of a larger expression, not I/O grouping
    self.pos = saved_pos  # rewind to '('
    expr = self.parse_expression()
    if expr is not None:
        items.append(expr)
        continue
    break
items.extend(inner_items)
continue
```

## 变更文件

| 文件 | 说明 |
|------|------|
| `deepf2c/parser/parser.py` — `_parse_io_list()` | 在 I/O 分组后检测后续二元操作符，若有则回退并调用 `parse_expression()` 重新解析 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean logical_eqv_neqv
...
[1/1] PASS logical_eqv_neqv

Phase                 TOTAL       SKIP       FAIL       PASS       Time
──────────────── ────────── ────────── ────────── ────────── ──────────
1 Fortran构建               1          0          0          1          -
2 转换                      1          0          0          1       0.3s
3 C++构建                   1          0          0          1       0.8s
4 运行对比                    1          0          0          1       0.0s
──────────────── ────────── ────────── ────────── ────────── ──────────
Overall                   1          0          0          1       3.3s
```

回归测试（647 个用例）：PASS 622 → 623，DIFF 7 → 6，无新增回归。
