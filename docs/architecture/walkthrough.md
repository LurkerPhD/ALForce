# 端到端代码走读：从 Fortran 到 C++17

本文以一个典型 Fortran 源码文件为例，串起 ALForce 当前的 16-Pass 分支守卫（branch-aware）转译流程，并标注每一步对应的真实源码入口。

## 管线总览

```
.f / .f90 源码
  │
  ├─[discover / survey / preproc / parse]──▶ SourceProgram (AST + 预处理器分支守卫)
  │
  ├─[Pass 0–7: Phase 1 收集]───────────────▶ SemanticBuilder (作用域 / 声明 / 关联 / 引用)
  │                                          (Pass 7 校验后释放 AST 内存)
  ├─[Pass 8–11: Phase 2 求解与规划]────────▶ SemanticSolve -> OperationPlan -> Storage/Lifecycle -> Name/Export
  │
  ├─[Pass 12–13: 密封与验证]───────────────▶ BoundProgram (不可变) -> BoundValidationPass
  │
  ├─[Pass 14: Lowering]────────────────────▶ CppTranslationUnit (CppIR)
  │
  └─[Pass 15: Emit]────────────────────────▶ .cpp / .h + .f2cmod (JSON+zlib)
```

## 关键阶段与对应源码

1. **驱动与分批调度（`src/pipeline.py`）**：
   - 入口 `cli_main()` 解析编译选项（`--fc`、`--int8`、`--real8`、`--fno-automatic`、`--compile-commands` 等）。
   - 多文件工程按模块依赖拓扑分层（`MODULE`/`SUBMODULE` 生产者先于消费者，并产出 JSON+zlib 格式的 `.f2cmod` 跨单元接口制品），同层批处理通过确定性 LPT（Longest Processing Time first）装箱调度（`_split_balanced`）均衡大文件耗时。
2. **前端解析与分支展开（`src/frontend/`、`src/ast/`）**：
   - 预处理与固定/自由格式词法语法解析生成带 `OriginID` 与 `GuardID` 的 `SourceProgram`。
3. **16-Pass 语义管线（[`src/passes/pipeline_def.py`](../../src/passes/pipeline_def.py)）**：
   - **Phase 1（Pass 0–7）**：解码 `SourceProgram`、校验来源、合并作用域、收集声明、闭合 `USE`/宿主/`COMMON` 关联、合成隐式实体、盘点引用并在 AST 释放前执行完备性门禁。详见 [passes-phase1.md](../kernel/passes-phase1.md)。
   - **Phase 2（Pass 8–11）**：求解常量与类型/形状（`semantic_solve.py` 及 `_solve_*.py`）、生成访问/调用/I/O 计划（`operation_plan.py` 及 `_op_plan_*.py`）、生成存储与生命周期计划（`storage_lifecycle_plan.py`）以及 ABI 导出名（`name_export_plan.py`）。详见 [passes-phase2.md](../kernel/passes-phase2.md)、[passes-phase3.md](../kernel/passes-phase3.md)、[passes-phase4-6.md](../kernel/passes-phase4-6.md)。
   - **密封与验证（Pass 12–13）**：`semantic_seal.py` 冻结出不可变的 `BoundProgram`，`bound_validation.py` 验证全部记录闭包。
4. **Lowering（Pass 14，[`src/lowering/`](../../src/lowering/)）**：
   - `bound_unit.py` / `bound_proc.py` 构造翻译单元与 `extern "C"` ABI 入口（运行时数组哑元绑定为 `f2c::view` / `f2c::view_lb`，静态形状绑定为 `f2c::ext<...>`）。
   - `bound_stmt.py`（`_stmt_*.py`）与 `bound_call.py`（`_call_*.py`）、`bound_expr.py`、`bound_array.py`、`bound_guards.py`、`bound_final.py` 将语句、表达式与分支守卫降级为结构化 CppIR。详见 [lowering.md](../kernel/lowering.md)。
5. **C++17 发射与运行时（Pass 15，`src/cpp_ir/`、`src/abi/`、`src/runtime/`）**：
   - `EmitPass` 调用 `src/cpp_ir/emitter.py` 输出 `.cpp`/`.h`，由 `src/runtime/` 提供非拥有/拥有数组视图、Fortran 2018 描述符镜像、格式化 I/O 与复数/字符串内建支持。
