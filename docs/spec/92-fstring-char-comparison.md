# 92 — fstring 与 char 比较运算符支持 (fstring_char_comparison)

## 问题描述

`test/func_in_if_cond.f` 测试案例的功能：
- 定义 `CHARACTER*20` 变量 `nosupport`
- 赋值 `'Piezo-electric'`
- 在 IF 条件中使用 `trim(nosupport) .ne. ' '` 判断是否为空字符串

生成 C++ 代码时，Fortran 单字符字符串字面量 `' '` 被正确转换为 C++ char 字面量 `' '`。但 `fstring<N>` 的 `trim()` 返回 `fstring<N>`，而 `fstring` 类只定义了 `operator==` / `operator!=` 参数为 `const fstring&` 和 `const char*`，没有定义 `char` 参数版本，导致编译错误：

```
error: no match for 'operator!=' (operand types are 'f2c::fstring<20>' and 'char')
```

## 修改方案

### runtime/fortran_string.h

- 为 `fstring<N>` 增加 `operator==(char)` 和 `operator!=(char)` 重载
- 语义：将单字符按 Fortran 字符串比较规则处理，即比较 `fstring` 的第一个字符是否等于 `c`，且后续所有字符均为空格（相当于将 `char` 视为长度为 1 的空格填充字符串）

## 影响评估

- 仅对 `fstring<N>` 增加了 `char` 参数的重载运算符
- 通过 `func_in_if_cond` 测试（PASS），Fortran 与 C++ 输出一致
- 向后兼容，不影响现有测试
