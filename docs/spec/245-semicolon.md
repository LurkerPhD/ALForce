# 新增 PASS: semicolon (分号分隔语句)

## 问题描述

`semicolon.f90` 测试 Fortran 90 的分号（`;`）作为语句分隔符的特性。与已有的 `f90_semicolon`（仅赋值语句）不同，本案例覆盖了更复杂的场景：

```fortran
program test_semicolon
  implicit none
  integer :: a, b, c

  ! Multiple statements on one line
  a = 1; b = 2; c = a + b
  write(6, '(3i3)') a, b, c

  ! Semicolons in IF construct
  if (c > 0) then; a = 10; b = 20; endif
  write(6, '(2i3)') a, b

  ! Mixed with loops
  do a=1,3; write(6, '(i3)') a; enddo
end program test_semicolon
```

## 当前实现方式

Parser（`parser/parser.py`）原生支持分号作为语句分隔符：在解析每句语句时，遇到分号（`SEMICOLON` 或 `EOS` token）即视为该语句结束，自动进入下一语句的解析。这一机制自然地处理了：

- **简单赋值**：`a = 1; b = 2; c = a + b` → 三条独立赋值语句
- **IF 构造体**：`if (c > 0) then; a = 10; b = 20; endif` → IF 条件 + THEN 在同一行，then 块内两条赋值
- **DO 循环**：`do a=1,3; write(6, '(i3)') a; enddo` → DO 头与循环体在同一行

Code generator（`step6_generate.py`）无需额外处理，因为 AST 已经将分号拆分为独立语句节点。

## 文件变更

无 — parser 原生支持分号分离。

## 影响范围

- `semicolon.f90` — 从 C++ 编译失败转为 PASS

## 状态

- [x] ifort 编译: 通过
- [x] gfortran 编译: 通过
- [x] 管道转换: 通过
- [x] C++ 编译: 通过
- [x] 输出对比: 一致
- 最终: **PASS**
