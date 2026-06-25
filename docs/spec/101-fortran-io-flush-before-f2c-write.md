# 修复 Fortran/C++ 混合 I/O 的缓冲同步问题

## 问题描述

当 Fortran 代码和 C++ 代码（通过 deepf2c 生成）同时写入同一个输出单元（如 unit 6 = stdout）时，输出内容在文件中的顺序会发生错乱。这是因为：

- Fortran 运行时（gfortran）的 `WRITE(6, ...)` 使用其自己的内部缓冲区
- C++ 运行时的 `f2c::write(6, ...)` 使用 C 标准库的 `stdout` 缓冲区
- 两者都写入同一个文件描述符（fd 1），但各自独立缓冲

这导致在 NASTRAN-95 的 SOL 16 测试（T16-01-1A）中，ALG1 子程序（由 Fortran 调用）输出的气体常数出现在输出的错误位置。

## 修改

### `src/runtime/write.h`

在 `write()` 工厂函数中，在写入 C++ 数据之前，先调用 gfortran 的 `_gfortran_flush_i4()` 刷新指定单元的 Fortran 运行时缓冲区。该函数通过 weak symbol 声明，在未链接 gfortran 时自动解析为 NULL，不会影响纯 C++ 场景。

## 修改的文件

- `src/runtime/write.h` — 添加 `f2c_flush_fortran_unit()` 辅助函数，在 `write()` 前调用
