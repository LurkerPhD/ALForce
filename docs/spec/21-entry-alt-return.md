# ENTRY 语句与交替返回支持

## 概述

支持 `ENTRY` 语句，包括带交替返回参数的 ENTRY（如 `entry bar(*, *, a)`）和不带参数仅作为别名入口的 ENTRY（如 `entry foo2`）。

## 语法

```fortran
! 不带参数的 ENTRY（别名入口）
entry foo2

! 带交替返回参数的 ENTRY
entry bar(*, *, a)
```

## 语义

- ENTRY 语句在 Fortran 中为子程序/函数提供多个入口点
- **带参数的 ENTRY**：拥有自己的参数签名（含交替返回），执行从该入口点开始，直到下一个带标签的语句或子程序结束
- **不带参数的 ENTRY**：仅仅是主入口的别名，共享完全相同的函数体

## 转换规则

### 带参数的 ENTRY

对于 `entry bar(*, *, a)`：

1. 生成独立的 ABI 包装函数 `bar_()`，包含：
   - `int* _ret_label_N` 参数（对应交替返回 `*`）
   - `void* _p_a` 参数（对应普通参数）
   - 从父程序继承的类型声明
   - ENTRY 独有的函数体
2. `return expr` 的交替返回被转换为 `switch(expr) { case N: *_ret_label_N = N; }`

### 不带参数的 ENTRY

对于 `entry foo2`：

1. 生成简单的包装函数 `foo2_()`，直接调用父函数 `foo1_()`
2. 不提取函数体，父程序中所有语句被共享

## 实现文件

- `parser/parser.py`：`parse_entry()` 解析 ENTRY 语句为 Subroutine 节点；`_extract_entries()` 将子程序体中的 ENTRY 提取到 `entries` 字段
- `codegen/generator.py`：`_emit_subroutine_entry()` 生成 ENTRY 的 ABI 包装函数
- `semantic/analyzer.py`：注册 ENTRY 名称为可调用的子程序符号

## 测试案例

- `test/alter_return_in_entry.f`：交替返回 + ENTRY 组合
- `test/entry_and_format_label.f`：不带参数的别名 ENTRY
