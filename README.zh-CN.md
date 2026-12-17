# ALForce

ABI 级 Fortran 到 C++17 转译器，提供双向二进制兼容能力，用于 Fortran 77–2008 工程代码的渐进式现代化迁移。

[![PyPI version](https://img.shields.io/pypi/v/alf2c.svg)](https://pypi.org/project/alf2c/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/LurkerPhD/ALForce/blob/master/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![C++17](https://img.shields.io/badge/C%2B%2B-17-blue.svg)](https://isocpp.org/)
[![Fortran](https://img.shields.io/badge/Fortran-F77%E2%80%93F2008-blue.svg)](https://fortran-lang.org/)

[English](README.md) | 中文

---

## 🧭 什么是 ALForce

**ALForce**（**A**BI **L**evel **FOR**tran **C**pp **E**quivalencer）是一个 ABI 级 Fortran 到 C++17 转译器与渐进式迁移工程。与要求“一次性全量重写”的语法翻译工具不同，ALForce 生成的 C++ 目标文件与 `gfortran`/`ifort` **二进制双向兼容**，支持大型工业 Fortran 代码库按文件逐步迁移，并在转译全链路保留 `#ifdef` 预处理分支。

科学计算领域沉淀了数十年的 Fortran 遗留代码。这些代码是经过行业反复验证的数值算法资产，却难以融入现代工程生态——三方库、测试工具链、静态分析、人才供给、团队建设都偏向 C++/现代语言。历史上数家头部 CAE 公司都曾尝试进行 Fortran 代码现代化，按目前结果来看均未能真正落地（当然这些方案往往是基于当年软件工程最新设计的重构级别的重写，并非仅仅是等价转译）。

本项目的出发点是：**获得一种风险可控的增量式 Fortran 现代化方案**——它不会试图把过程式 Fortran 自动改写成面向对象或函数式代码，但至少在保证行为完全一致的前提下，通过渐进式切换到现代 C++ 生态获得工程红利。

---

## 📦 核心转译器（`alf2c`）与完整仓库（开发 Harness）

**本仓库既是 `alf2c` 核心 Fortran→C++17 转译器，也是用于构建、验证与持续演进该转译器的完整开发 Harness。** [`pyproject.toml`](pyproject.toml) 在打包边界上将面向终端用户的转译器包与仓库侧工程 Harness 清晰隔离：

| 层级 / 范围                        | 内容与安装方式                                                                                                                                                                                                                                                                                                            | Python 依赖                                                                                 | 适用对象                                          |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------- |
| **核心转译器（`alf2c`）**  | 从 [`src/alforce/`](src/alforce/) 与 24 个头文件式 C++17 运行时库（[`src/alforce/runtime/`](src/alforce/runtime/)）打包发布至 PyPI，提供 `alforce` / `alf2c` CLI（`pip install alf2c`）。                                                                                                                         | 仅依赖 `PyYAML>=6.0`（**不依赖** Temporal、Textual、MCP 或任何 Agent 运行时）。     | 将 Fortran 工程增量迁移至 C++17 的终端用户。      |
| **开发 Harness（完整仓库）** | 与 [`src/alforce/`](src/alforce/) 并行存在于本仓库的 [`tests/`](tests/)、[`scripts_v2/`](scripts_v2/)、[`configs/`](configs/) 与 `ALCorpora/`（`pip install -e ".[dev,orchestration]"`），覆盖双编译回归套件、PDD/EDD/TDD Temporal 工作流、Textual `watch` 看板、确定性 Monitor 与 `alforce-supervisor` MCP。 | 隔离在 [`pyproject.toml`](pyproject.toml) 的可选分组 `[dev]` 与 `[orchestration]` 中。 | 转译器开发者、语料基准维护者与自治 EDD/TDD 闭环。 |

---

## ✨ 核心特性

- **双向 ABI 兼容**：通过自带的头文件式 C++17 运行时库（[`src/alforce/runtime/`](src/alforce/runtime/)），生成的 C++ 目标文件可直接与 `gfortran` 或 `ifort` 编译的 Fortran 目标文件链接互调，支持跨语言调用、模块全局变量、`COMMON` 块、`CHARACTER` 隐藏长度及备用返回。
- **分支感知（保留 `#ifdef`）转译**：借助 `GuardArena` 与 branch-aware IR（`SourceProgram` -> `BoundProgram`），在解析、语义分析与 C++ 生成全链路保留 `#if` / `#ifdef` / `#elif` / `#else` 预处理分支，使同一份生成 C++ 代码可覆盖 MPI、OpenMP、精度与平台宏等多种构建配置，而非被锁死在单一预处理结果上。
- **渐进式迁移与安全回退**：支持按单文件、模块或目录逐步替换。暂不支持的单元可保留 Fortran 原样，通过 `fallback` 机制无缝参与混合构建。
- **广泛的标准与历史方言覆盖**：支持固定格式 F77 与自由格式 F90/F95/F2003/F2008，以及实参数量/类型不匹配、`IMPLICIT` 隐含类型、`EQUIVALENCE`、多入口 `ENTRY`、Cray 指针等工业常见写法。
- **12 个真实 Fortran 语料全量验证**：在工业级 CAE、核物理、数值优化、线性代数、科学计算与现代 OOP Fortran 项目上完成 100% 全量 C++ 转译与输出一致性验证。

---

## 🚀 快速开始（使用 `alf2c` 转译器）

从 PyPI 仅安装核心转译器与头文件运行时（`alforce` 与 `alf2c` 为等价命令别名，唯一运行依赖为 `PyYAML>=6.0`）：

```bash
pip install alf2c
```

单文件转译与编译：

```bash
alforce hello.f90 -o out
g++ -std=c++17 -O2 -fno-strict-aliasing -DF2C_ABI_GFORTRAN -I out out/hello.cpp -o out/a.out
./out/a.out
```

多文件工程并自动生成 `CMakeLists.txt`：

```bash
alforce src/ -o out --emit-cmake
cmake -S out -B out/build && cmake --build out/build
```

基于既有构建的 `compile_commands.json`（推荐用于真实多文件工程）：

```bash
# 由既有构建导出 compile_commands.json（例如 CMake 或 bear）
cmake -S . -B build -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
alforce --compile-commands build/compile_commands.json -o out --emit-cmake
```

[`src/alforce/compile_commands.py`](src/alforce/compile_commands.py) 会直接读取每个文件的源文件路径、编译器身份（`gfortran`/`ifort`/`ifx`）、`-I` 头文件搜索路径、`-D`/`-U` 宏定义、`-i8`/`-r8` 默认位宽、`-fno-automatic`/`-finit-local-zero`、固定/自由格式及模块目录，无需单独维护转译清单。

---

## 💡 示例

输入 Fortran 子程序（`axpy.f90`）：

```fortran
subroutine axpy(n, a, x, y)
  integer, intent(in) :: n
  double precision, intent(in) :: a, x(n)
  double precision, intent(inout) :: y(n)
  integer :: i
  do i = 1, n
    y(i) = y(i) + a * x(i)
  end do
end subroutine axpy
```

ALForce 生成的 ABI 兼容 C++17 代码（`axpy.cpp`）：

```cpp
#include "runtime/common.h"
#include "runtime/abi_mangle.h"
#include "axpy.h"

extern "C" {
void F2C_ABI_PROC(axpy)(void* _p_n, void* _p_a, void* _p_x, void* _p_y) {
    const f2c_i4 n = *static_cast<f2c_i4*>(_p_n);
    const f2c_r8 a = *static_cast<f2c_r8*>(_p_a);
    auto x = f2c::view<f2c_r8>(_p_x, n);
    auto y = f2c::view<f2c_r8>(_p_y, n);
    f2c_i4 i = {0};
    for (i = 1; i <= n; ++i) {
        y(i) = y(i) + a * x(i);
    }
    return;
}
} // extern "C"
```

编译后的 C++ 目标文件无需胶水层，即可直接与 `gfortran` 或 `ifort` 编译的 Fortran 调用方或被调方链接运行。

---

## 🏆 已验证的真实语料

ALForce 已在以下 12 个真实 Fortran 项目上完成 100% 全量 C++ 转译与原 Fortran 基准输出一致性验证：

| 项目 | Fortran 标准 | 文件 / 编译单元 | 代码行数（Fortran） | 验证结果 | 源码链接 |
| :--- | :--- | ---: | ---: | :--- | :--- |
| **Reference-LAPACK（含 BLAS）** | F77 / F90 / F95 | 3,305 文件（6,794 单元） | 1,449,084 | 215/215 PASS（544 万+ 自校验项） | [Reference-LAPACK](https://github.com/Reference-LAPACK/lapack) |
| **NASTRAN-95** | F77 | 1,831 文件 | 415,254 | 132/132 PASS | [nasa/NASTRAN-95](https://github.com/nasa/NASTRAN-95) |
| **MYSTRAN** | F90 / F95 | 1,964 文件 | 273,427 | 488/488 PASS | [MYSTRAN/MYSTRAN](https://github.com/MYSTRAN/MYSTRAN) |
| **NJOY2016** | F77 / F90 / F95 | 39 单元 | 119,798 | 87/87 PASS | [njoy/NJOY2016](https://github.com/njoy/NJOY2016) |
| **Wannier90** | F90 / F95 / F2003 | 39 单元 | 59,131 | 101/101 PASS | [wannier-developers/wannier90](https://github.com/wannier-developers/wannier90) |
| **ARPACK-NG** | F77 / F90 | 99 单元 | 37,859 | 10/10 PASS | [opencollab/arpack-ng](https://github.com/opencollab/arpack-ng) |
| **PRIMA** | F2008 / C 绑定 | 71 单元 | 30,581 | 20/20 PASS | [libprima/prima](https://github.com/libprima/prima) |
| **json-fortran** | F2008 / OOP | 59 文件 | 26,076 | 55/55 PASS | [jacobwilliams/json-fortran](https://github.com/jacobwilliams/json-fortran) |
| **toml-f** | F2008 / OOP | 53 文件 | 23,442 | 6/6 PASS | [toml-f/toml-f](https://github.com/toml-f/toml-f) |
| **bspline-fortran** | F2008 / OOP | 15 单元 | 21,006 | 9/9 PASS | [jacobwilliams/bspline-fortran](https://github.com/jacobwilliams/bspline-fortran) |
| **fftpack** | F77 / F90 | 74 单元 | 8,094 | 14/14 PASS | [fortran-lang/fftpack](https://github.com/fortran-lang/fftpack) |
| **test-drive** | F2008 / OOP | 5 文件 | 5,168 | 3/3 PASS | [fortran-lang/test-drive](https://github.com/fortran-lang/test-drive) |

更多已通过 PDD 准入并处于 EDD 扩充队列中的语料见 [docs/project/corpus-expansion-plan.md](docs/project/corpus-expansion-plan.md)。性能评测方法详见 [docs/performance.md](docs/performance.md)。

---

## 🛠️ 在本仓库中开发与验证（开发 Harness）

若要参与 `alf2c` 开发、运行双编译回归测试，或在仓库内使用 PDD/EDD/TDD 自动化闭环与监控看板，可按需安装可选依赖组：

```bash
# 1. 核心转译器 + 测试与静态门禁（pytest / ruff / mypy / vulture / bandit / import-linter）
pip install -e ".[dev]"

# 2. 完整开发 Harness（含 Temporal 编排、Textual watch 看板、Monitor 与可观测依赖）
pip install -e ".[dev,orchestration]"
```

### 环境要求

- **Python** 3.12+
- **C++ 编译器**：`g++` 8+ 或 `clang++`（支持 C++17）。编译生成 C++ 时需传入 `-fno-strict-aliasing`、`-DF2C_ABI_GFORTRAN` 或 `-DF2C_ABI_IFORT`（自动推导 `F2C_FC_*`），若未链接 OpenBLAS 则传入 `-DF2C_NO_BLAS`。
- **Fortran 编译器**：`gfortran` 或 `ifort`（用于双侧验证）
- **CMake** 3.16+ 与 **Ninja**（用于 `scripts_v2/test.py`）

### 转译代码

```bash
# 转换单个 Fortran 文件（默认输出至 .f2c_output/）
python3 scripts_v2/run_pipeline.py path/to/source.f

# 转换整个目录
python3 scripts_v2/run_pipeline.py src/fortran/

# 直接读取标准 compile_commands.json 构建数据库进行转译
python3 scripts_v2/run_pipeline.py --compile-commands build/compile_commands.json -o out

# 只解析，不生成 C++
python3 scripts_v2/run_pipeline.py src/ --to-step parse

# 对齐目标 Fortran 编译器选项（-i8、-r8、-fno-automatic）
python3 scripts_v2/run_pipeline.py src/ --int8 --real8 --fno-automatic

# 查看流水线状态
python3 scripts_v2/run_pipeline.py --status
```

### 运行测试

```bash
# 运行端到端双编译比对测试（默认：gfortran + ifort × i4 + i8）
python3 scripts_v2/test.py run

# 指定编译器、整型位宽或过滤条件
python3 scripts_v2/test.py run --fc gfortran -i 4
python3 scripts_v2/test.py run add_reals array_ops
python3 scripts_v2/test.py run --filter common

# 运行 Python 单元测试
pytest tests/unit/
```

---

## 🏗️ 架构概览

### 流水线结构

命令行入口（[`src/alforce/pipeline.py`](src/alforce/pipeline.py)）执行 7 步流水线：

```text
discover -> survey -> preproc -> parse -> fallback -> transpile -> package
```

`preproc -> parse -> transpile` 采用 `SourceEventBundle`、`SourceTokenDAG` 与 `SourceProgram` 内存直传。在 `transpile` 阶段内部，统一的 `ProductionMachine(UnitKernel)` 解析器对接 **16-pass branch-aware 管线**（[`src/alforce/passes/pipeline_def.py`](src/alforce/passes/pipeline_def.py)），并通过 `.f2cmod` 模块序列化支持按依赖层拓扑并行转译：

```text
Fortran (.f/.f90) -> ProductionMachine(UnitKernel) -> SourceProgram -> [16-pass branch-aware pipeline] -> BoundProgram -> CppIR -> C++17
```

### 关键机制

- **分支感知 IR 与代码生成**：所有 `#if` / `#ifdef` / `#elif` / `#else` 预处理分支均作为一等守卫条件保留在 `GuardArena`（`SourceProgram` -> `BoundProgram`）中，支持按配置域做符号与类型消解，并在 C++ 侧保留条件编译分支而不丢弃非激活分支。
- **名称修饰**：[`src/alforce/runtime/abi_mangle.h`](src/alforce/runtime/abi_mangle.h) 中的 `F2C_ABI_PROC(name)` 与 `F2C_ABI_MODULE(mod, name)` 为 `-DF2C_ABI_GFORTRAN`（`foo_`、`__bar_MOD_foo`）和 `-DF2C_ABI_IFORT`（`foo_`、`bar_mp_foo_`）发射等价链接符号。
- **ABI 边界擦除与整洁调用降级**：`extern "C"` 入口统一接收 `void*` 并在过程开头恢复强类型引用；符合条件的调用点通过 `f2c::abi_call(...)` 传参，消除调用点 `f2c_arg(...)` 强转与显式尾随字符串长度噪声。
- **模块分层**：模块变量与过程遵循“谁定义、谁出声”，避免混编链接时重复符号定义。
- **`COMMON` / `EQUIVALENCE` 与多入口 `ENTRY`**：共享 `COMMON` 块通过 `f2c::common_ref<T>`、`f2c::alias` 与 `f2c::alias_arr` 按精确字节偏移访问；多 `ENTRY` 子程序收敛为单份 `static _f2c_impl_<proc>` 加轻量 `extern "C"` 转发桩。

### 仓库结构

| 目录                                                                                       | 所属层                 | 职责                                                                                                 |
| ------------------------------------------------------------------------------------------ | ---------------------- | ---------------------------------------------------------------------------------------------------- |
| [`src/alforce/lexer/`](src/alforce/lexer/), [`src/alforce/parser/`](src/alforce/parser/) | 核心转译器 (`alf2c`) | 固定格式（`.f`）与自由格式（`.f90`）词法分析及统一 `ProductionMachine(UnitKernel)` 解析        |
| [`src/alforce/hir/`](src/alforce/hir/)                                                    | 核心转译器 (`alf2c`) | Branch-aware `SourceProgram` / `BoundProgram`、`GuardArena` 与语义封存结构                     |
| [`src/alforce/passes/`](src/alforce/passes/)                                              | 核心转译器 (`alf2c`) | 16 个分析、消解与降级 Pass（`pipeline_def.py`）                                                    |
| [`src/alforce/lowering/`](src/alforce/lowering/)                                          | 核心转译器 (`alf2c`) | `BoundProgram` -> `CppIR` 降级（表达式、语句、调用、I/O、`COMMON`/`EQUIVALENCE`、`ENTRY`） |
| [`src/alforce/cpp_ir/`](src/alforce/cpp_ir/)                                              | 核心转译器 (`alf2c`) | `CppIR` 节点、类型、变换与 C++17 发射器                                                            |
| [`src/alforce/abi/`](src/alforce/abi/)                                                    | 核心转译器 (`alf2c`) | 调用约定、`.f2cmod` 序列化、名称修饰与类型映射                                                     |
| [`src/alforce/pipeline.py`](src/alforce/pipeline.py), [`compile_commands.py`](src/alforce/compile_commands.py) | 核心转译器 (`alf2c`) | CLI 主入口、7 步批处理调度与 `compile_commands.json` 逐文件编译参数提取 |
| [`src/alforce/runtime/`](src/alforce/runtime/)                                            | 核心转译器 (`alf2c`) | 24 个头文件式 C++17 运行时库（随 `alf2c` 一起发布）                                                |
| [`tests/`](tests/)                                                                        | 开发 Harness           | 双编译端到端测试、`codegen_check`、`runtime` 与单元测试                                          |
| [`scripts_v2/`](scripts_v2/)                                                              | 开发 Harness           | 测试运行器、CLI、Temporal PDD/EDD/TDD 工作流、Textual 看板、Monitor 与 MCP 服务                      |
| [`configs/`](configs/)                                                                    | 开发 Harness           | Harness 配置表（如 [`configs/model_pricing.json`](configs/model_pricing.json)）                     |
| `ALCorpora/`                                                                             | 开发 Harness           | 将真实 Fortran 语料归一化为 PDD 构建协议与验证协议的子模块                                           |

---

## ⚖️ 与现有工具对比

| 工具                      | 输入                        | 输出  | 双向二进制兼容                          | 增量混编迁移      | 分支感知（保留 `#ifdef`） | 链接                                                               |
| ------------------------- | --------------------------- | ----- | --------------------------------------- | ----------------- | --------------------------- | ------------------------------------------------------------------ |
| **f2c**（netlib）   | F77                         | C     | ⚠️ 部分（依赖 `libF77`/`libI77`） | ❌                | ❌                          | [netlib/f2c](https://gitlab.aei.uni-hannover.de/netlib/netlib-f2c)  |
| **fable**           | 多方言                      | C++   | ❌（`LOGICAL` -> `bool`）           | ❌                | ❌                          | [cci.lbl.gov/fable](https://cci.lbl.gov/fable/)                     |
| **Fortran-to-C**    | 自由格式 Fortran            | C     | ❌（各自编译比对）                      | ❌                | ❌                          | [Beliavsky/Fortran-to-C](https://github.com/Beliavsky/Fortran-to-C) |
| **Fortransformers** | F90                         | C++   | ❌                                      | ❌                | ❌                          | [Fortransformers](https://github.com/tobias-loew/Fortransformers)   |
| **ALForce**         | F77–F2008（固定+自由格式） | C++17 | ✅ 自带头文件运行时                     | ✅ 按文件回退混编 | ✅ 多配置分支 IR            | 本仓库                                                             |

---

## 🧪 验证与开发闭环

ALForce 采用三层闭环验证流程保证语义等价：

- **PDD（`ALCorpora`）**：将外部 Fortran 工程归一化为可复现的构建协议与验证协议。
- **EDD（`scripts_v2/alforce_cli.py` + Temporal）**：在真实语料上运行增量混编与全量 C++ 扫描，以 `.alforce/state.db`（SQLite WAL）持久追踪状态，并通过 `FixWorkflow` 提取最小复现案例。
- **TDD（`tests/` + `scripts_v2/test.py`）**：要求每次转译器改动均通过原 Fortran 与生成 C++ 的逐字符 stdout 一致性比对，并通过静态与类型门禁（`ruff`、`vulture`、`bandit`、`lint-imports`、`mypy src/`）。

![ALForce 三层闭环：PDD 建协议 -> EDD 混合构建 -> TDD 修转译器 -> 全回归 -> 回到 EDD](assets/corpus-pipeline.svg)

### Harness 控制面与自治监督

在 PDD / EDD / TDD 执行闭环之上，`scripts_v2/` 开发 Harness 将持久化执行引擎与可观测、决策控制面解耦：

- **统一 CLI 与持久化编排（`scripts_v2/alforce_cli.py`）**：提供 `server up/down`、`run edd/tdd/fix/bisect`、`stop` / `abort`、`status [--json]`，由 Temporal Server + Worker 持久化执行 `EddWorkflow` / `FixWorkflow` / `TddWorkflow` / `BisectWorkflow`。
- **Textual 交互看板（`alforce_cli.py watch`）**：基于 `projection.py` 与 `configs/model_pricing.json` 做严格只读投影，提供 `0:整页` / `1:工作流树` / `2:工具历史` 三页签、右侧 Hover 详情栏与中英切换。
- **确定性 Monitor + MCP + 可替换 Supervisor**：`monitor` 守护进程定时巡检 Agent 心跳、卡死与有效产出并将异常写入 `alerts`（常态零 LLM Token 消耗）；`alforce-supervisor` MCP（`127.0.0.1:7234/mcp`）暴露 11 个监督工具，支持任意 MCP 兼容 Agent（Claude / Codex / AGY 或人工）接管分析与调度。

![ALForce Harness 控制面与自治监督架构](assets/harness-control-plane.svg)

详情见 [`docs/flows.md`](docs/flows.md)、[`docs/testing.md`](docs/testing.md)、[`docs/kernel/`](docs/kernel/)、[`docs/engine/`](docs/engine/)、[`docs/pdd/`](docs/pdd/)。

### 测试规模

- `tests/e2e_single/`：**3,050** 个单文件用例（含 `gap_*` 防回归护栏）
- `tests/e2e_multi/`：**335** 个多文件工程用例（`CMakeLists.txt` + `f2c_convert.txt`）
- `tests/codegen_check/`（**64** 个）、`tests/codegen_check_multi/`（**12** 个）与 `tests/runtime/`（**51** 个）
- `tests/unit/`（**3,680** 条单测）与 `scripts_v2/tests/`（**1,334** 条流程单测）
- `scripts_v2/test_perf.py`：**18** 项 ABAB CPU 周期 / 钟墙性能门禁

已知排除项记录于 [`tests/blacklist.json`](tests/blacklist.json) 的 `gfortran`、`ifort`、`i8`、`i4` 与 `common` 五个分组。

---

## 📖 文档导航

开发者手册位于 [`docs/`](docs/README.md)：

1. [项目总览](docs/00-overview.md)
2. [上手指南](docs/01-getting-started.md)
3. [IR 与符号表 / 类型系统](docs/kernel/symbols-and-types.md)
4. [技术架构](docs/architecture/README.md)
5. [ABI 等价](docs/kernel/abi.md)
6. [语法覆盖索引](docs/syntax/index.md)
7. [脚本 / CLI 参考](docs/reference/scripts.md)

---

## 📄 License

MIT License — 详见 [LICENSE](LICENSE)。
