# Lowering 层（`src/alforce/lowering/`）

`src/alforce/lowering/` 负责将经过密封与验证的 `BoundProgram`（`src/alforce/hir/bound_program.py`）降级为完全与 Fortran 无关的 `CppTranslationUnit`（CppIR）。Pass 14（`BoundLoweringPass`，定义于 [`src/alforce/passes/bound_lowering.py`](../../src/alforce/passes/bound_lowering.py)）是唯一被 `import-linter` 豁免从 `passes` 调度 `lowering` 的入口（仅允许导入 `bound_context` 与 `bound_unit`）；`lowering` 严禁反向导入 `passes`。

## 1. Lowering 总体协作架构

```mermaid
flowchart TB
    BP["BoundProgram (不可变只读)\n+ GuardArena + AbiTarget + SemanticPlans"]
    PASS14["Pass 14: BoundLoweringPass\n(passes/bound_lowering.py)\n创建 EmissionContext + 探测 gfortran vtab 顺序"]

    subgraph LOWER["src/alforce/lowering/ (严禁导入 passes)"]
        CTX["bound_context.py\nEmissionContext / TemporaryAllocator / OptionalBindings"]
        UNIT["bound_unit.py\n翻译单元与模块头尾 / extern C / common_blocks"]
        PROC["bound_proc.py\n过程签名 / void* 展开 / CONTAINS 内部 Lambda"]
        STMT["bound_stmt.py\n_stmt_{decls,constructs,alloc_ptr,array_loop,io,select_type,storage}.py"]
        CALL["bound_call.py\n_call_{slot,elemental,user_func,fwd}.py"]
        EXPR["bound_expr.py + bound_array.py\n_expr_{call,helpers,member}.py / _component_access.py"]
        AUX["bound_guards.py / bound_omp.py / bound_final.py\n#if 分支守卫 / OpenMP / INTENT(OUT) 与 FINAL 清理"]
    end

    VAL["cpp_ir/validation.py\nvalidate_translation_unit(tu)\n逐单元校验门禁 (bound_unit.py:L2244)"]
    TU["CppTranslationUnit (CppIR)\n+ common_blocks.{h,cpp}"]

    BP --> PASS14 --> CTX --> UNIT
    UNIT --> PROC
    UNIT --> STMT
    UNIT --> CALL
    UNIT --> EXPR
    UNIT --> AUX
    UNIT --> VAL --> TU
```

## 2. 重构后的 `_call_slot` 五子模块与正交状态机架构

实参 ABI 降维由 [`_call_slot.py`](../../src/alforce/lowering/_call_slot.py) 编排 4 个专注子模块，直接复用 `hir/semantic_plans.py` 的权威枚举（`PassingKind`、`PresenceRule`、`ConversionKind`、`AdaptationKind`、`LinkageKind`），并通过不可变 `SlotState`（6 维正交枚举）与结构化 `SlotHandles` 彻底消除手写布尔标志同步和变量名后缀嗅探：

```mermaid
flowchart LR
    PLAN["semantic_plans.py 权威枚举\nArgumentPlan: PassingKind / PresenceRule\nConversionKind / AdaptationKind / LinkageKind"]

    subgraph STATE_MOD["_call_slot_state.py (不可变状态权威)"]
        SS["SlotState (frozen dataclass)\n1. StorageForm (VALUE/LVALUE/DESCRIPTOR/POINTER_*/PROC/NULL/HOLLERITH/CRAY)\n2. ShapeKind (SCALAR / ARRAY / ASSUMED_RANK)\n3. ContiguityKind (CONTIGUOUS / NONCONTIGUOUS / UNKNOWN)\n4. PresenceState (ALWAYS / ALLOC_OR_PTR_GUARDED / OPTIONAL_FORWARD / ABSENT)\n5. OwnershipKind (BORROWED / OWNED_TEMP / COPY_IN_OUT)\n6. CharLenKind (NONE / FIXED / DEFERRED / SUBSTRING)"]
        SH["SlotHandles (结构化临时句柄)\ncopy_var / section_var / descriptor_var / poly_desc_var\nbefore_stmts / cleanup_plan"]
    end

    subgraph PIPE["_call_slot.py (_slot_parts 四阶段编排)"]
        S01["Stage 0-1: 早退与求值\n_call_slot_optional.py + _call_slot_adapt.py\nAbsent / Procedure / _eval_actual_state\nOPTIONAL_FORWARD / BY_VALUE / Cray / 标量子串"]
        S2A["Stage 2A: 切片、物化与描述符\n_call_slot_adapt.py\n_adapt_section_or_copy_in\n_materialize_non_definable_actual\n_build_descriptor_actual / _apply_char_pad_temp"]
        S2B["Stage 2B: 目标 ABI 最终适配\n_call_slot_abi.py\nFormal POINTER / 延迟分配 CHARACTER\nBIND(C) / CLASS(*) 多态 / Fortran void* ABI"]
        S34["Stage 3-4: 存在性守卫与连续打包\n_call_slot_optional.py + _call_slot_abi.py\n_wrap_optional_alloc_ptr_presence\n_build_intent_out_dealloc\n_pack_contiguous_descriptor"]
        S01 --> S2A --> S2B --> S34
    end

    RES["_SlotResult\n(before_stmts, out_arg, flag, length, after_stmts, dealloc_info)"]

    PLAN --> S01
    STATE_MOD -.->|"dataclasses.replace 不可变演进"| PIPE
    S34 --> RES
```

## 核心设计约束

1. **只读消费 `BoundProgram`**：Lowering 不得修改 HIR 或重新求解语义；所有类型、存储绑定（`StoragePlan`）、调用分发（`CallPlan`）、I/O 计划（`IOPlan`）与符号导出名（`ExportPlan`）均直接读取已验证记录。
2. **分支守卫感知（Branch-Aware Guards）**：同一实体在不同预处理器分支下拥有不同的 `GuardedValue` 备选时，[`bound_guards.py`](../../src/alforce/lowering/bound_guards.py) 将 `GuardID` 转为 `CppPreprocessorChoice` / `#if` 条件块，保证所有合法编译配置在同一输出单元内成立。
3. **结构化 CppIR 与 ABI 权威单一来源**：
   - 运行时名称与类型拼写统一通过 `src/alforce/abi/names.py`、`src/alforce/abi/types.py`、`src/alforce/type_mapping.py` 获取，禁止在 `lowering/` 中手写 `"f2c::..."` 字符串或 `.render()` 表达式拼接。
   - 类型转换、下标与间接调用使用 `CppStaticCast`、`CppConstCast`、`CppReinterpretCast`、`CppSubscript`、`CppIndirectCall` 等结构化 CppIR 节点。
   - 运行时可变维度的数组哑元统一经 `f2c::view<T>` / `f2c::view_lb<T>` 绑定，静态常量形状保持 `f2c::array<T, N, f2c::ext<...>>`（`farrs_view`）零开销路径，虚参 C 指针保持 `BIND(C)` 显式转换路径。

## 与相关模块的边界

- **输入**：`BoundProgram` + `GuardArena`（参见 [passes-phase4-6.md](passes-phase4-6.md)）。
- **输出**：`CppTranslationUnit`（参见 [cpp-ir.md](cpp-ir.md) 与 [codegen.md](../reference/codegen.md)）。
- **ABI 规则**：由 `src/alforce/abi/` 决定参数槽位与名称修饰（参见 [abi.md](abi.md)）。
