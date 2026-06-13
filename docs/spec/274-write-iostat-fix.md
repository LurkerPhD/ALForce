# fix: write_iostat — WRITE with IOSTAT specifier

## 问题描述

`test/write_iostat.f` 测试 Fortran 中 WRITE 语句的 `iostat=` 功能，包括：

1. 正常写入文件后检查 IOSTAT 是否为 0
2. 以只读方式打开文件后尝试写入，触发 I/O 错误并检查 IOSTAT 值
3. 子程序中使用 `rewind`、`read`（带 `iostat=`）循环读取文件内容

原 Fortran 代码：

```fortran
open(unit=unit, file=filename, status='replace', action='WRITE')
write(unit, *, iostat=io_stat) 'This is a test write.'
print *, "write iostat: ", io_stat

open(unit=unit, file=filename, status='old', action='READ', position='asis')
write(unit, *, iostat=io_stat) 'This is a test read.'
print *, "write2 iostat: ", io_stat
```

该测试在 Pipeline 转换阶段失败，被标记为 `convert` 类别。

## 修改方案

本案例无需修改代码 — 已有的运行时基础设施已完全支持 IOSTAT 功能：

1. **`iostat_var` 类** (`runtime/common.h:75`) — 模板绑定类，支持不同类型（`f2c_integer`、`f2c_i4` 等）的 IOSTAT 变量绑定
2. **`write_builder::iostat()`** (`runtime/write.h:1050`) — WRITE 语句的 IOSTAT 方法链
3. **`read_builder::iostat()`** (`runtime/io.h:412`) — READ 语句的 IOSTAT 方法链
4. **`open_builder::iostat()`** (`runtime/io.h:124`) — OPEN 语句的 IOSTAT 方法链
5. **ifort 兼容的 IOSTAT 值** (`runtime/write.h:1611-1613`) — 对只读文件执行写入时，ifort 返回 47，代码中通过 `F2C_COMPILER_IFORT` 宏区分编译器行为

代码生成器 (`codegen/generator.py`) 已正确处理 `write_unit` 中 `iostat` 子句，将其生成为 `f2c::write(unit).iostat(io_stat), ...` 形式。

本案例之前的失败可能是由于代码生成器特定场景下的 bug，该 bug 已在之前对 IOSTAT 相关案例的处理中被修复（参考 `docs/spec/19-read-iostat-build-fix.md`、`docs/spec/21-read-iostat-from-file-fix.md`、`docs/spec/22-read-rec-iostat-fix.md`、`docs/spec/100-iostat-type-mismatch.md`）。

## 变更文件

无 — 运行时和管道代码无需修改。

## 测试结果

```text
python3 run.py --int8 --real8 --clean write_iostat
...
Phase 5 Compare: 1/1 PASS
```

测试通过。生成的 C++ 代码中 IOSTAT 调用正确，输出与 ifort 基准一致。
