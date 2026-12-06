# Pass 管线 Phase 3：操作规划（Pass 9 `operation-plan`）

Pass 9（`OperationPlanPass`，入口 [`src/passes/operation_plan.py`](../../src/passes/operation_plan.py)）基于 Pass 8 已消解的声明与引用语义，构造程序执行层面的显式计划记录：`AccessPlan`、`CallPlan`（含 TBP/Generic 覆盖分发）与 `IOPlan`，使后续的存储规划与 Lowering 层只消费确定计划，不再重算 Fortran 语义规则。

## 模块拆分结构

`operation_plan.py` 通过显式状态与 5 个领域子模块完成操作规划：

| 模块 | 核心职责 |
|---|---|
| [`src/passes/_op_plan_state.py`](../../src/passes/_op_plan_state.py) | 定义 `OperationPlanState`，汇总已求解声明、过程计划与诊断收集器 |
| [`src/passes/_op_plan_access.py`](../../src/passes/_op_plan_access.py) | 构建变量/数组/成员/子串的 `AccessPlan`（连续性、切片描述符、左值/右值形态） |
| [`src/passes/_op_plan_proc.py`](../../src/passes/_op_plan_proc.py) | 构建过程形式槽位（`FormalSlot`）、实参传递协议（按值/按址/描述符/隐藏长度）与 `CallPlan` |
| [`src/passes/_op_plan_overrides.py`](../../src/passes/_op_plan_overrides.py) | 处理 Derived Type 虚方法表、TBP 覆盖绑定与多态分发候选 |
| [`src/passes/_op_plan_io.py`](../../src/passes/_op_plan_io.py) | 构建 `READ` / `WRITE` / `OPEN` / `CLOSE` / `INQUIRE` / `FORMAT` / `NAMELIST` 的 `IOPlan` |

## 产出记录与边界

- **只消费，不修改 AST**：Pass 9 运行于 AST 释放之后，仅读写 `SemanticBuilder` 中的分支守卫语义表。
- **为 Lowering 消除二义性**：
  - 实参是否需要临时复制（copy-in / copy-out）、是否传递描述符、是否携带可选参数标志均在 `CallPlan` 中定案。
  - I/O 控制列表（`UNIT`、`FMT`、`IOSTAT`、`IOMSG`、`ERR`、`END`、`ADVANCE` 等）与隐式 DO 列表在 `IOPlan` 中结构化。

## 下一步

Pass 9 完成后进入 Pass 10–15（存储/生命周期规划、导出规划、语义密封、验证、Lowering 与 Emit），参见 [passes-phase4-6.md](passes-phase4-6.md)。
