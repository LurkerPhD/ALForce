# DeepF2C — Fortran to C++ 自动转换工具

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)

**DeepF2C** 是一个自动化工具，将 Fortran 代码（F77/F90）转换为 C++ 代码，生成的 C++ 在**汇编级 ABI** 层面与原 Fortran 代码兼容——即可被未转换的 Fortran 调用者直接调用，也反过来可调用未转换的 Fortran 子程序。

---

## ✨ 核心特性

- **🔗 ABI 级兼容** — 生成的 C++ 函数与原始 Fortran 函数在二进制接口层面完全兼容，支持互相调用
- **📦 增量迁移** — 支持单文件、部分目录转换，无需一次性全量迁移
- **🧩 COMMON 块共享** — Fortran 与 C++ 之间 COMMON 块共享内存布局
- **🔧 ifort 友好** — 支持 ifort 特有行为（参数不吻合、Cray Pointer 等非标准模式）
- **📐 固定/自由格式** — 同时支持 F77 固定格式和 F90 自由格式源码
- **🧪 丰富测试** — 365+ 最小测试案例，覆盖常见 Fortran 语法特性
- **⚡ 增量管线** — 7 步管线支持断点续跑和步进控制

---

## 🔧 与同类工具对比

| 工具 | 方法 | ABI 兼容 | ifort 支持 | 部分转换 |
|------|------|:---:|:---:|:---:|
| f2c | Fortran→C | ❌ | ❌ | ❌ |
| fable | Fortran→C++ | ❌ | ❌ | ❌ |
| OpenFortranParser | 解析+分析 | — | 部分 | — |
| **DeepF2C** | Fortran→C++ + ABI 适配 | ✅ | ✅ | ✅ |

---

## 📋 快速开始

### 环境要求

- **Python** 3.8+
- **C++ 编译器**：g++ 8+（用于编译生成的 C++ 代码）
- **Fortran 编译器**：gfortran 或 ifort（验证测试用）
- **CMake** 3.14+

### 基本用法

```bash
# 转换单个 Fortran 文件
python run_pipeline.py path/to/source.f

# 转换整个目录
python run_pipeline.py src/fortran/

# 步进控制 —— 只解析不生成代码
python run_pipeline.py src/ --to-step parse

# 从指定步骤继续运行
python run_pipeline.py --from-step analyze

# 生成 C++ 时指定整数/实数宽度
python run_pipeline.py src/ --int8 --real8

# 查看转换进度
python run_pipeline.py --status
```

### 运行测试

```bash
# 运行全部 365+ 测试用例
python run.py

# 运行指定测试
python run.py add_reals array_ops

# 显示差异详情
python run.py -v

# 并行编译（4 线程）
python run.py -j4

# 按名称过滤
python run.py --filter common
```

---

## 🏗️ 项目架构

```
deepf2c/
├── docs/spec/                  # 📖 需求文档 & 规格说明
│   ├── 01-overview.md          #   项目概述
│   ├── 02-functional.md        #   功能需求
│   ├── 04-architecture.md      #   技术架构
│   ├── 05-abi-spec.md          #   ABI 等效性规范
│   ├── 08-syntax-matrix.md     #   语法覆盖矩阵
│   └── ...
├── deepf2c/                    # 🐍 Python 工具链源码
│   ├── lexer/                  #   词法分析器（F77固定+F90自由格式）
│   ├── parser/                 #   递归下降 Fortran 解析器
│   ├── semantic/               #   语义分析（符号表、类型推导、COMMON合并）
│   ├── transformer/            #   AST 转换：Fortran AST → C++ AST
│   ├── abi/                    #   ABI 适配层（调用约定、命名修饰）
│   ├── codegen/                #   代码生成器（.cpp/.h/CMakeLists.txt）
│   ├── runtime/                #   运行时库（字符串、内置函数、数组、COMMON）
│   ├── steps/                  #   管线 7 步骤独立脚本
│   ├── pipeline.py             #   管线调度器
│   └── pipeline_utils.py       #   公用工具函数
├── test/                       # 🧪 测试用例（365+ 个）
├── run.py                      #   测试运行器
└── run_pipeline.py             #   管线入口
```

