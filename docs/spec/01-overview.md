# DeepF2C — 项目概述

## 1. 项目名称

**DeepF2C** — Fortran-to-C++ 自动转换工具

## 2. 项目目标

开发一个自动化工具，将 Fortran 代码（F77/F90）转换为 C++ 代码，最终的使用场景是：在一个包含大量fortran文件（包括F77/F90/扩展语法）的项目中，将指定的部分fortran转为cpp，因此会有一部分被转换成cpp的函数之间相互调用，也有一部分被转换成cpp的函数调用未被转换的Fortran部分函数，也会有一部分未被转换fortran函数调用已经被转换为cpp的函数，以此为最终目标，产生了一些需求：
1. 支持增量替换
2. 支持批量转换
3. 要求生成的 C++ 函数在函数调用接口层面与原 Fortran 函数在**汇编级等效**，方便相互调用
4. 可能需要支持多种编译器，比如gfortran切换成ifort或是别的。要求这种切换导致的代码改动最小。默认使用ifort。

### 2.1 目标场景

- **遗留代码现代化**：将 30 年历史的 Fortran 科学计算代码迁移到 C++ 生态
- **部分转换**：允许逐步迁移——部分文件转 C++，其余保留 Fortran，两者通过 ABI 互通
- **ifort 专用**：主要面向 ifort 编译的 Fortran 代码库，支持 ifort 特有行为

### 2.2 关键约束

- 生成的 C++ 代码必须能被**未转换的 Fortran 调用者**以完全相同的方式调用
- 生成的 C++ 代码必须能调用**未转换的 Fortran 子程序**
- COMMON 块必须在 Fortran 和 C++ 之间共享内存
- 必须支持 ifort 编译代码中的常见非标准模式（参数不吻合、Cray Pointer 等）

## 3. 工作原则

| 原则 | 说明 |
|------|------|
| **先文档后代码** | 所有新需求、设计决策、方案变更必须先写入需求文档（`docs/spec/`），然后才能实现代码。实现时按照需求文档+详细设计文档+各模块任务清单严格对齐 |

## 4. 核心原则

| 原则 | 说明 |
|------|------|
| **接口等效性（ABI 兼容）** | 生成的 C++ 函数与原始 Fortran 函数在二进制接口层面完全兼容，可互相调用 |
| **语义保真性** | 转换后的 C++ 代码在数学语义和逻辑行为上与原 Fortran 代码一致 |
| **可读性** | 生成的 C++ 代码应保持结构清晰，便于人工审查和后续维护 |
| **可增量** | 支持单文件转换、部分目录转换，不要求一次性全量迁移 |

## 5. 与其他工具的对比

| 工具 | 方法 | ABI 兼容 | ifort 支持 | 部分转换 |
|------|------|---------|-----------|---------|
| f2c | Fortran→C 翻译 | ❌ 不兼容 | ❌ | ❌ |
| fable | Fortran→C++ 翻译 | ❌ 内部模拟 | ❌ | ❌ |
| OpenFortranParser | 解析 + 分析 | — | 部分 | — |
| **DeepF2C** | Fortran→C++ 翻译 + ABI 适配 | ✅ 完全兼容 | ✅ | ✅ |

## 6. 项目仓库结构

```
deepf2c/
├── AGENTS.md                  # AI agent instructions
├── docs/                      # 需求文档（本目录）
│   ├── spec/                  # 规格说明（拆分后的需求文档）
│   │   ├── 01-overview.md    # 本文：项目概述
│   │   ├── 02-functional.md  # 功能需求
│   │   ├── 03-nonfunctional.md # 非功能需求
│   │   ├── 04-architecture.md  # 技术架构
│   │   ├── 05-abi-spec.md    # ABI 等效性规范
│   │   ├── 06-testing.md     # 验证与测试
│   │   ├── 07-deliverables.md # 里程碑与交付
│   │   ├── 08-syntax-matrix.md # 语法覆盖矩阵
│   │   ├── 09-cli-api.md     # CLI/API/CMake 接口
│   │   └── NN-*.md           # 问题修复文档
├── deepf2c/                   # Python 工具链源码
│   ├── lexer/                  # 词法分析器
│   ├── parser/                 # 递归下降 Fortran 解析器
│   ├── semantic/               # 语义分析
│   ├── transformer/            # AST 转换（占位）
│   ├── abi/                    # ABI 适配层（占位）
│   ├── codegen/                # 代码生成器
│   ├── runtime/                # C++ 运行时库
│   ├── steps/                  # 管线步骤脚本
│   ├── pipeline.py             # 管线调度器
│   └── pipeline_utils.py       # 公用工具
├── test/                       # 测试案例集（650+ 个文件）
│   ├── cmake/                  # CMake 模块 + diff 脚本
│   └── <name>/                 # 多文件测试目录
├── build_test/                 # 构建产物
│   ├── fort_exe/               # Fortran 可执行文件
│   ├── cpp_exe/                # C++ 可执行文件
│   ├── gen/                    # 生成的源码
│   ├── modules/                # Fortran .mod 文件
│   ├── cmake_config.log        # cmake 配置输出
│   ├── cmake_build.log         # cmake 构建输出
│   ├── ctest_output.log        # ctest 结果
│   └── test_run.log            # 汇总日志
├── run.py                      # 测试运行器（CMake 封装）
├── run_pipeline.py             # 管线入口
├── run_blacklist.json          # 已知问题分类黑名单
├── PROGRESS.md                 # 测试进度追踪
└── AGENTS.md                   # AI 代理说明
```
