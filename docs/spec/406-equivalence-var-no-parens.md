# fix: comm_EQ_name — EQUIVALENCE 中无下标变量导致 UnboundLocalError

## 问题描述

**Fortran 源码** (`test/comm_EQ_name.f`):

```fortran
      SUBROUTINE sub
      COMMON /E1/ A(6,2), kera
      INTEGER A, B
      INTEGER EQUIV(12)
      EQUIVALENCE (A(1,1), EQUIV(1))
      INTEGER E1
      EQUIVALENCE (E1, EQUIV(1))  ! E1 无下标
      write(*,*), 'test: sharing comm-block addr via equivalence'
      B = E1
      write(*,*), 'test: block name overlaps variable name'
      end
```

**问题**: 当 `EQUIVALENCE (E1, EQUIV(1))` 中第一个变量 `E1` 没有下指标时，解析器在 `parse_equivalence` 中抛出 `UnboundLocalError`：

```
UnboundLocalError: cannot access local variable 'substr_start' where it is not associated with a value
```

### 根因

在 `parser.py` 的 `parse_equivalence` 方法中，`substr_start` 和 `substr_end` 只在进入 `if self.match(TokenKind.DELIMITER, "("):` 分支后才初始化（用于处理字符子串引用或数组下标）。当 EQUIVALENCE 组中的变量没有任何括号（如裸变量名 `E1`），整个 `if` 块被跳过，`substr_start` 从未被赋值，但代码在第 2122 行无条件地检查 `if substr_start is not None:`，导致 `UnboundLocalError`。

## 修改方案

将 `substr_start = None` 和 `substr_end = None` 的初始化移到 `if self.match(TokenKind.DELIMITER, "("):` 检查**之前**，确保无论变量是否带有下标，这两个变量始终在作用域内。

### 代码变更

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | 在 `parse_equivalence` 中将 `substr_start/substr_end` 初始化移出条件分支 |

## 测试结果

```
$ python3 run.py --run diff --int8 --real8 --clean comm_EQ_name

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] comm_EQ_name ... ✓
  1 converted  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS comm_EQ_name
```

存量用例回归测试未受影响。
