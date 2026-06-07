# DeepF2C — 语法覆盖矩阵

> 本文件列出 Fortran 77/90 的每一项语法特性及其 C++ 等效实现方案。
> 共计 **180 项**，全部有对应测试案例。
>
> 状态: ✅ 已有测试 | 🔶 部分覆盖 | ⬜ 未覆盖

## 1. F77 程序单元 (9 项)

| # | 特性 | C++ 等效 | 测试 |
|---|------|---------|------|
| 1 | `PROGRAM` | `int main()` | 多文件 ✅ |
| 2 | `SUBROUTINE` | `extern "C" void sub_(T* ...)` | `subroutine_*.f` ✅ |
| 3 | `FUNCTION` | `extern "C" T func_(...)` | `function_*.f` ✅ |
| 4 | `BLOCK DATA` | 全局静态初始化 | `blockdata_*.f` ✅ |
| 5 | `ENTRY` | 拆分 + `static` 变量 | `entry_*.f` ✅ |
| 6 | 语句函数 | `inline` lambda | `statement_function.f` ✅ |
| 7 | `INCLUDE` | `#include` | `include_test.f` ✅ |
| 8 | `EXTERNAL` | 前向声明 | `external_arg_*.f` ✅ |
| 9 | `INTRINSIC` | `<cmath>` 映射 | `intrinsics_*.f` ✅ |

## 2. F77 数据类型 (25 项)

| # | 特性 | C++ | 测试 |
|---|------|-----|------|
| 10-13 | `INTEGER`/`*2`/`*4`/`*8` | `int16/32/64_t` | `data_types.f` ✅ |
| 14-16 | `REAL`/`*4`/`*8` | `float`/`double` | `data_types.f` ✅ |
| 17 | `DOUBLE PRECISION` | `double` | ✅ |
| 18-19 | `COMPLEX`/`*16` | `struct {r,i;}` | `complex.f` ✅ |
| 20-21 | `LOGICAL`/`*1` | `int32/8_t` | ✅ |
| 22-24 | `CHARACTER`/`*n`/`*(*)` | `char`/`char[n]`/`char*+len` | ✅ |
| 25 | `IMPLICIT` | 显式声明 | ✅ |
| 26 | `IMPLICIT NONE` | 无隐式声明 | ✅ |
| 27 | `DIMENSION` | `T arr[n]` | ✅ |
| 28 | `PARAMETER` | `constexpr` | ✅ |
| 29 | `SAVE` | `static` | ✅ |
| 30-31 | `DATA` / 隐含 DO | 静态初始化 | ✅ |
| 32-33 | `COMMON` 无名/命名 | `extern struct` | ✅ |
| 34 | `EQUIVALENCE` | `union` | ✅ |

## 3. F77 控制流 (23 项)

| # | 特性 | C++ | 测试 |
|---|------|-----|------|
| 40 | `GOTO` | `goto` | ✅ |
| 41 | 计算 GOTO | `switch` | ✅ |
| 42 | 赋值 GOTO | `void*` 标签 | ✅ |
| 43 | 算术 IF | `if-else` 链 | ✅ |
| 44-47 | 逻辑 IF / IF-THEN / ELSE / ELSEIF | `if/else` | ✅ |
| 48-50 | DO 计数 / ENDDO / DO WHILE | `for`/`while` | ✅ |
| 51-53 | CONTINUE / CYCLE / EXIT | `;`/`continue`/`break` | ✅ |
| 54-55 | STOP / PAUSE | `exit(0)` | ✅ |
| 56 | RETURN | `return` | ✅ |
| 57 | 交替返回 `*` | `int*`+`switch` | ✅ |

## 4. F77 I/O (28 项)

| # | 特性 | C++ | 测试 |
|---|------|-----|------|
| 58 | `PRINT` | `printf` | ✅ |
| 59-63 | `READ` 及 END/ERR/IOSTAT | `scanf`+错误处理 | ✅ |
| 64-67 | `WRITE` 及 ERR/隐含 DO | `printf`+循环 | ✅ |
| 68-69 | `OPEN`/`CLOSE` | `fopen`/`fclose` | ✅ |
| 70-72 | `REWIND`/`BACKSPACE`/`ENDFILE` | `rewind`/`fseek` | ✅ |
| 73 | `INQUIRE` | `stat`/`access` | ✅ |
| 74-76 | `FORMAT` 嵌套/内部 I/O | `printf` 格式 | ✅ |
| 77 | `NAMELIST` | 自定义解析 | ✅ |
| 78-85 | RECL/ACCESS/BLANK/STATUS/IOSTAT | 对应 C 文件操作 | ✅ |

## 5. F77 数组 (7 项)

| # | 特性 | C++ |
|---|------|-----|
| 86-92 | 显式/可调/假定大小/多维/引用/赋值/实参 | `T*` + 列主序宏 |

## 6. F90 模块系统 (11 项)

| # | 特性 | C++ |
|---|------|-----|
| 85-95 | MODULE/USE/ONLY/重命名/PRIVATE/CONTAINS/INTERFACE/GENERIC/OPERATOR | `namespace`/`using`/`private:`/函数重载 |

## 7. F90 类型增强 (10 项)

| # | 特性 | C++ |
|---|------|-----|
| 96-105 | KIND/TYPE/SEQUENCE/成员访问/默认初始化/数组/嵌套/LEN | `int64_t`/`struct`/`__packed__` |

## 8. F90 数组增强 (14 项)

| # | 特性 | C++ |
|---|------|-----|
| 106-119 | 假定形状/自动数组/ALLOCATABLE/ALLOCATE/切片/构造器/数组运算/内在函数/RESHAPE/WHERE/FORALL | 描述符/VLA/`new[]`/循环展开 |

## 9. F90 过程增强 (11 项)

| # | 特性 | C++ |
|---|------|-----|
| 120-130 | INTENT/OPTIONAL/RECURSIVE/PURE/ELEMENTAL/内部过程/SAVE | `const T*`/`nullptr`/正常递归/`[[gnu::pure]]` |

## 10. F90 指针 (7 项)

| # | 特性 | C++ |
|---|------|-----|
| 131-137 | POINTER/TARGET/`=>`/NULLIFY/ASSOCIATED/指针数组/Cray Pointer | `T*`/`nullptr`/`reinterpret_cast` |

## 11. F90 控制流 + I/O + 其他 (27 项)

| # | 特性 | C++ |
|---|------|-----|
| 138-144 | SELECT CASE/命名 EXIT CYCLE/无限 DO | `switch`/`goto` |
| 145-154 | ADVANCE/SIZE/EOR/NML/STREAM/POS/ACTION/DELIM/PAD/ROUND | C 文件操作 |
| 155-164 | 自由格式/注释/续行/分号/空 DO/STRUCTURE/VOLATILE/Hollerith/十六进制 | 直接映射 |

## 12. Cray Pointer 混用 (5 项)

| # | 场景 | 测试 |
|---|------|------|
| 165-169 | 基础/COMMON中/EQUIVALENCE/三者混用/F90混用 | `cray_pointer_*.f` ✅ |

## 13. 实参/形参不吻合 (7 项)

| # | 场景 | 测试 |
|---|------|------|
| 170-176 | 多余/不足/类型/标量数组/KIND/字符串/EXTERNAL | `arg_mismatch_*.f` ✅ |

## 14. 多文件 COMMON (4 项)

| # | 场景 | 测试 |
|---|------|------|
| 177-180 | 同布局/BLOCK DATA/不同布局/符号名 | `common_*multifile*.f` ✅ |
