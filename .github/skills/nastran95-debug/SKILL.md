---
name: nastran95-debug
description: 'Debug Fortran 77 compilation errors, runtime crashes, and common pitfalls in NASTRAN-95. Use when: diagnosing build failures, analyzing runtime errors, understanding COMMON block mismatches, debugging Cray pointers, or investigating Fortran 77 legacy code issues.'
user-invocable: true
---

# NASTRAN-95: Fortran 77 Debugging

> ⚠️ NASTRAN-95 目录是只读的，禁止修改任何源文件。所有分析应以只读方式进行。

## 代码结构关键点

### Fixed-format Fortran 77 规则

| 列 | 用途 |
|----|------|
| 1 | 注释（`C` 或 `$`）或延续行标记 |
| 2-5 | 语句标签（可选） |
| 6 | 延续行标记（非空格/非零） |
| 7-72 | 实际代码 |
| 73-80 | 序号列（通常忽略） |

### 公共块（COMMON blocks）

NASTRAN-95 大量使用 INCLUDE 式公共块文件（`.COM` 文件），位于 `benchmarks/NASTRAN-95/mds/` 和 `benchmarks/NASTRAN-95/mis/` 中：

| 公共块文件 | 用途 |
|-----------|------|
| `ZZZZZZZ.COM` | 主开放核心数组 `IBASE(700000)` |
| `GINOX.COM` | GINO/数据库文件控制块 |
| `PAKBLK.COM` | 数据打包/解包块 |
| `NASNAMES.COM` | 文件名定义 |

**调试提示**：COMMON 块长度不匹配是 Fortran 77 中常见的运行时崩溃原因。检查跨文件引用同一 COMMON 块时各子程序中的声明是否一致。

### 子程序命名约定

| 前缀 | 功能 |
|------|------|
| `EMG*` | 单元矩阵生成 |
| `SDR*` | 应力数据恢复 |
| `IFP*` | 输入文件解析 |
| `OFP*` | 输出文件处理 |
| `DS*` | 数据集操作 |
| `DBM*` | 数据库管理 |
| `GP*` | 网格处理 |
| `SMA*` | 刚度矩阵组装 |

## 常见问题与诊断

### 1. 编译错误

```
Error: Rank mismatch in argument
```
- Fortran 77 不自动检查接口一致性，虚参类型/维度不匹配是常见问题
- 检查 CALL 语句的实参是否与子程序形参一致

### 2. Cray 指针问题

编译标志 `-fcray-pointer` 启用 Cray 指针语法（`POINTER (p, var)`）。如果遇到：
```
Error: Cray pointer declaration at (1) requires -fcray-pointer
```
确保编译时包含 `-fcray-pointer` 标志。

### 3. 运行时内存错误

- NASTRAN 通过 COMMON `/ZZZZZZ/` 中的 `IBASE` 数组管理内存
- 环境变量 `DBMEM` 和 `OCMEM` 控制数据库/核心内存大小（默认各 14MB）
- 内存不足时增加这两个值：`export DBMEM=28000000 OCMEM=28000000`

### 4. 输出差分比较失败

测试通过与 `demoout/` 中的参考输出做差分比较：
```bash
diff benchmarks/NASTRAN-95/inp/d01011a.inp.out benchmarks/NASTRAN-95/demoout/d01011a.out
```
常见差异原因：平台相关的浮点精度、时间戳、不同 gfortran 版本。

## 调试技巧

```bash
# 启用诊断输出（在 .inp 文件中添加 DIAG 语句）
DIAG 14,20

# 查看详细编译警告
gfortran -c -g -w -fno-range-check -fno-automatic -fcray-pointer -std=legacy -Wall file.f

# 运行时检查数组越界
gfortran -c -g -fbounds-check file.f
```

## 相关文档

- [AGENTS.md](../../../AGENTS.md) — 项目概览与约定
