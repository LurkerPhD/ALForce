# 修复 A 格式 Aw 输出中 NUL 字节被误判为空白字符的问题

## 问题描述

Fortran 的 A 格式（A4/A8）将数值变量的原始字节作为字符写入内部文件。
当数值（如 float=1.0）的低位字节包含 NUL（0x00）时，A4 写入会生成包含 NUL
字节的 CHARACTER 变量。

DeepF2C 运行时的 `write.h` 中，Aw 格式输出计算字符串有效长度 `_blen` 时，
同时剥离了尾部空格（0x20）和 NUL 字节（0x00），使得 NUL 数据被当作空白填充
丢弃。

同时，`io.h` 中 A 格式 READ 到数值变量时，当格式宽度 `w > sizeof(T)` 时，
Fortran 语义要求右对齐（取字段的最右侧 sizeof(T) 字节），而原始实现取了
左侧字节。

## 修改文件

- `src/runtime/write.h` — Aw 格式输出时，不剥离尾部 NUL 字节
- `src/runtime/io.h` — 整数/浮点 A 格式 READ 时，对 `w > sizeof(T)` 做右对齐

## 测试案例

`tests/a42a8_multi_entry.f` — 测试 a42a8 的多 ENTRY 子程序，
通过 A4/A8/BCD 各种格式转换验证 CHARACTER 内部文件的读写正确性。
