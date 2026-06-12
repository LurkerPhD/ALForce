# 子程序交叉调用与 CHARACTER 参数传递 (subroutine_4)

## 概述

`test/subroutine_4.f` 测试子程序之间的交叉调用，子程序同时具有 CHARACTER 和 INTEGER 参数。该测试验证了：
- `subroutine sub1(letter, num)` — CHARACTER + INTEGER 参数
- `subroutine sub2(letter, num)` — 调用 sub1 的中间子程序
- `call sub2('x', num)` — 主程序调用带字符字面量的子程序
- 条件分支中对 num 的累加运算

## 问题

该案例之前标记为 C++ 编译失败，存在以下问题：

### Parser 层面
**问题**：`_parse_remaining_into_body()` 在处理 implied program 主体时遇到 `SUBROUTINE`/`FUNCTION`/`PROGRAM` 关键字后没有提前退出，而是尝试将它们作为普通语句解析。由于这些关键字不在 `parse_statement()` 的识别分支中，返回 `None` 并被跳过。结果：
- 子程序 `sub1` 和 `sub2` 的语句块被错误地归入 `implied_program` 节点
- 代码生成器收到 4 个 `Program(implied_program)` 节点，每个生成一个 `main()` 函数
- 子程序体中的函数调用（`call sub1`）被标记为 "undefined subroutine — skipped"

**修复**：在 `_parse_remaining_into_body()` 中添加对 `SUBROUTINE`/`FUNCTION`/`PROGRAM`/`MODULE`/`BLOCK` 关键字的检查，遇到时立即退出当前程序单元主体解析，让主 `parse()` 循环创建正确的节点类型。

### Codegen 层面

#### 问题 2：空 implied_program 生成多余的 main() 函数
**修复**：在 `_emit_unit()` 中跳过 `name == "implied_program"` 的 `Program` 节点。

#### 问题 3：裸 CHARACTER 前向声明错误添加隐藏长度参数
在生成子程序前向声明时，对于 `CHARACTER letter`（未指定长度，默认为 CHARACTER\*1），声明中错误添加了 `f2c_integer _f2c_len_letter` 隐藏参数，但函数定义中并未包含该参数，导致参数数量不匹配的编译错误。

**修复**：将判断条件从 `if _cl <= 0` 改为 `if _cl < 0`，只有 `CHARACTER*(*)`（`length = -1`）才需要隐藏长度参数。

#### 问题 4：参数被错误检测为外部函数回调
在 `_emit_subroutine()` 中，外部函数回调参数检测的第二个条件过于宽泛：只要一个参数作为参数传递给其他调用，就被归类为外部函数回调。这导致 `sub2` 的 `num` 参数被标记为回调，从而不生成类型转换代码，导致 `num` 变量未定义。

**修复**：移除过于宽泛的第二个检测条件（`pname_low in call_arg_names`），保留仅在参数名实际作为函数调用目标时才判断为回调的逻辑。

#### 问题 5：CHARACTER 参数类型转换错误
在生成函数调用时，代码生成器检查形参与实参的类型是否匹配。`_c_type("CHARACTER")` 返回 `"char"`，但实际子程序定义使用 `f2c::fstring<1>`。当 `sub2` 中 `f2c::fstring<1>` 类型的 `letter` 传递给期望 `"char"` 的 `sub1` 时，生成了错误的 `static_cast<char>(letter)`。

**修复**：在类型不匹配检查中跳过 `expected_ctype == "char"` 的情况，因为 CHARACTER 参数通过 `void*` ABI 兼容 `f2c::fstring<N>`。

### 编译层面
**问题**：Fortran 代码中 `num` 是隐式变量，首次使用通过 `call sub2('x', num)` 作为实参传递，内部子程序 `sub1` 读取未初始化的 `num` 后做加法，产生垃圾值，`(i2)` 格式输出 `**`。C++ 版本零初始化 `num = {0}`，输出确定值 `11`/`13`，导致输出对比不一致。

**修复**：在 `test/CMakeLists.txt` 的 Fortran 编译参数中添加 `-finit-local-zero`，使 gfortran 也零初始化局部变量，与 C++ 行为一致。

## 文件变更

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | `_parse_remaining_into_body()` 增加 SUBROUTINE/FUNCTION/PROGRAM/MODULE/BLOCK 关键字退出 |
| `deepf2c/codegen/generator.py` | `_emit_unit()` 跳过 implied_program；前向声明隐藏长度参数条件修正；外部函数检测移除宽泛条件；CHARACTER 参数类型转换跳过 |
| `test/CMakeLists.txt` | Fortran 编译参数添加 `-finit-local-zero` |
| `PROGRESS.md` | `subroutine_4` 从 build 移至 PASS，统计表更新 |

## 状态

- Fortran 编译: ✅ PASS
- C++ 转换: ✅ PASS
- C++ 编译: ✅ PASS
- 输出对比: ✅ PASS
