# fix: hollerith_format_and_call — Hollerith constants in FORMAT and CALL arguments

## 问题描述

测试用例 `test/hollerith.f` 生成 C++ 代码输出与 Fortran 基准不一致。Fortran 源代码如下：

```fortran
program prog
character*3 hols(4)
data hols /1hX,2hYz,3HPqR,4hSTuv/
10 format(1Ha,2hcD,3heFg,4hHijK,17hLMnOPqRstUvWxyZ@#,3h   ,1h$)
write(6, 10)
write(6, '(4(''['',a,'']''))') hols
call show(1hx, 1)
call show(2hUs, 2)
call show(3hPdW, 3)
call show(19hrTiTGBrDYtATTSwDkSw, 19)
end

subroutine show(hol, l)
character hol*(l)
write(6, '(3a)') '>', hol(1:l), '<'
end
```

Fortran 输出：
```
acDeFgHijKLMnOPqRstUvWxyZ@#   $
[X  ][Yz ][PqR][STu]
>x<
>Us<
>PdW<
>rTiTGBrDYtATTSwDkSw<
```

C++ 输出（修改前）：
```
%scDeFgHijKLMnOPqRstUvWxyZ@#   $[X  ][Yz ][PqR][STu]
><
><
><
><
```

三个问题需要修复：
1. **FORMAT 中的 Hollerith 常量**：`1Ha` 被解释为格式 `A` 编辑描述符，输出 `%s` 而非字面字符 `a`
2. **CALL 参数中的 Hollerith 常量**：`call show(1hx, 1)` 生成 `nullptr` 而非字符串临时变量
3. **`$` 错误抑制换行**：FORMAT 中 `1h$`（Hollerith 常量）的 `$` 被运行时错误地检测为 `$` 格式指定符，抑制了换行符

## 修改方案

### 1. `_convert_hollerith` 正则表达式贪婪匹配修复

`deepf2c/codegen/generator.py` 中 `_convert_hollerith()` 方法使用贪婪正则 `(\d+)h(.*)`，只匹配第一个 Hollerith 常量。`1Ha` 被替换为 `a`，然后 `a` 被运行时格式解析器解释为 `A` 编辑描述符（字符输出）。

修复方案：
- 当格式字符串包含逗号（混合编辑描述符 + Hollerith）时，跳过编译期转换，让运行时 `write.h` 的 `nH` 处理器处理
- 运行时 `fortran_format_to_printf` 在 `write.h` 第 703 行已正确支持 `nH` 格式，可直接处理原始格式字符串

### 2. CALL 参数 HOLLERITH → CHARACTER 修复

`deepf2c/codegen/generator.py` 第 8350 行中，当 HOLLERITH 字面量传递给 `CHARACTER*(*)` 参数时，进入 `char_star_param_indices` 分支生成 `nullptr` + 长度 0，导致子程序无法读取 Hollerith 内容。

修复方案：
- 添加 HOLLERITH 检测分支（`char_star_param_indices and lit_type == "HOLLERITH"`），生成正确类型和大小的 `f2c::fstring<N>` 临时变量，并传递正确的隐藏长度参数

### 3. 运行时 `$` 检测修复

`deepf2c/runtime/write.h` 第 1076 行，`write_builder` 构造函数扫描格式字符串中的 `$` 字符来决定是否抑制尾随换行符。`1h$` 中的 `$` 作为 Hollerith 常量内容被误检测为 `$` 格式指定符。

修复方案：
- 增强 `$` 检测逻辑：检查 `$` 前是否紧邻 `nH` 模式（数字 + H/h）。如果是，则 `$` 属于 Hollerith 常量内容，不应抑制换行符

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | `_convert_hollerith()` 改进为迭代替换模式，含逗号格式跳过转换；`_emit_call()` 添加 HOLLERITH→CHARACTER param 分支生成 `f2c::fstring<N>` |
| `deepf2c/runtime/write.h` | `write_builder` 构造函数 `$` 检测添加 Hollerith 上下文判断，避免误抑制换行符 |

## 生成代码效果

```cpp
// 修改前：CALL show(1hx, 1)
void* _f2c_arg_1 = nullptr;        // NULL 指针
f2c_integer _f2c_arg_2 = 1;
F2C_ABI_PROC(show)(_f2c_arg_1, &_f2c_arg_2, 0);  // 长度 0

// 修改后
f2c::fstring<1> _f2c_arg_1 = "x";   // 正确字符串
f2c_integer _f2c_arg_2 = 1;
F2C_ABI_PROC(show)(&_f2c_arg_1, &_f2c_arg_2, 1);  // 正确长度 1
```

```cpp
// 修改前：WRITE 格式字符串
f2c::write(6, "(a,2hcD,3heFg,...)");  // 1Ha→a（被解析为 A 格式）
// 输出：%scDeFgHijK...   （无换行）

// 修改后
f2c::write(6, "(1Ha,2hcD,3heFg,...,1h$)");  // 保留原始格式
// 输出：acDeFgHijK...$   （正确的字面字符 + 换行）
```

## 影响范围

- 不影响已有 PASS 测试（已验证 add_reals, array_ops, format_pe, hollerith_data, hollerith_literal, hollerith_disruptor, hollerith_space, const_char2char 等 9 个用例全部 PASS）
- 涉及格式字符串中的 Hollerith 常量、CALL 参数中的 Hollerith 字面量、运行时 `$` 检测逻辑
- `hollerith_repeat` 在修改前后均为 DIFF（预存问题）

## 测试结果

```text
$ python3 run.py --fc ifort --int8 --real8 --clean --run diff hollerith --compare-mode live

Phase 5: Run & compare (1 tests)
    [1/1] PASS hollerith
```

回归测试：
```text
$ python3 run.py --fc ifort --int8 --real8 --clean --run diff add_reals array_ops format_pe hollerith hollerith_data hollerith_literal hollerith_disruptor hollerith_space const_char2char

Phase 4: Run & compare (9 tests)
    [1/9] PASS add_reals
    [2/9] PASS array_ops
    [3/9] PASS format_pe
    [4/9] PASS hollerith
    [5/9] PASS hollerith_data
    [6/9] PASS hollerith_literal
    [7/9] PASS hollerith_disruptor
    [8/9] PASS hollerith_space
    [9/9] PASS const_char2char
```
