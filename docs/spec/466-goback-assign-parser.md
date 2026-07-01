# goback_assign_parser: ASSIGN/GOTO 中空格分隔标识符的解析修复

## 问题描述

Fortran 固定格式（fixed-format）中，标识符内的空格被忽略。例如 `GO BACK` 与 `GOBACK` 是同一个变量名。NASTRAN-95 的 `mis/delkls.f` 等文件中有如下用法：

```fortran
INTEGER GOBACK
ASSIGN 23 TO GO BACK
GO TO GO BACK, (23,3134,41,90)
```

解析器在 `parse_assign()` 和 `parse_goto()` 中读变量名时只取第一个 token：

- `parse_assign()` 检查 `self.peek().kind == TokenKind.IDENTIFIER`，但 `GO` 是关键字（`TokenKind.KEYWORD`），因此变量名被解析为空字符串 `""`。
- `parse_goto()` 虽然处理了 `TokenKind.KEYWORD`，但只读取一个 token，将 `GO` 作为变量名，`BACK` 留在 token 流中。

导致生成的 C++ 代码中：
- `ASSIGN 23 TO GO BACK` → 未生成 `_f2c_assign_goback = 23;`（目标变量为空）
- `GO TO GO BACK, (23,3134,41,90)` → `label_variable` 为 `"GO"`，生成 `switch (_f2c_assign_go)`
- `_f2c_assign_go` 未声明，编译错误 `'_f2c_assign_go' was not declared in this scope`

## 修复

在两个解析方法中，读取第一个 token 后，继续拼接后续的 `IDENTIFIER`/`KEYWORD` token，直到遇到结构化分隔符（`,`、`(`、`)` 等）：

1. **`src/parser/parser.py` `parse_assign()`**：将 `IDENTIFIER` 检测改为 `IDENTIFIER`/`KEYWORD` 检测，并添加循环拼接连续 token。
2. **`src/parser/parser.py` `parse_goto()`**：在现有 `IDENTIFIER`/`KEYWORD` 检测基础上，添加循环拼接连续 token。

## 测试用例

新增 `tests/goback_assigned.f`，验证以下模式的正确转换：

```fortran
      program prog
      integer goback
      assign 10 to go back
      go to go back, (10)
   10 write(6, '(a)') 'PASS'
      end
```

## 影响范围

- **修复文件**：`src/parser/parser.py`（`parse_assign()` 和 `parse_goto()`）
- **新增测试**：`tests/goback_assigned.f`
- **深度影响**：NASTRAN-95 中 21 个 `.f` 文件使用了 `GO BACK` 作为变量名（`delkls.f`、`deltkl.f`、`anisop.f`、`em2d.f`、`estmag.f`、`exio1.f`、`extern.f`、`gencos.f`、`ktriqd.f`、`nrlsum.f`、`ofcomp.f`、`procom.f`、`rcovc.f`、`remflx.f`、`scan.f`、`shgmgd.f`、`shgmgs.f`、`smcspl.f`、`ssghtp.f`、`ssgslt.f`、`xsort2.f`），这些文件现在都能正确转换和编译。

## 状态

- ✅ `goback_assigned` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
- ✅ `mis/delkls` — 预发布验证通过（C++ 编译 ✓）
