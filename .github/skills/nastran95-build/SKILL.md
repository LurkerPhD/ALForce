---
name: nastran95-build
description: 'Build, test, and run NASTRAN-95 (Fortran 77 FEA program). Use when: compiling Fortran code, running make, executing test suite, debugging build failures, or running individual test cases.'
user-invocable: true
---

# NASTRAN-95: Build & Test

> ⚠️ NASTRAN-95 目录是只读的，禁止修改任何源文件。

## 前置条件

确保已安装以下工具：
- `gfortran`（Fortran 77 编译器）
- `make`、`ranlib`
- `autoconf`、`automake`、`aclocal`（如果 configure 不存在则需要）

## 构建流程

```bash
# 进入 NASTRAN-95 目录
cd benchmarks/NASTRAN-95

# 生成构建系统（如果 configure 不存在）
aclocal && automake --add-missing && autoconf

# 配置并编译
./configure && make

# 运行完整测试套件
make check
```

编译标志：`-g -w -fno-range-check -fno-automatic -fcray-pointer -std=legacy`

## 运行单个用例

```bash
./benchmarks/NASTRAN-95/bin/nastran.sh benchmarks/NASTRAN-95/inp/d01011a.inp
```

输出文件：`benchmarks/NASTRAN-95/inp/d01011a.inp.out`

## 常见构建问题

| 问题 | 原因 | 解决 |
|------|------|------|
| `gfortran: error: unrecognized command-line option '-fallow-invalid-boz'` | 旧版 gfortran | 编辑 `configure.ac` 中的相关检测（注意只读约束） |
| `configure: error: cannot find ranlib` | 缺少 `binutils` | `apt install binutils` |
| `make: gfortran: Command not found` | 未安装 Fortran 编译器 | `apt install gfortran` |
| 链接失败：undefined reference | 库顺序问题 | 重新运行 `make clean && make` |

## 测试文件位置

- 冒烟测试：`benchmarks/NASTRAN-95/test/`（3 个用例）
- 完整测试：`benchmarks/NASTRAN-95/inp/`（~140 个用例）
- 参考输出：`benchmarks/NASTRAN-95/demoout/`

## 测试运行器机制

测试通过环境变量传递文件路径：
- `FT05` = 输入文件，`FT06` = 输出文件
- `DBMEM=14000000`，`OCMEM=14000000`（内存设置）
- 详见 `benchmarks/NASTRAN-95/inp/testrunner.sh`