### 7 步转换管线

```
S1: DISCOVER  →  S2: PREPROCESS  →  S3: PARSE  →  S4: ANALYZE
      ↓                                                 ↓
 S5: TRANSFORM  →  S6: GENERATE  →  S7: PACKAGE  →  .cpp / .h
```

| 步骤 | 模块 | 功能 |
|:---:|------|------|
| S1 | `step1_discover.py` | 收集源文件 → `manifest.json` |
| S2 | `step2_preproc.py` | INCLUDE 展开、注释处理、编码检测 |
| S3 | `step3_parse.py` | 词法+语法分析 → AST JSON |
| S4 | `step4_analyze.py` | 符号表构建、类型推导、调用图分析 |
| S5 | `step5_transform.py` | Fortran AST → C++ AST + ABI 映射 |
| S6 | `step6_generate.py` | C++ 源码 + 头文件生成 |
| S7 | `step7_package.py` | 输出打包 → `f2c_output/` + 转换报告 |

---

## 📦 运行时库

生成的 C++ 代码依赖一组轻量级运行时头文件，实现 Fortran 语义在 C++ 中的对等表达：

| 头文件 | 功能 |
|--------|------|
| `common.h` | 类型别名 (`f2c_integer`, `f2c_real`, ...)、平台导出宏 |
| `fortran_string.h` | 定长 Fortran 字符串 `f2c_string<N>`，支持空格填充、1-based 切片 |
| `intrinsics.h` | 内置函数封装：`SIGN`, `DIM`, `MOD`, `MODULO`, `NINT`, `AINT` 等 |
| `array.h` | 多维数组封装，支持列优先存储、1-based 索引 |
| `array_intrinsics.h` | 数组内置函数：`SIZE`, `SHAPE`, `LBOUND`, `UBOUND` 等 |
| `common_manager.h` | COMMON 块内存管理与符号注册 |
| `unit_manager.h` | I/O 单元号管理 |
| `write.h` / `stop.h` | WRITE / STOP 语句实现 |

---

## 🧪 测试策略

测试框架位于 `run.py`，采用 **双编译对比** 策略验证 ABI 一致性：

1. **Fortran 端**：gfortran 编译原始 `.f` 文件 → 运行 → 捕获 stdout
2. **C++ 端**：DeepF2C 转换 → g++ 编译 → 运行 → 捕获 stdout
3. **对比**：两份输出必须**完全一致**

测试覆盖：
- 基本算术运算、控制流（`IF`, `DO`, `GOTO`）
- COMMON 块、EQUIVALENCE 语句
- 数组操作、子程序/函数调用
- CHARACTER 字符串处理
- Cray Pointer、交替返回、BLOCK DATA 等非标准特性

---

## 🗺️ 路线图

- [x] F77 固定格式解析
- [x] F90 自由格式解析
- [x] 基本 AST 构建
- [x] 符号表与语义分析
- [x] C++ 代码生成
- [x] ABI 兼容运行时库
- [x] 365+ 测试用例覆盖
- [ ] 完整 F90+ 语法支持（模块、派生类型等）
- [ ] Windows/MSVC 平台支持
- [ ] 性能优化报告

---

## 📖 文档

详细规格文档见 [`docs/spec/`](docs/spec/)，推荐阅读顺序：

1. [项目概述](docs/spec/01-overview.md)
2. [技术架构](docs/spec/04-architecture.md)
3. [ABI 等效性规范](docs/spec/05-abi-spec.md)
4. [语法覆盖矩阵](docs/spec/08-syntax-matrix.md)
5. [CLI / API 接口](docs/spec/09-cli-api.md)

---

## 📄 License

MIT License
