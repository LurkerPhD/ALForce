# Fix: `subroutine_6` — CHARACTER*(*) substring assignment and fstring_view write support

## 问题描述

`subroutine_6.f` 包含 CHARACTER*(*) 参数的赋值和子串写入操作，原有 fstring_view 为只读视图，无法写回底层缓冲区，同时代码生成器在传递 CHARACTER*(*) 参数时传递了 fstring_view 对象的地址而非底层数据指针。

### 具体问题

1. **fstring_view 只读** — fstring_view 存储 `const char*`，不支持写入操作（`operator=`、子串赋值等）
2. **参数传递错误** — 代码生成器在将 CHARACTER*(*) 参数转发给另一个子程序时使用 `&var`，对于 fstring_view 类型给出的是包装对象的地址而非数据缓冲区地址
3. **缺少写入方法** — fstring_view 缺少 `write_substr()` 方法用于形如 `str(2:2)=cstr(1:1)` 的部分子串写入

## 修改方案

### 1. `deepf2c/runtime/fortran_string.h` — fstring_view 增强

- 将 `data_` 类型从 `const char*` 改为 `char*`
- 新增非 const `data()` 和 `operator()` 方法
- 新增 `assign()` 核心方法与 `operator=` 重载（fstring_view、char、const char*、std::string）
- 新增 `write_substr()` 方法（支持 char、const char*+length、std::string 三种来源）

### 2. `deepf2c/codegen/generator.py` — 代码生成修复

- 将 CHARACTER*(*) 参数恢复为 `static_cast<char*>` 而非 `static_cast<const char*>`
- 在传递 CHARACTER*(*) 参数给另一个子程序时，对 fstring_view 类型的变量使用 `.data()` 而非 `&var`

## 影响范围

- 涉及文件：`deepf2c/runtime/fortran_string.h`、`deepf2c/codegen/generator.py`
- 正向影响：所有 CHARACTER*(*) 参数的写入操作均可正常工作
- 回归风险：低 — 6 个相关的字符串/字符测试全部 PASS

## 状态

- [x] `subroutine_6.f` — PASS
- [x] `pass_character` — PASS
- [x] `character_assign` — PASS
- [x] `subroutine_2` — PASS
- [x] `subroutine_3` — PASS
- [x] `subroutine_4` — PASS
- [x] `subroutine_5` — PASS
- [x] `subroutine_7` — PASS
- [x] `subroutine_8` — PASS
- [x] `string_assign_to_slice` — PASS
