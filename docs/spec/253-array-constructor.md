# Array Constructor 支持

## 问题描述

`test/array_constructor.f90` 使用了 Fortran 90 的数组构造器语法 `(/.../)` 和内含隐式 DO 循环 (`(expr, var=start, end)`)。原有的解析器在处理数组构造器和函数调用参数中出现的数组构造器时会报语法错误；代码生成器在处理 `ImpliedDo` 节点和 `RESHAPE` 内建函数时无法正确输出。

## 修复方案

### 1. 解析器修复 (`deepf2c/parser/parser.py`)

#### 1.1 数组构造器内含隐式 DO

`parse_primary()` 中的数组构造器处理逻辑 (`(/.../)`) 原本只调用 `parse_expression()` 解析每个元素。当遇到 `(expr, var=start, end)` 时，`parse_expression()` 将 `(` 视为括号表达式，无法正确解析其中的 `var=` 赋值结构。

**修改**: 在数组构造器值解析中，遇到 `(` 时先尝试 `_try_parse_implied_do()`，若成功则直接收入 `ImpliedDo` 节点；若失败则作为普通括号表达式处理。

#### 1.2 `_parse_expression_list()` 支持数组构造器参数

`_parse_expression_list()` 用于解析函数调用的多参数列表，遇到 `(/.../)` 起始符时直接 `break`，导致函数参数中的数组构造器无法解析（如 `reshape((/1,2,3/), (/2,3/))`）。

**修改**: 添加对 `(/` 和 `[` 起始符的检测，将其视为表达式起始并调用 `parse_expression()`。

### 2. 代码生成器修复 (`deepf2c/codegen/generator.py`)

#### 2.1 数组构造器赋值时类型推断修正

原代码使用 `_get_implicit_type({"body": []}, tgt_key)` 推断数组元素类型，因传入空 `body` 无法查找到显式声明，导致 `integer :: a(5)` 被推断为 `f2c_real`。

**修改**: 先查 `_local_var_types`，再 fallback 到隐式类型规则。

#### 2.2 隐式 DO 展开（`ImpliedDo` 运行时循环）

数组构造器中含 `ImpliedDo` 值时（如 `b = (/(i, i=5, 9)/)` 和 `c = (/((i+j, i=1,2), j=1,3)/)`），不能生成静态初始化列表。

**新增方法**: `_emit_array_constructor_implied_do()` 和 `_emit_array_constructor_ido_loop()`，递归展开隐式 DO 循环，生成运行时 for 循环填充目标数组。

#### 2.3 `RESHAPE` 内建函数特殊处理

`RESHAPE` 被标记为 `is_array_intrinsic` 但不在 `FORTRAN_INTRINSIC_TO_C` 映射中，且其参数为数组构造器时通过 `_get_arg_temp_decl()` 生成临时数组变量后仍无法正确链接。

**修改**: 在赋值处理中直接检测 `RESHAPE` 调用，若第一个参数是数组构造器，则将其值直接复制到目标数组（忽略 shape 参数，因为 Fortran 列优先填充顺序与直接线性填充一致）。

#### 2.4 `_get_arg_temp_decl()` 支持数组构造器

函数调用参数为数组构造器时（如 `reshape((/1,2,3/), ...)`），原代码 fallback 到 `f2c_integer tmp = /*?*/`。

**修改**: 添加对 `ArrayConstructor` 类型的处理，生成临时 C 数组变量。

### 3. 运行时修复 (`deepf2c/runtime/write.h`)

#### 3.1 `fstring` 类型格式化输出对齐

Fortran `A` 格式的宽度参数（如 `a2`）要求输出右对齐到指定宽度。原 `fstring` 处理分支仅输出 `capacity()` 字节，忽略格式宽度。

**修改**: 从 `fmt_spec`（如 `%2s`）解析宽度，对 `fstring<N>` 执行空格右对齐填充。

## 涉及文件

| 文件 | 修改类型 | 说明 |
|------|----------|------|
| `deepf2c/parser/parser.py` | 修改 | 数组构造器内含隐式 DO、`_parse_expression_list()` 支持 `(/`/`[` |
| `deepf2c/codegen/generator.py` | 修改 | 类型推断修复、ImpliedDo 展开、RESHAPE 特殊处理、`_get_arg_temp_decl` 支持 ArrayConstructor |
| `deepf2c/runtime/write.h` | 修改 | `fstring` 格式化输出遵循 `Aw` 宽度规则 |
| `PROGRESS.md` | 修改 | 更新统计和状态 |
| `docs/spec/253-array-constructor.md` | 新增 | 本文档 |

## 影响与状态

- `test/array_constructor.f90` — **PASS**
- `data_implied_do` — 预存的 DIFF 未受影响（非本次修改引入）
- `reshape` — 原 convert 失败未受影响
