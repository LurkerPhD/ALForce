# DeepF2C — 里程碑计划与交付物

## 1. 里程碑

| 阶段 | 内容 | 预计 |
|------|------|------|
| **P0 基础框架** | 项目搭建、词法分析器、F77 子集解析器、基本代码生成 | 4 周 |
| **P1 F77 完整** | 全部 F77 语法、Cray Pointer、COMMON/EQUIVALENCE、基本 ABI 测试 | 6 周 |
| **P2 F90 支持** | MODULE、派生类型、数组操作、INTERFACE、WHERE/FORALL | 6 周 |
| **P3 验证** | 全面测试、性能调优、边界情况、大型代码库测试 | 3 周 |
| **P4 完善** | 用户文档、错误报告、增量转换、IDE 集成 | 2 周 |

### 当前进度（2026-06-09）

| 项目 | 状态 |
|------|------|
| 需求文档 | ✅ 完成（9 个 spec 文件） |
| 测试案例集 | ✅ 648 个 Fortran 源文件，覆盖大量 F77/F90 最小案例 |
| 词法分析器 | ✅ 双模式（F77固定 + F90自由） |
| 语法解析器 | ⚠️ 覆盖 ~60% 语法（F77 基础结构） |
| 代码生成器 | ⚠️ 基础框架完成，需扩展 |
| 测试框架 | ✅ 5 阶段 Python/CMake 混合架构，支持黑名单、skip 传播、并行 |
| 管线工具 | ✅ 7 步管线，支持步进/断点续跑 |
| 运行时库 | ✅ 12 个辅助头文件（数组/I/O/字符串/COMMON/DATA/隐含 DO/内建函数） |
| ABI 适配 | ⚠️ 头文件宏和 `void*` 接口已生成，形参类型恢复和跨编译器细节仍需完善 |

## 2. 交付物

### 2.1 源代码

```
deepf2c/
├── pipeline.py pipeline_utils.py ast_nodes.py
├── lexer/        Fortran 词法分析器
├── parser/       Fortran 语法解析器
├── semantic/     语义分析器
├── codegen/      C++ 代码生成器
├── transformer/  AST 转换器（预留）
├── abi/          ABI 适配层（预留）
└── steps/        7 个管线步骤脚本
```

### 2.2 文档

| 文档 | 路径 | 说明 |
|------|------|------|
| 项目概述 | `docs/spec/01-overview.md` | 项目目标、原则、结构 |
| 功能需求 | `docs/spec/02-functional.md` | 语言支持、类型映射、控制流、I/O |
| 非功能需求 | `docs/spec/03-nonfunctional.md` | 性能、兼容性、约束 |
| 技术架构 | `docs/spec/04-architecture.md` | 分层设计、管线步骤、AST 节点 |
| ABI 规范 | `docs/spec/05-abi-spec.md` | 命名修饰、参数传递、平台差异 |
| 验证测试 | `docs/spec/06-testing.md` | 测试框架、多文件测试、CI 集成 |
| 里程碑 | `docs/spec/07-deliverables.md` | 本文 |
| 语法矩阵 | `docs/spec/08-syntax-matrix.md` | 语法覆盖矩阵和当前实现状态 |
| CLI/API | `docs/spec/09-cli-api.md` | 命令行、Python API、CMake 集成 |

### 2.3 测试套件

- 648 个 Fortran 测试源文件
- `run.py` — CMake 驱动测试框架
- 每个案例自动对比 Fortran↔C++ 输出

## 3. 风险与缓解

| 风险 | 缓解 |
|------|------|
| Fortran 方言差异 | 可配置语法规则 + fallback 模式 |
| 编译器 ABI 不一致 | 编译器/平台测试矩阵 |
| 大型代码库超时 | 增量转换 + 并行解析 + 缓存 |
| 复杂 GOTO 结构 | 手动干预接口 + 审查标记 |
| ifort Windows 大写符号 | 配置文件明确命名策略 |
