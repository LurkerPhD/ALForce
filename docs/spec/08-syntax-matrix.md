# DeepF2C — 语法覆盖矩阵

> 本文件列出 Fortran 77/90 语法特性及其当前 C++ 等效实现方案。
> 当前仓库含 **648 个 Fortran 测试源文件**。矩阵状态以代码实现为准，而不是目标路线图。
>
> 状态: ✅ 已实现/有测试 | 🔶 部分实现或生成有限 | ⬜ 未实现/仅目标

## 1. F77 程序单元 (9 项)

| # | 特性 | C++ 等效 | 测试 |
|---|------|---------|------|
| 1 | `PROGRAM` | `int main()` | 多文件 ✅ |
| 2 | `SUBROUTINE` | `extern "C" void sub_(void* ...)` | ✅ |
| 3 | `FUNCTION` | 隐藏 `_result` + `void*` 参数 | ✅ |
| 4 | `BLOCK DATA` | AST 可解析，COMMON 初始化生成有限 | 🔶 |
| 5 | `ENTRY` | AST 节点存在，当前生成有限 | 🔶 |
| 6 | 语句函数 | 当前解析/生成有限 | 🔶 |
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
| 85-95 | MODULE/USE/ONLY/重命名/PRIVATE/CONTAINS/INTERFACE/GENERIC/OPERATOR | 词法/部分 AST 入口存在，C++ `namespace`/`using`/泛型生成未完整落地 |

## 7. F90 类型增强 (10 项)

| # | 特性 | C++ |
|---|------|-----|
| 96-105 | KIND/TYPE/SEQUENCE/成员访问/默认初始化/数组/嵌套/LEN | KIND/CHAR LEN 部分解析；派生类型/成员访问生成未完整落地 |

## 8. F90 数组增强 (14 项)

| # | 特性 | C++ |
|---|------|-----|
| 106-119 | 假定形状/自动数组/ALLOCATABLE/ALLOCATE/切片/构造器/数组运算/内在函数/RESHAPE/WHERE/FORALL | 运行时具备数组描述符和数组内建函数；解析/生成按案例部分覆盖，复杂形状和全量 WHERE/FORALL 仍有限 |

## 9. F90 过程增强 (11 项)

| # | 特性 | C++ |
|---|------|-----|
| 120-130 | INTENT/OPTIONAL/RECURSIVE/PURE/ELEMENTAL/内部过程/SAVE | 词法可识别多数属性；声明属性多为跳过/记录，生成语义有限 |

## 10. F90 指针 (7 项)

| # | 特性 | C++ |
|---|------|-----|
| 131-137 | POINTER/TARGET/`=>`/NULLIFY/ASSOCIATED/指针数组/Cray Pointer | `POINTER` 作为声明入口可解析，完整 F90 指针语义和 Cray Pointer 生成需按测试继续补齐 |

## 11. F90 控制流 + I/O + 其他 (27 项)

| # | 特性 | C++ |
|---|------|-----|
| 138-144 | SELECT CASE/命名 EXIT CYCLE/无限 DO | AST 节点存在；当前生成器主要覆盖 IF/DO/GOTO/CYCLE/EXIT，SELECT CASE 生成有限 |
| 145-154 | ADVANCE/SIZE/EOR/NML/STREAM/POS/ACTION/DELIM/PAD/ROUND | I/O specifier 多数可解析；`ADVANCE='NO'`、OPEN 参数等部分生成，完整语义有限 |
| 155-164 | 自由格式/注释/续行/分号/空 DO/STRUCTURE/VOLATILE/Hollerith/十六进制 | 自由/固定格式、注释、续行、Hollerith、十六进制词法支持；STRUCTURE/VOLATILE 生成有限 |

## 12. Cray Pointer 混用 (5 项)

| # | 场景 | 测试 |
|---|------|------|
| 165-169 | 基础/COMMON中/EQUIVALENCE/三者混用/F90混用 | 有测试文件；当前解析/生成按案例覆盖，非标准完整语义仍需验证 🔶 |

## 13. 实参/形参不吻合 (7 项)

| # | 场景 | 测试 |
|---|------|------|
| 170-176 | 多余/不足/类型/标量数组/KIND/字符串/EXTERNAL | `void*` 接口用于容忍类型不匹配；实参数量和复杂字符串/EXTERNAL 场景仍需按案例验证 🔶 |

## 14. 多文件 COMMON (4 项)

| # | 场景 | 测试 |
|---|------|------|
| 177-180 | 同布局/BLOCK DATA/不同布局/符号名 | COMMON 变量可在文件作用域生成；跨文件 COMMON 合并在语义分析中仍是简化/预留实现 🔶 |
