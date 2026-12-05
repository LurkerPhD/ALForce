# HIR 层（Branch-aware IR）开发设计文档

> **架构已更新**：当前主线已全面切换为 **Branch-aware IR（`SourceProgram` → `SemanticBuilder` → `BoundProgram`）**，见 [`../architecture/branch-aware-hir.md`](../architecture/branch-aware-hir.md) 与 `src/hir/{source_model.py,guards.py,semantic_builder.py,semantic_values.py,semantic_plans.py,bound_program.py}`。
> 下文保留旧 typed-HIR（`HirUnit` / `HirNode`）时代的字段与辅助模块逐行分析作为历史参考。

---

## 0. 当前架构概览（Branch-aware IR）

- `SourceProgram`（`src/hir/source_model.py`）：统一解析器 `ProductionMachine(UnitKernel)` 的只读输出，按 `GuardArena`（`src/hir/guards.py`）保留全部 `#if`/`#ifdef`/`#elif`/`#else` 预处理分支。
- `SemanticBuilder`（`src/hir/semantic_builder.py`）：Phase 1–2（pass 0..11）的可变语义工作台，完成作用域收集、声明收集、常量/数组求值与调用/存储规划。
- `BoundProgram`（`src/hir/bound_program.py`）：`SemanticSealPass`（pass 12）之后封存的不可变语义真值模型，由 `BoundValidationPass`（pass 13）校验并交 `src/lowering/bound_*.py` 只读降级为 `CppIR`。

---

本文档描述 ALForce 的 **HIR（High-level IR）层**：它的数据模型、语义职责、
生产/消费关系，以及围绕它的辅助模块与校验。目标是让一个完全不了解本项目的
读者能够逐字段理解 HIR，并知道每个字段由谁写入、被谁读取。

> **依据纪律**：本文所有结论均来自 `src/` 中的代码本身（类型定义、赋值点、
> 分支与常量表）。`docstring`/注释只用于定位，不作为事实依据；凡只能靠注释
> 支撑的结论，均标注 **「注释云云，代码未证实」**。
> 无法从代码确认的地方标注 **`待确认`**。

---

## 0. Branch-aware HIR 在编译器中的位置

> **架构已更新**：当前主线已合入 branch-aware HIR 架构（`src/hir/` + `src/passes/pipeline_def.py` 的 16-pass 管线）。
> 下文 §0–§1 反映当前 `src/hir/` 的实际模块布局与管线阶段；§2 起的 `HirUnit`/`HirSymbol` 逐字段表为合入前的历史参考。

```
parse.json / guarded parser
  ──▶ SourceProgram (src/hir/source_model.py)
  ──[Phase 1: collect]──▶ SemanticBuilder (src/hir/semantic_builder.py)
  ──[Phase 2: solve/plan/seal]──▶ BoundProgram (src/hir/bound_program.py)
  ──[BoundLoweringPass]──▶ CppIR ──[EmitPass]──▶ C++ text
```

### 0.1 pipeline 中的相位

规范 pipeline 在 `src/passes/pipeline_def.py:28-57`（`create_full_pipeline`），
由 `_PHASE1_PASS_CLASSES` 与 `_PHASE2_PASS_CLASSES` 拼接两个相位，**共 16 个 pass**：

| 相位 | 索引（0-based） | pass 数 | 内容 |
|---|---|---|---|
| Phase 1 源码解码与语义收集 | 0–7 | 8 | `SourceProgram` 解码、校验、作用域/声明/关联/隐式/引用收集、收集门控 |
| Phase 2 语义求解、规划、密封与降级发射 | 8–15 | 8 | `SemanticSolve` → `OperationPlan` → `StorageLifecyclePlan` → `NameExportPlan` → `SemanticSeal` → `BoundValidation` → `BoundLowering` → `Emit` |

### 0.2 SourceProgram 释放不变量（Phase 1 invariant）

`pipeline.purge_ast_after_n_passes = 8`（`pipeline_def.py:31`）：Phase 1 跑完
（索引 7，`CollectionValidationPass`）后，`ctx._purge_ast_after_hir_conversion()`
清空 `source_program` / `source_programs` / `_live_source_programs` 并将 `data` 置为 `None`。
此后任何 Phase 2 pass 读 `input_data` 会拿到 `None` 并失败。唯一允许消费 `parse_result` 的 pass 是
`FortranASTToHIRPass`（`src/passes/ast_to_hir.py`）。

---

## 1. 当前 `src/hir/` 文件地图

| 文件 | 职责 |
|---|---|
| `src/hir/__init__.py` | 导出 `BoundNode`、`BoundProgram`、`GuardArena`、`MissingBoundRecord`、`Proof`、`SemanticBuilder`、`SourceNode`、`SourceProgram` |
| `src/hir/source_model.py` | 冻结的源码语法模型（`SourceProgram`、`SourceNode` 等） |
| `src/hir/source_program_builder.py` | 从 guarded parser 输出构建类型化 `SourceProgram` 图 |
| `src/hir/source_event_builder.py` | 无损类型化源事件切片构建 |
| `src/hir/source_normalization.py` | fixed/free 源码规范化与 origin 映射 |
| `src/hir/source_epochs.py` | 源宏 epoch 增量与 guarded 宏查找 |
| `src/hir/source_macro_provenance.py` | 宏调用与源事件/epoch 绑定的溯源校验 |
| `src/hir/source_checkpoint.py` | `SourceProgram` 检查点编解码 |
| `src/hir/guards.py` | 结构化布尔条件域（`GuardArena`、`Proof`） |
| `src/hir/associations.py` | 密封前关联数据模型与内建模块实体注册表 |
| `src/hir/semantic_values.py` | 不可变结构 ID 与 `GuardedValue` 契约 |
| `src/hir/semantic_plans.py` | lowering 消费的类型化不可变语义与输出计划（`AccessPlan`、`CallPlan`、`StoragePlan` 等） |
| `src/hir/semantic_builder.py` | 带相位锁与 SCC 调度的语义分析工作区（`SemanticBuilder`） |
| `src/hir/bound_program.py` | 密封后不可变、按 ID 寻址的语义程序模型（`BoundProgram`、`BoundNode`） |

---

## 2. 顶层单元：`HirUnit` / `HirUnitKind`

### 2.1 `HirUnitKind`（`src/hir/nodes.py:30-35`）

`Enum`，成员：`PROGRAM`、`SUBROUTINE`、`FUNCTION`、`BLOCK_DATA`、`MODULE`。
由 `_UNIT_KIND_MAP`（`src/passes/ast_to_hir.py:44-50`）从 AST 的 `__type__`
字符串映射而来。

### 2.2 `HirUnit`（`src/hir/nodes.py:38-69`）

| 字段 | 类型 | 默认值 | 含义 | 权威写入者 |
|---|---|---|---|---|
| `kind` | `HirUnitKind` | `PROGRAM` | 单元种类 | `ast_to_hir.py:585`（`_UNIT_KIND_MAP`），传至 `_build_hir_unit` `ast_to_hir.py:526` |
| `name` | `str` | `""` | 单元名（小写化发生在符号层，非此处） | `ast_to_hir.py:527` |
| `source_file` | `str` | `""` | 源文件路径 | `ast_to_hir.py:528` |
| `file_id` | `str` | `""` | parse 结果的 file identifier，是 `(file_id, unit)` 复合键的一半 | `ast_to_hir.py:529` |
| `params` | `List[HirParam]` | `[]` | 形参列表（SUBROUTINE/FUNCTION） | `ast_to_hir.py:536`（`_convert_params`） |
| `return_type` | `Optional[CppType]` | `None` | FUNCTION 返回类型 | `ast_to_hir.py:305/307/316/318/323`；`implicit_resolver.py:220`；`kind_resolution.py:321`；`char_len_resolution.py:244/253` |
| `result_name` | `str` | `""` | RESULT 子句变量名（无则空） | `ast_to_hir.py:547-548` |
| `is_elemental` | `bool` | `False` | ELEMENTAL | `ast_to_hir.py:530` |
| `is_pure` | `bool` | `False` | PURE | `ast_to_hir.py:531` |
| `is_bind_c` | `bool` | `False` | BIND(C)：C 调用约定 | `ast_to_hir.py:532` |
| `private_default` | `bool` | `False` | 模块裸 `private` | `ast_to_hir.py:533` |
| `private_names` | `List[str]` | `[]` | `private :: a, b`（小写化） | `ast_to_hir.py:534` |
| `public_names` | `List[str]` | `[]` | `public :: a, b`（小写化） | `ast_to_hir.py:535` |
| `body` | `List[HirStmt]` | `[]` | 语句体 | `ast_to_hir.py:538` |
| `contains` | `List[HirUnit]` | `[]` | CONTAINS 内部子程序 | `ast_to_hir.py:551-576`（`_convert_contained_units`） |
| `entries` | `List[HirEntry]` | `[]` | ENTRY 点 | `ast_to_hir.py:540/542` |

`is_function` 是 `@property`（`nodes.py:67-69`），判断 `kind == FUNCTION`。

**读取者**：几乎所有 pass 与 lowering。关键消费者：
`ExprTypeResolutionPass`（`expr_type_resolution.py:181-221` 逐单元 walk）、
`CallArgCountPass`（`call_arg_count.py:46`）、
`HIRPreLoweringValidationPass`（`hir_validation.py:57`）、
`array_use.names_used_whole`（`array_use.py:79-85`）。

---

## 3. `HirSymbol`（`src/hir/nodes.py:76-134`）——逐字段

`HirSymbol` 是「一个已解析的变量/函数符号」，其注释称所有字段均已完全解析、
lowering 期无需惰性查找（`nodes.py:79-82`）。**这是 HIR 层最重要的结构**：
`AGENTS.md` 规则 8 规定符号表（`ctx.global_symbols`，其元素即 `HirSymbol`）
与 HIR 本身是唯一语义权威。

### 3.1 字段总表

下表中「写入者」指**生产代码**中对该字段赋值或作为构造关键字传入的位置；
「读取者」为代表性位置。「—（无）」表示全仓（`src/`、`scripts_v2/`、`tests/`）
无引用者。

| 字段 | 类型 | 默认 | 含义 | 权威写入者（file:line） | 读取者（代表） |
|---|---|---|---|---|---|
| `name` | `str` | `""` | 小写化 Fortran 名 | `ast_to_hir.py:1658`；`symbol_collector.py:197/220/237/259/...` | 全局 |
| `cpp_name` | `str` | `""` | C++ 标识符（`safe_ident` 后） | `ast_to_hir.py:1659`（=vname）；`decl_resolution.py:72/86/99/103`（intrinsic 冲突加 `_`）；`symbol_collector.py:198/238/264`（`emit_abi_func_name`）；`lower_to_cppir.py:860/944` | lowering/emitter（经 `AbiTarget.mangle`） |
| `cpp_type` | `Optional[CppType]` | `None` | 已解析 C++ 类型（semantic） | 见 §6（多处） | 全 lowering |
| `fortran_type` | `str` | `""` | 原始 Fortran 类型串（meta 声明为 `""`） | `ast_to_hir.py:1661`；`symbol_collector.py:606/628/654-660` | `_cpp_type_to_fort` 等 |
| `storage_class` | `str` | `""` | `"LOCAL"｜"PARAM"｜"COMMON"｜"CRAY_POINTEE"` | `symbol_collector.py:607`（`"COMMON"`）；`cray_pointer_resolver.py:65-71`（`"CRAY_POINTEE"`/`"COMMON"`/`"PARAM"`/`"LOCAL"`） | `decl_resolution.py:656`（`not in ("", "LOCAL")`） |
| `is_parameter` | `bool` | `False` | PARAMETER 常量 | `symbol_collector.py:770`（属性）；`module_use_pass.py:410/413`；`save_param_pass.py:109` | `decl_resolution.py:653`、`dim_expr.py:50`、`const_expr.py:113` 等 |
| `is_save` | `bool` | `False` | SAVE 属性 | `symbol_collector.py:750/772`；`save_param_pass.py:104/144/161/203/248` | `save_param_pass`、`decl_hir` |
| `is_common` | `bool` | `False` | COMMON 成员 | `symbol_collector.py:608/614/630` | `stmt_hir.py:796/1744`、`decl_resolution.py:653` |
| `common_name` | `str` | `""` | COMMON 块名 | `symbol_collector.py:608/613/630/635` | COMMON 布局/降级 |
| `common_offset` | `int` | `0` | 块内字节偏移 | **—（无生产者、无读取者）** | **—（无）** |
| `is_equivalence` | `bool` | `False` | EQUIVALENCE 共享存储 | **无生产者**（见 §3.3） | `stmt_hir.py:796/1744`、`decl_resolution.py:654` |
| `equiv_base` | `str` | `""` | 别名基变量 | **—（无）** | **—（无）** |
| `equiv_offset` | `int` | `0` | 相对基址偏移 | **—（无）** | **—（无）** |
| `is_external` | `bool` | `False` | EXTERNAL 属性 | `symbol_collector.py:318/732/740/790` | ABI 分类、forward decl |
| `is_f90_pointer` | `bool` | `False` | POINTER 属性 | `symbol_collector.py:774` | 降级 |
| `is_f90_target` | `bool` | `False` | TARGET 属性 | `symbol_collector.py:776` | 降级 |
| `is_allocatable` | `bool` | `False` | ALLOCATABLE | `symbol_collector.py:778` | 降级 |
| `intent` | `str` | `""` | `"IN"｜"OUT"｜"INOUT"`（仅 dummy） | `symbol_collector.py:862`（从 `INTENT(...)` 属性切出） | `intent-in-is-the-predicate` 相关判定 |
| `is_public` | `bool` | `False` | PUBLIC | `symbol_collector.py:782` | 模块可见性 |
| `is_private` | `bool` | `False` | PRIVATE | `symbol_collector.py:780` | 同上 |
| `is_procedure` | `bool` | `False` | 该名是程序单元/ENTRY | `symbol_collector.py:203/245`；`symbol_table.py:285` | 名字歧义判定（`is_procedure`） |
| `is_cray_pointee` | `bool` | `False` | Cray pointer 的 pointee | `cray_pointer_resolver.py:53` | `cray_pointer_resolver.py:78`、`decl_resolution.py:307/654` |
| `cray_pointer_name` | `str` | `""` | 对应 Cray pointer 变量名 | `cray_pointer_resolver.py:54` | `cray_pointer_resolver.py:76-78`、`decl_resolution.py:307`、`implicit_resolver.py:115` |
| `is_assumed_char` | `bool` | `False` | `CHARACTER*(*)` | `char_len.py:47/77`（全局符号）、`char_len.py:74`（`HirParam`，非此处） | `abi/calling.py` |
| `is_array` | `bool` | `False` | 是数组 | `ast_to_hir.py:1662`；`symbol_collector.py:609/618/212/251/365`；`decl_resolution.py:374`（清空） | 全局 |
| `dimensions` | `List[HirDim]` | `[]` | 维度界 | `ast_to_hir.py:1663`；`symbol_collector.py:365/609/619`；`decl_resolution.py:374`（清空）；`stmt_hir.py:4652/4684`（降级期修正） | `array_layout` |
| `is_dummy` | `bool` | `False` | 单元形参 | `symbol_collector.py:220/230/259/274/698`（构造关键字 `is_dummy=True`，故无 `xxx.is_dummy =` 形态） | `decl_resolution.py:653`、降级 |
| `used_as_function` | `bool` | `False` | 在本单元被当函数/子程序调用 | `symbol_collector.py:522`（调用名扫描）、`:699`（`PROCEDURE(iface)` 声明） | 名字歧义判定（`used_as_function`） |
| `used_as_variable` | `bool` | `False` | 在本单元被当变量引用 | `symbol_collector.py:527`；`implicit_resolver.py:162`（构造关键字） | 名字歧义判定（`used_as_variable`） |
| `is_stmt_func` | `bool` | `False` | 语句函数 `F(X)=...` | `stmt_func_detect.py:124/128` | `stmt_hir.py:4133` |
| `stmt_func_params` | `List[str]` | `[]` | 语句函数形参名 | `stmt_func_detect.py:125/129` | `stmt_hir.py:655` |
| `is_elemental` | `bool` | `False` | ELEMENTAL 函数 | `symbol_collector.py:200/215/242/254` | 降级 |
| `init_value` | `Optional[HirExpr]` | `None` | 初值表达式 | `ast_to_hir.py:1664`；`symbol_collector.py:857`；`hollerith_resolve_pass.py:433` | `const_expr.py:122`、`decl_resolution.py:655`、`param_collect_pass.py:118/140` |
| `init_value_str` | `str` | `""` | 预格式化 C++ 初值串 | **无生产者**（见 §3.3） | `stmt_hir.py:4885`、`cray_pointer_resolver.py:122` |

### 3.2 `used_as_function` / `used_as_variable` 的语义

`nodes.py:120-126` 注释云云：单元自己的 scope 是「这个名字是变量还是过程」的
语义权威。代码证实：`SymbolCollectorPass` 通过 `collect_func_calls`
（`symbol_collector.py:496`）与 `collect_hir_var_names`
（`symbol_collector.py:524`）分别写 `used_as_function`（`:522`）与
`used_as_variable`（`:527`）；另有两个次要写入点：`:699`
（`PROCEDURE(iface)` 声明路径再写 `used_as_function`）与
`implicit_resolver.py:162`（为隐式变量构造 `HirSymbol` 时置
`used_as_variable=True`）。消费者应读这两个字段而非重扫 HIR
（`AGENTS.md` 规则 8）。

### 3.3 无生产者/无消费者字段（代码证实）

以下字段在 `src/hir/nodes.py` 声明，但在整个仓库（`src/`、`scripts_v2/`、
`tests/`）**没有任何生产代码写入**，其中部分也无读取者：

| 字段 | 状态 | 证据 |
|---|---|---|
| `common_offset` | 无写、无读 | `grep -rn common_offset src scripts_v2 tests` 仅命中 `nodes.py:93` |
| `equiv_base` | 无写、无读 | 仅命中 `nodes.py:95`（`entry_hir.py` 的 `_seed_entry_equiv_bases` 是**无关**的同名局部函数） |
| `equiv_offset` | 无写、无读 | 仅命中 `nodes.py:96` |
| `is_equivalence` | 无写，有读 | 读取点 `stmt_hir.py:796`、`stmt_hir.py:1744`、`decl_resolution.py:654`；无赋值点 |
| `init_value_str` | 无写，有读 | 读取点 `stmt_hir.py:4885`、`cray_pointer_resolver.py:122`；无赋值点。`decl_resolution.py:5/43/51` 的 docstring 声称该 pass 写 `init_value_str`，是**陈旧注释**（代码未证实） |

**结论**：`is_equivalence` 在生产路径恒为 `False`，`init_value_str` 恒为 `""`。
这五个字段（`common_offset`/`equiv_base`/`equiv_offset`/`is_equivalence`/
`init_value_str`）是**声明但未接通**的字段——其 docstring 描述的
COMMON/EQUIVALENCE 字节偏移与预格式化初值串在代码中并未落到 `HirSymbol` 上。
标注为 **`待确认`**：可能是历史遗留，或由未来的 pass 计划填写。
**不要据 docstring 认为它们携带有效值。**

---

## 4. 支撑符号结构

### 4.1 `HirParam`（`src/hir/nodes.py:137-145`）

| 字段 | 类型 | 默认 | 含义 | 写入者 |
|---|---|---|---|---|
| `name` | `str` | `""` | 形参名 | `ast_to_hir.py:632/639` |
| `cpp_type` | `Optional[CppType]` | `None` | 形参 C++ 类型 | `param_resolution.py:242/246/251/256/262/268/272`（`ParamTypeResolutionPass`） |
| `is_alternate_return` | `bool` | `False` | `*` 交替返回 | `ast_to_hir.py:634/639` |
| `is_assumed_char` | `bool` | `False` | `CHARACTER*(*)` | `char_len.py:74` |
| `is_optional` | `bool` | `False` | OPTIONAL | `ast_to_hir.py:635` |
| `is_value` | `bool` | `False` | VALUE（BIND(C) 传值） | `ast_to_hir.py:636` |

### 4.2 `HirEntry`（`src/hir/nodes.py:148-153`）

`name: str`、`params: List[HirParam]`、`body_index: int`（ENTRY 在父 body 的位置）。
写入者：`ast_to_hir.py` 的 `_scan_entry_points`/`_collect_parser_entries`
（`ast_to_hir.py:540-542`）。读取者：`entries.entry_names_of` 的消费者
（`lower_to_cppir.py:840/844/2960`、`call_abi_classifier.py:111`、
`entry_hir.py:1117`）。

### 4.3 `HirDim`（`src/hir/nodes.py:156-173`）——维度界

`HirDim` 表达**一个**维度界，有三种互斥形态（`nodes.py:159-167` 注释云云，
代码在 `dim_expr.array_layout` 中得到证实）：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `lower` | `Optional[int]` | `None` | 常量下界；`None` = 默认 1 |
| `upper` | `Optional[int]` | `None` | 常量上界；`None` = assumed-size 或 symbolic |
| `dim_expr` | `str` | `""` | 符号维度表达式（变量名 / `"*"` / `":"`） |
| `lower_expr` | `Optional[HirExpr]` | `None` | 已解析的非平凡下界表达式 |
| `upper_expr` | `Optional[HirExpr]` | `None` | 已解析的非平凡上界表达式 |

**形态互斥规则**（来自 `ast_to_hir._convert_dim_pair`，`ast_to_hir.py:1713-1750`）：
- `A(N)`：`upper=N`（`ast_to_hir.py:1722`）或 `upper_expr`（`:1726`）或 `dim_expr`（`:1710`）。
- `A(lo:hi)`：整对 `lower`/`upper`（`:1733-1734`）或 `lower_expr`/`upper_expr`（`:1736-1738`）。
- 当 `lo is None and hi is None and raw` 时返回 `HirDim(dim_expr=raw)`（`:1746-1747`）。

**权威渲染**：`dim_expr.array_layout`（`dim_expr.py:341-407`）是 `HirDim` 列表
→ `CppArrayType` 形状的**唯一**映射，返回
`(extents, lower_bounds, is_assumed, is_assumed_shape)`（`dim_expr.py:342-347`）。
extent 计算规则见 `dim_expr.py:366-405`：非平凡下界时 `extent=(upper)-(lb)+1`
（`:376-380`），`"*"` → `extent="0"` 且 `is_assumed=True`（`:390-393`），
`":"` → `extent="0"` 且 `is_assumed_shape=True`（`:394-395`）。

---

## 5. 语句：`HirStmt` 及其子类

### 5.1 `HirStmt` 基类（`src/hir/nodes.py:180-184`）

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `label` | `int` | `0` | Fortran 语句标号（0 = 无） |
| `source_loc` | `Any` | `None` | `SourceLocation`，供诊断/源映射 |

`source_loc` 的实际类型是 `src.diagnostics.SourceLocation`（frozen dataclass，
`file/line/col`，`src/diagnostics.py:28-37`），由 `ast_to_hir.py:701-705`
与 `ast_to_hir.py:1878` 写入。**注意**：`HirFormat` 覆盖了基类的 `label`
（`nodes.py:804`），因为 FORMAT 的 label 是查询键。

### 5.2 语句子类逐字段

| 类 | 定义 | 字段（类型=默认）|
|---|---|---|
| `HirAssignment` | `nodes.py:187-199` | `target: Optional[HirExpr]=None`；`value: Optional[HirExpr]=None`；`is_stmt_func: bool=False`；`is_assign_stmt: bool=False`（ASSIGN label TO var）|
| `HirCall` | `nodes.py:219-229` | `name: str=""`；`args: List[HirCallArg]=[]`；`alt_return_labels: List[int]=[]`；`keyword_args: List[Any]=[]`（`(dummy_lower, arg_index)` 对，lowering 据此重排 `args`）|
| `HirIf` | `nodes.py:232-242` | `condition: Optional[HirExpr]=None`；`then_body: List[HirStmt]=[]`；`else_if_blocks: List[HirElseIf]=[]`；`else_body: List[HirStmt]=[]`；`endif_label: int=0` |
| `HirElseIf` | `nodes.py:245-249` | `condition: Optional[HirExpr]=None`；`body: List[HirStmt]=[]` |
| `HirArithmeticIf` | `nodes.py:252-258` | `condition`；`neg_label: int=0`；`zero_label: int=0`；`pos_label: int=0` |
| `HirDoLoop` | `nodes.py:261-272` | `var_name: str=""`；`start/end/step: Optional[HirExpr]`；`body`；`is_do_while: bool=False`；`while_condition`；`terminal_label: int=0`；`construct_name: str=""` |
| `HirGoto` | `nodes.py:275-283` | `target_label: int=0`；`is_computed: bool=False`；`computed_labels: List[int]=[]`；`computed_expr`；`is_assigned: bool=False`；`label_variable: str=""` |
| `HirReturn` | `nodes.py:286-290` | `alternate_index: int=0`；`alternate_var: str=""` |
| `HirStop` | `nodes.py:293-296` | `message: str=""` |
| `HirContinue` | `nodes.py:299-302` | （无字段）|
| `HirCppDirective` | `nodes.py:305-313` | `text: str=""`（整行 C 预处理器指令，lowering 原样发射）|
| `HirDeclaration` | `nodes.py:316-354` | 见下 §5.3 |
| `HirStructureMember` | `nodes.py:357-382` | 见下 §5.4 |
| `HirStructureDef` | `nodes.py:385-389` | `name: str=""`；`members: List[HirStructureMember]=[]` |
| `HirInterfaceBlock` | `nodes.py:392-404` | `name: str=""`；`procedures: List[str]=[]`；`bind_c_names: Dict[str,str]={}`；`bind_c_params: Dict[str,list]={}`；`proc_return_types: Dict[str,str]={}` |
| `HirUseStmt` | `nodes.py:407-412` | `module_name: str=""`；`only_flag: bool=False`；`rename_pairs: List[tuple]=[]`（`(local_name, original_name)`）|
| `HirCycle` | `nodes.py:415-418` | `construct_name: str=""` |
| `HirExit` | `nodes.py:421-424` | `construct_name: str=""` |
| `HirSelectCase` | `nodes.py:427-432` | `expression`；`cases: List[HirCase]=[]`；`default_body: List[HirStmt]=[]` |
| `HirCase` | `nodes.py:435-439` | `selectors: List[HirCaseSelector]=[]`；`body: List[HirStmt]=[]` |
| `HirIoStmt` | `nodes.py:723-798` | 见下 §5.5 |
| `HirFormat` | `nodes.py:801-807` | `label: int=0`；`format_string: str=""`；`runtime_fmt: str=""`；`string_lits: Optional[List[str]]=None` |
| `HirDataStmt` | `nodes.py:810-813` | `pairs: List[HirDataPair]=[]` |
| `HirCrayPointerStmt` | `nodes.py:835-838` | `pairs: List[HirCrayPointerPair]=[]` |
| `HirEquivStmt` | `nodes.py:851-854` | `groups: List[List[HirEquivMember]]=[]` |
| `HirAllocate` | `nodes.py:857-861` | `allocations: List[HirAllocation]=[]`；`stat_var: str=""` |
| `HirDeallocate` | `nodes.py:884-897` | `names: List[str]=[]`；`targets: List[Optional[HirExpr]]=[]`；`stat_var: str=""` |
| `HirWhere` | `nodes.py:900-905` | `mask: Optional[HirExpr]=None`；`body: List[HirStmt]=[]`；`elsewhere: List[HirElsewhere]=[]` |
| `HirElsewhere` | `nodes.py:908-912` | `mask: Optional[HirExpr]=None`；`body: List[HirStmt]=[]` |
| `HirForall` | `nodes.py:928-933` | `indices: List[HirForallIndex]=[]`；`mask`；`body` |
| `HirPointerAssignment` | `nodes.py:940-946` | `pointer_name: str=""`；`target: Optional[HirExpr]=None`；`is_array: bool=False`；`array_bounds: List[Optional[HirExpr]]=[]` |
| `HirNullify` | `nodes.py:949-952` | `names: List[str]=[]` |

**辅助 dataclass（非 `HirStmt`/`HirExpr` 子类）**：

| 类 | 定义 | 字段 |
|---|---|---|
| `HirCallArg` | `nodes.py:202-216` | `expr: Optional[HirExpr]=None`；`arg_abi: str=""`（由 `CallABIClassifierPass` 写，`call_abi_classifier.py:217`）；`char_len: int=0`（`:249`）|
| `HirCaseSelector` | `nodes.py:442-447` | `is_default: bool=False`；`low/high: Optional[HirExpr]` |
| `HirDataPair` | `nodes.py:816-824` | `target: str=""`；`target_offset: int=0`；`target_substr_lo/hi: Optional[HirExpr]`；`value: Optional[HirExpr]=None`；`array_values: List[HirExpr]=[]` |
| `HirCrayPointerPair` | `nodes.py:827-832` | `pointer_name: str=""`；`pointee_name: str=""`；`pointee_dims: list=[]` |
| `HirEquivMember` | `nodes.py:841-848` | `name: str=""`；`indices: list=[]`；`offset: int=0`；`substr_start/substr_end: Any=None` |
| `HirAllocation` | `nodes.py:864-881` | `name: str=""`；`shape: List[Optional[HirExpr]]=[]`；`target: Optional[HirExpr]=None`；`char_len: Optional[HirExpr]=None` |
| `HirForallIndex` | `nodes.py:919-925` | `var: str=""`；`start/end/step: Optional[HirExpr]` |

> **`HirCallArg.arg_abi` 的取值词表**由 `abi.arg_classes.ARG_ABI_CLASSES` 拥有，
> 不能在 HIR 层导入（`hir` 在 `abi` 之上，`nodes.py:206-212`）。因此 **HIR 层
> 不复制该词表**。文档读者请到 `src/abi/arg_classes.py` 查真实成员。
> 代码中出现的字面量包括 `"char_star"`、`"char_star_null"`、`"array"`
> （`call_counts.py:47-49`）以及（按 `nodes.py:206-212` 注释）`"omitted"`、
> `"external_dummy"`。

### 5.3 `HirDeclaration`（`nodes.py:316-354`）——所有声明形式

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `var_type` | `str` | `""` | Fortran 类型关键字或属性关键字 |
| `kind` | `int` | `0` | 如 `INTEGER*8` → `kind=8` |
| `kind_name` | `str` | `""` | 未解析的 kind 选择子符号名（USE 导入常量），由 `KindResolutionPass` 解析 |
| `length` | `int` | `0` | `CHARACTER*10` → `10` |
| `length_name` | `str` | `""` | 未解析的 CHARACTER 长度符号名，由 `CharLenResolutionPass` 解析 |
| `length_inquiry` | `bool` | `False` | 长度为 `LEN(length_name)` |
| `length_expr` | `Optional[HirExpr]` | `None` | 未解析的长度表达式树，由 `CharLenResolutionPass` 解析 |
| `length_deferred` | `bool` | `False` | `CHARACTER(LEN=:)` 延迟长度 |
| `is_meta` | `bool` | `False` | `var_type` 是属性/语句关键字（PARAMETER/COMMON/DIMENSION/SAVE/EXTERNAL/NAMELIST/IMPLICIT），不是类型 |
| `variables` | `List[HirSymbol]` | `[]` | 该声明的变量 |
| `common_name` | `str` | `""` | COMMON 块名 |
| `implicit_rules` | `dict` | `{}` | `first_letter → (type, kind)` |
| `attributes` | `List[str]` | `[]` | SAVE/PARAMETER/ALLOCATABLE 等 |

**`is_meta` 权威**：`ast_to_hir.py:1612` 计算（`vt_upper in (...)`），
`ast_to_hir.py:1633/1649` 传入。`nodes.py:345-349` 注释云云它是「单一的
Fortran 关键字分类点」，代码在 `ast_to_hir.py:1612` 得到证实。

### 5.4 `HirStructureMember`（`nodes.py:357-382`）

`name`、`var_type="INTEGER"`、`kind=0`、`kind_name`、`char_len`、`length_name`、
`length_inquiry`、`length_expr`、`dimension: list=[]`、`initial_value: Any=None`、
`is_pointer: bool=False`、`is_allocatable: bool=False`。

### 5.5 `HirIoStmt`（`nodes.py:723-798`）——最大的语句节点

按语义分组（字段名 → 含义）：

- **通用**：`io_type`（"READ"/"WRITE"/"PRINT"/"OPEN"/"CLOSE"/…）、
  `unit: Any`（已解析单元号）、`fmt: str`、`fmt_label: int`、
  `fmt_expr: Optional[HirExpr]`、`rec: Any`、`pos: Optional[int]`、
  `io_list: List[Optional[HirExpr]]`、`internal_file: Any`。
- **OPEN/CLOSE 说明符**：`file`/`file_expr`、`status`/`status_expr`、
  `access`/`access_expr`、`form`/`form_expr`、`recl`、`action`/`action_expr`、
  `position`/`position_expr`、`delim`/`delim_expr`、`pad`/`pad_expr`、
  `blank`/`blank_expr`。
- **错误处理**：`err_label`、`end_label`、`iostat_var`。
- **INQUIRE 查询**：`exist_var`、`opened_var`、`named_var`、`number_var`、
  `recl_var`、`nextrec_var`、`name_var`、`sequential_var`、`direct_var`、
  `access_var`、`blank_var`、`formatted_var`、`form_var`、`pos_var`、`size_var`、
  `action_var`、`position_var`、`delim_var`、`pad_var`、`unformatted_var`、
  `stream_var`。
- **其他**：`newunit`、`advance`、`nml_group`、`namelist_vars`。

**关键区分**（代码注释 `nodes.py:776-789`，并由字段存在性证实）：
`pos`（`nodes.py:735`）是**读写流位置输入**，`pos_var`（`nodes.py:780`）是
**INQUIRE 查询输出**——同名不复用，避免「一个名字在一个语句里是输入、在另一个
语句里是输出」。同理 `action`/`delim`/`pad`（OPEN 输入）与
`action_var`/`delim_var`/`pad_var`（INQUIRE 输出）是**不同字段**。

---

## 6. 表达式：`HirExpr` 及其子类

### 6.1 `HirExpr` 基类（`nodes.py:959-974`）

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `cpp_type` | `Optional[CppType]` | `None` | **Fortran 语义类型**（kind/宽度/数组性）。不含 emission-form 决策 |
| `source_loc` | `Any` | `None` | `SourceLocation` |

`cpp_type` 的语义边界（`nodes.py:961-971` 注释云云，代码证实）：
它只承载 semantic type；COMMON `common_ref` 包装、Cray-pointee 解引用、
隐藏长度参数、ABI 宽度等 emission 决策**不编码在此**——它们由
`src/cpp_ir/emitter.py` 与 ABI 层决定。**例外**：HOLLERITH 字面量的目标类型
（REAL*8 等）由 Phase 4 的 `char_to_hollerith.py:177` /
`hollerith_resolve_pass.py:128/134/270/331/436` 覆盖写。

### 6.2 表达式子类逐字段

| 类 | 定义 | 字段（类型=默认）|
|---|---|---|
| `HirLiteral` | `nodes.py:977-982` | `value: Any=None`；`lit_type: str=""`；`kind: int=0` |
| `HirVariable` | `nodes.py:985-988` | `name: str=""` |
| `HirArrayRef` | `nodes.py:991-1003` | `name: str=""`；`indices: List[Any]=[]`（**混合形态**：标量下标是 `HirExpr`，范围下标是 `[lo, hi]` 对，元素可为 `None`）|
| `HirSubstringRef` | `nodes.py:1006-1014` | `name: str=""`；`start`；`end`；`step`；`indices: List[HirExpr]=[]`；`target: Optional[HirExpr]=None` |
| `HirBinaryOp` | `nodes.py:1017-1022` | `op: str=""`；`left`；`right` |
| `HirUnaryOp` | `nodes.py:1025-1029` | `op: str=""`；`operand` |
| `HirFunctionCall` | `nodes.py:1032-1038` | `name: str=""`；`args: List[HirCallArg]=[]`；`is_intrinsic: bool=False`；`cpp_intrinsic_name: str=""` |
| `HirMemberAccess` | `nodes.py:1041-1054` | `target: Optional[HirExpr]=None`；`member: str=""`；`indices: List[Any]=[]`（与 `HirArrayRef.indices` 同混合形态）|
| `HirImpliedDo` | `nodes.py:1057-1064` | `body: List[Optional[HirExpr]]=[]`；`var: str=""`；`start/end/step` |
| `HirArrayConstructor` | `nodes.py:1067-1070` | `elements: List[Optional[HirExpr]]=[]` |

**异构 `indices` 的设计**（`nodes.py:995-1001` 注释云云，代码证实）：
`HirArrayRef.indices` 的条目**故意不总是 `HirExpr`**：标量下标是 `HirExpr`，
范围下标（`a(1:2, 3)`）是 `[lo, hi]` 对（两端可为 `None`），也可能整体为 `None`
（子树转换失败）。lowering 用 `isinstance(i, (list, tuple))` 区分
（`array_use.py:145` 即如此判断 section）。

---

## 7. 子表达式 / 子语句体的**权威表**（HIR 层核心机制）

HIR 的 walker 遍布多个 pass 与 lowering。为避免每个 walker 各写一份「哪些字段
是子表达式/子 body」的清单（历史上导致调用被静默丢弃），HIR 层在
`nodes.py` 中**集中定义**这些权威结构。`AGENTS.md` 规则 8 与
`tests/unit/test_hir_expr_position_authority.py`、`test_hir_body_attr_authority.py`
对此 enforce。

### 7.1 平坦元组（历史形态，现由 class-keyed 表取代）

- `HIR_EXPR_CHILD_ATTRS`（`nodes.py:495-508`）：标量表达式字段名元组。
- `HIR_EXPR_ITEM_ATTRS`（`nodes.py:512-515`）：表达式列表字段名元组。
- `HIR_IO_CHAR_EXPR_ATTRS`（`nodes.py:454-456`）：I/O 字符表达式说明符字段
  （`status_expr`/`access_expr`/`form_expr`/`action_expr`/`position_expr`/
  `delim_expr`/`pad_expr`/`blank_expr`）。

> `src/passes/hir_utils.py:33-41` 注释明确：**`src/passes` 中已无 walker 读取
> 这两个平坦元组**；但元组仍由 `tests/unit/test_hir_child_attr_completeness.py`
> 对着 dataclass 字段校验。

### 7.2 class-keyed 权威 `HIR_EXPR_ATTRS_BY_CLASS`（`nodes.py:643`、`1078`）

由 `_build_expr_attrs_by_class()`（`nodes.py:596-640`）在**模块末尾**
（`nodes.py:1073-1078`，因 `from __future__ import annotations` 使注解是字符串，
必须等所有类定义完）构建。返回 `{class: (表达式字段名, ...)}`，来源三合一：

1. **注解反射**：`Optional[HirExpr]` / `List[HirExpr]` / `List[Optional[HirExpr]]`
   三种形状（`nodes.py:546-551`）。
2. `_EXPR_FIELDS_ANNOTATED_ANY`（`nodes.py:560-571`）：注解为 `Any`/`list`
   但实际持有表达式的字段（**手工声明**）。
3. `_EXPR_WRAPPER_FIELDS`（`nodes.py:579-593`）：注解是**包装类**（如
   `List[HirCallArg]`）而非 `HirExpr`，表达式在包装内一层。

`_build_expr_attrs_by_class` 对**字段名拼写错误**是**响亮失败**：若声明的字段
名不是真实 dataclass 字段，raise `AssertionError`（`nodes.py:632-637`）；若注解
无法解析，也 raise（`nodes.py:615-624`）。

### 7.3 取值接口 `hir_expr_positions(node)`（`nodes.py:646-662`）

返回 `node` **本类**直接持有的全部表达式**值**。它读
`HIR_EXPR_ATTRS_BY_CLASS.get(type(node), ())`（`nodes.py:660`）——即按**本节点的
类**取字段，而非在平坦元组里探测同名字段。值类型决定是否算表达式：
`str`/`int`/`float`/`bool`/`bytes`/`None` 不算；嵌套裸列表是范围对
（`[[lo, hi]]`），其元素算（`_collect_expr_value`，`nodes.py:665-680`）。

**为什么需要 class-keyed**（`nodes.py:517-543` 注释云云，代码逻辑证实）：
平坦 NAME-KEYED 元组中 `'shape'` 表示「某节点有 shape」而非「`HirAllocation`
有 shape」，walker 对**不含该字段的类** `getattr` 得 `None` 后静默跳过——
「不在本类」与「不在此节点」不可区分，而错的那个是静默的。

### 7.4 语句体权威 `CONSTRUCT_BODY_ATTRS`（`nodes.py:719-720`）

```
CONSTRUCT_BODY_ATTRS = ('body', 'then_body', 'else_body', 'else_if_blocks',
                        'cases', 'default_body', 'elsewhere')
```

`default_body`/`elsewhere` 是**独立条目**，因为它们是不同类上的不同属性
（`HirSelectCase` 有 `cases`+`default_body`；`HirWhere` 有 `body`+`elsewhere`，
后者是 `HirElsewhere` 列表）。`hir_utils.py:21-31` 重导出该表（从
`nodes.py` 导入）——即「哪些字段是 body」由 HIR 层决定，不由 `src/passes` 决定。

> 历史代价（注释云云，`nodes.py:700-718`）：该表曾有 3 个**不存在的**名字
> （`'elseif_bodies'`/`'elsewhere_body'`/`'where_body'`），而 8 个 pass 各自手写
> 四名版本，导致 WHERE/ELSEWHERE 分支中的 CALL 既不被分类也不被计数。

---

## 8. HIR 与 dict AST 的边界

HIR **比 dict AST 多携带**（`nodes.py:1-16` 注释云云；代码证实如下）：

1. **类型**：`HirExpr.cpp_type`（`nodes.py:973`）与 `HirSymbol.cpp_type`
   （`nodes.py:85`）。AST 中类型是散落的字符串/字典。
2. **符号引用**：`HirSymbol`（`nodes.py:76-134`）是已解析符号；AST 只有名字。
3. **SourceSpan**：`HirStmt.source_loc`（`nodes.py:184`）与
   `HirExpr.source_loc`（`nodes.py:974`），类型 `SourceLocation`
   （`src/diagnostics.py:28-37`）。由 `ast_to_hir.py:701-705` 与
   `ast_to_hir.py:1878` 写入，供诊断渲染 Fortran 位置。
4. **显式语义**：`HirDim` 的已解析界、`HirDeclaration.is_meta`、
   `HirSymbol.storage_class`、`used_as_function`/`used_as_variable` 等。

**AST→HIR 转换的「只做结构」原则**（`ast_to_hir.py:9-12` 注释云云）：
`FortranASTToHIRPass` 只做结构转换，语义分析（类型解析、隐式类型、COMMON 布局）
留给后续 pass。**但 `ast_to_hir` 并非纯结构**：它在
`_convert_decl_cpp_type`（`ast_to_hir.py:1752-1799`）已经为声明填 `cpp_type`
（`ast_to_hir.py:1646`），并在 `_make_decl_symbol`（`ast_to_hir.py:1653-1666`）
设置 `is_array`/`dimensions`/`is_common`。所以「AST→HIR 无类型」的注释
**不准确**——标注为 **与代码不符**。

---

## 9. 类型标注机制（`cpp_type`）

### 9.1 何时、被哪个 pass 填

- **`HirSymbol.cpp_type`**：多级填充，**先到先得**（多数写入点检查 `is None`）：
  1. `FortranASTToHIRPass`（pass 0）：`ast_to_hir.py:1646/1660`（仅结构可判的类型）。
  2. `SymbolCollectorPass`（pass 2）：`symbol_collector.py:350/369/616/637`。
  3. `ImplicitResolverPass`（pass 6）：`implicit_resolver.py:144/153/185`。
  4. `KindResolutionPass`（pass 8）：`kind_resolution.py:308/313`。
  5. `CharLenResolutionPass`（pass 9）：`char_len_resolution.py:403/406/438/441/536/542`。
  6. `DeclResolutionPass`（pass 15）：`decl_resolution.py:68/84/151/188/245/294/352/370/377`
     ——这是**最终权威**，把 `is_array+dimensions` 包成 `CppArrayType`
     （`decl_resolution.py:147-154`），并处理 `CppTemplateType` 等。
- **`HirParam.cpp_type`**：`ParamTypeResolutionPass`（pass 16）：
  `param_resolution.py:242/246/251/256/262/268/272`。
- **`HirExpr.cpp_type`**：`ExprTypeResolutionPass`（pass 28）：
  `expr_type_resolution.py:226`（顶层 walk）、`:505`（回填）、`:757`。
  另有 Hollerith 通道的覆盖写（`char_to_hollerith.py:177`、
  `hollerith_resolve_pass.py:128/134/270/331/436`）与
  `io_hir.py:504`（lowering 期）。

### 9.2 `ExprTypeResolutionPass` 的规则摘要

`_resolve_expr`（`expr_type_resolution.py:241-266`）按类型分派：
literal → `_literal_type`；variable → 符号表；array ref → 元素类型；
substring → 变量 CHARACTER 类型；binary/unary → kind 提升；call →
`callee_signatures[].return_type`；member → `struct_defs` 成员类型；
implied-do/constructor → body/elements 首元素类型。**无法解析时留 `None`，
绝不猜**（`expr_type_resolution.py:25-26`）。

`_promote`（`expr_type_resolution.py:80-135`）实现 Fortran 结果 kind 提升：
同类型→自身；整+整/实+实/复+复→更宽 kind；整+实→实；**复+实→复**（取实操作数
的组件宽度，`expr_type_resolution.py:123-128`）。

### 9.3 H008 强制非 `None`

`HIRPreLoweringValidationPass`（pipeline 索引 31，`pipeline_def.py:160`）以
`check_expr_types=True` 调 `validate_hir_units`
（`src/passes/hir_validation.py:57-63`）。`_validate_expr_types`
（`validation.py:84-102`）对每个 `HirExpr` 检查 `cpp_type is None` → H008
诊断。豁免见 §13.4。

---

## 10. 工具模块逐个

### 10.1 `src/hir/params.py`——单元 PARAMETER 唯一遍历

- **`collect_unit_param_decls(hir_units) -> Dict[str, Dict[str, HirDeclaration]]`**
  （`params.py:22-41`）：
  `{unit_name_lower: {param_name_lower: 声明它的 HirDeclaration}}`。遍历每个
  单元**及其 CONTAINS 子程序**（`params.py:30`，子程序只看自己的 PARAMETER，
  宿主关联由消费者另行处理）。PARAMETER 谓词：`var_type == "PARAMETER"` **或**
  `attributes` 含 `"PARAMETER"`（`params.py:35-36`）。
- **消费者**：`expr_type_resolution.py:179`（`self._unit_params`）、
  `hir_validation.py:56`（作为 `unit_params=`）、`type_decl_pass.py:415`。

### 10.2 `src/hir/entries.py`——单元 ENTRY 名唯一遍历

- **`entry_names_of(hu) -> Set[str]`**（`entries.py:17-19`）：返回
  `{e.name.lower() for e in hu.entries}`（无则空集）。
- **消费者**：`lower_to_cppir.py:840/844/2960`、`call_abi_classifier.py:111`、
  `lowering/entry_hir.py:1117`。

### 10.3 `src/hir/implicit.py`——默认隐式类型唯一权威

- `default_implicit_rules()`（`implicit.py:49-51`）：F77 默认表的**拷贝**
  （I–N→INTEGER，其余→REAL；`_DEFAULT_IMPLICIT` 建于 `implicit.py:40-46`）。
- `collect_implicit_rules(hu) -> (rules, is_implicit_none)`（`implicit.py:54-80`）：
  从默认表出发，应用单元每条 `IMPLICIT` 声明；`IMPLICIT NONE`（`implicit_rules`
  为空且是 list/dict）清空表并置 `is_implicit_none=True`（`implicit.py:73-77`）。
  规则值规范化为 `(type, kind)`（`_rule`，`implicit.py:26-36`）。
- `default_implicit_base(name) -> str`（`implicit.py:83-92`）：名字首字母 → 基础类型。
- `default_implicit_cpp_type(name, int_width=4, real_width=4) -> CppFundamentalType`
  （`implicit.py:95-117`）：委托 `src.type_mapping.fortran_to_cpp_type`；若映射出
  非 `CppFundamentalType` 则 raise `PipelineError`（`implicit.py:113-116`）。
- `default_implicit_type_name(name) -> str`（`implicit.py:120-122`）。
- **消费者**：`symbol_collector.py:288-289`、`implicit_resolver.py:211/240/306`、
  `param_collect_pass.py:230`、`blockdata_pass.py:308`、`common_layout.py:233-234`、
  `entry_hir.py:364/556/1195`、`param_resolution.py:221/272`、
  `forward_decls.py:661`、`operator_overload_resolve.py:217/252`、
  `generic_interface_resolve.py:322`、`expr_type_resolution.py:388/637`。

> **层归属说明**（`implicit.py:5-13` 注释云云，代码证实）：该模块放在 HIR 层，
> 使 `passes/` 与 `lowering/` 都能消费而**不跨层**（lowering 不得 import passes）。

### 10.4 `src/hir/dim_expr.py`——维度表达式与布局

| 函数 | 定义 | 语义 | 消费者 |
|---|---|---|---|
| `cpp_name_of(gs, name)` | `:26-34` | Fortran 名 → `cpp_name`；未知名原样返回 | `decl_hir.py:105`、`stmt_hir.py:884/2025/4724`、`expr_hir.py:1444` |
| `is_param_array(gs, name)` | `:37-53` | 该名是否为 PARAMETER 数组（`is_parameter` 且 `cpp_type` 是 `CppArrayType`）| `decl_hir.py:106`、`decl_resolution.py:335` |
| `raw_array_names_from_param_globals(param_globals)` | `:56-77` | `ctx.param_globals` 中 `is_c_array=True` 的名字集 | **无调用者**（dead）|
| `dim_bound_to_str(expr, resolve_name, is_raw_array=None)` | `:125-205` | 维度界 `HirExpr` → C++ 串；支持 literal/variable/unary/binary/array element/intrinsic call | `decl_hir.py:103`、`stmt_hir.py:882/2023/4722`、`expr_hir.py:1442`、`equiv_hir.py:366-374` |
| `fold_const_extent(s)` | `:272-299` | 折叠 `+ - *` 整数常量 extent 串；**不折叠 `/` 与 `**`**（`dim_expr.py:289-292`）| `common_lowering.py:322/326`、`decl_resolution.py:456` |
| `array_layout(dimensions, gs)` | `:341-407` | `HirDim` 列表 → `(extents, lower_bounds, is_assumed, is_assumed_shape)` | `param_resolution.py:96/161/225`、`decl_resolution.py:150/180/237/293` |

运算符括号规则：`_BIN_LEVEL`（`dim_expr.py:85`）最低号绑定最紧；`_ASSOCIATIVE`
（`dim_expr.py:91`）= `("+", "*")`——`-`/`/` 不结合，始终保留括号
（`dim_expr.py:88-90`）。`**` 渲染为 `pow(...)` 调用（`dim_expr.py:167`），
故原子、无需括号。

### 10.5 `src/hir/const_expr.py`——KIND/length 常量求值

- **`eval_kind_constant(expr, gs, seen=None) -> Optional[int]`**（`const_expr.py:22-123`）：
  求值一个常量整型表达式为 kind 值。支持 literal、`+`/`-`/`*`/`//`（整除）、
  一元、`KIND(...)`（`const_expr.py:63-82`）、命名常量引用（`HirVariable`，
  递归解析 `sym.init_value`，`const_expr.py:83-122`）。**只解析 PARAMETER 符号**
  （`const_expr.py:113-121`：非 PARAMETER 的初值不是常量表达式）。
  查找顺序：`lookup_current` → `lookup_global` → `intrinsic_module_kind`
  （`const_expr.py:104-112`）。循环引用返回 `None`（`const_expr.py:85-87`）。
- **消费者**：`kind_resolution.py:160/258`、`char_len_resolution.py:310/495`、
  `expr_hir.py:3001`、`type_decl_pass.py:378-379`。

### 10.6 `src/hir/array_use.py`——「是否被整体使用」

- **`names_used_whole(hir_units, rank_of) -> Dict[str, Set[str]]`**
  （`array_use.py:62-85`）：`{unit_name_lower: {name_lower}}`，名字只要**任一**
  引用不是「标量元素下标且 arity 匹配」就入选。同名单元**取并集**（保守方向，
  `array_use.py:73-77`）。
- **allow-list 而非禁用清单**（`array_use.py:28-36` 注释云云，代码证实）：
  `_walk`（`array_use.py:88-171`）只把 `HirArrayRef`（arity 匹配、非 section、非
  vector subscript）视为安全；`HirVariable`（`:106-111`）、`HirSubstringRef`
  （`:122-139`）、`HirDataPair`（`:112-121`）等一律标记。
- **消费者**：`decl_resolution.py:634/647`（决定 `CppArrayType.local_inline_storage`，
  `decl_resolution.py:680`）。

### 10.7 `src/hir/call_counts.py`——每被调者最大 ABI 槽数

- **`collect_call_arg_counts(h_units, gs=None) -> (totals, visibles, hiddens)`**
  （`call_counts.py:97-117`）：每个被调者（小写名）的
  `(最大总槽, 最大可见槽, 最大隐藏 CHARACTER 长度槽)`。
  隐藏槽从 `HirCallArg.arg_abi`/`char_len` 读（`call_counts.py:45-50`）——
  即 `CallABIClassifierPass` 写在 HIR 上的分类**是唯一权威**，计数不得重新推导。
  可见/隐藏**分开**返回，因为**两个最大值可能来自不同调用点**
  （`call_counts.py:106-109`）。
- **`max_call_arg_counts(h_units, gs=None)`**（`call_counts.py:120-131`）：
  兼容包装，只返回 `{name: total}`，供 `ForwardDeclPass`（`forward_decls.py:569`）。
- **消费者**：`call_arg_count.py:46-49`（写 `ctx.call_arg_counts` /
  `_visible_counts` / `_hidden_counts`）；测试 `test_hir_where_elsewhere_walk.py`、
  `test_hir_io_list_traversal.py`。
- `_unit_bodies`（`call_counts.py:89-94`）递归包含 CONTAINS 子程序
  （内部子程序降级为 lambda，其 CALL 仍产生 ABI 实参）。

---

## 11. `src/hir/validation.py`——H001–H008

入口 **`validate_hir_units(...)`**（`validation.py:27-81`），签名含 `symbols`
（可选）、`external_module_use`、`check_expr_types`、`unit_params`、
`module_rename_map`、`hosts`。对每个单元跑 `_validate_unit`（总是）、
`_validate_names`（当 `symbols is not None`）、`_validate_expr_types`
（当 `check_expr_types`），并递归 `hu.contains`（`validation.py:73-80`，
`hosts` 逐层追加）。

### 11.1 检查表

| 码 | 检查 | 实现位置 | 触发条件 |
|---|---|---|---|
| **H001** | FUNCTION 单元无名字 | `validation.py:276-277` | `kind==FUNCTION and not name` |
| **H002** | `is_stmt_func` 赋值的 target 必须是 `HirArrayRef` | `validation.py:282-287` | target 非 `HirArrayRef` |
| **H003** | 语句函数至少一个 dummy 下标 | `validation.py:288-290` | `HirArrayRef.indices` 为空 |
| **H004** | Cray POINTER 缺 pointer 名 | `validation.py:294-299` | `pair.pointer_name` 空 |
| **H005** | Cray POINTER 缺 pointee 名 | `validation.py:300-302` | `pair.pointee_name` 空 |
| **H006** | PURE 过程含 I/O 语句 | `validation.py:305-310` | `hu.is_pure` 且 body 含 `HirIoStmt` |
| **H007** | 变量引用无法解析到符号 | `validation.py:149-211` | 见 §11.2 |
| **H008** | 表达式 `cpp_type` 为 `None` | `validation.py:84-102` | 见 §11.3 |

### 11.2 H007（名字解析门）

`_validate_names`（`validation.py:149-211`）：设当前单元
（`symbols.set_current_unit`，`validation.py:179`），遍历每个变量引用
（`_iter_var_refs`，`validation.py:238-259`），对每个名字依次**放行**：
- 空名或 `_` 开头（`validation.py:186`）；
- member-chain slice（`HirSubstringRef.target is not None`，`validation.py:187-189`）；
- 首字符非字母/`_`（数字 token，`validation.py:190-191`）；
- USE 导入名（`ext_imports`，含宿主链，`validation.py:192`）；
- 单元自己的 PARAMETER（`unit_params_local`，`validation.py:195-196`）；
- USE-rename 别名（`rename_local`，`validation.py:197-198`）；
- intrinsic-module 常量（`_is_intrinsic_module_constant`，`validation.py:199/227-235`）；
- 最后 `symbols.lookup(low)` 或宿主链查找（`_lookup_in_hosts`，`validation.py:201-203`
  / `:214-224`）。

否则 emit H007（`validation.py:204-208`）。

> **`_iter_var_refs` 的特例**（`validation.py:242-247`）：`HirBinaryOp(op="=")`
> 只检查右操作数——左侧是名字/target，不是变量引用。

### 11.3 H008（表达式类型门）

`_validate_expr_types`（`validation.py:84-102`）：对 `_iter_hir_exprs`
（pre-order 反射遍历，`validation.py:132-146`）得到的每个表达式，若
`cpp_type is None` 且非豁免 → H008。

### 11.4 H008 豁免（`_is_h008_exempt`，`validation.py:105-129`）

1. intrinsic 调用（`HirFunctionCall.is_intrinsic`，`validation.py:115-116`）——
   结果类型在 runtime/intrinsic 域解析；
2. 空数组构造器（`validation.py:117-118`）；
3. 操作数豁免的二元/一元运算（`validation.py:119-122`）；
4. 全元素豁免的数组构造器/implied-DO（`validation.py:123-128`）。

### 11.5 两个调用点

| pass | 位置 | 调用 |
|---|---|---|
| `HIRValidationPass`（pipeline 索引 1）| `src/passes/hir_validation.py:30` | `validate_hir_units(ctx.hir_units or [])`——**仅结构检查，无 kwargs** |
| `HIRPreLoweringValidationPass`（索引 31）| `src/passes/hir_validation.py:57-63` | `symbols=`、`external_module_use=`、**`check_expr_types=True`**、`unit_params=`、`module_rename_map=` |

`check_expr_types=True` **仅在** `hir_validation.py:61` 出现一次
（默认在 `validation.py:31` 为 `False`）。校验失败是**致命**的
（`hir_validation.py:32-34/65-67`：`if dc.has_errors: return PassResult.failure`）。

---

## 12. 遍历 / 访问模式

HIR **没有 visitor 类**。遍历是**反射 + 权威表**的组合：

1. **表达式位置**：`hir_expr_positions(node)`（§7.3）——按本节点类取表达式值。
   规则：读 `HIR_EXPR_ATTRS_BY_CLASS[type(node)]`，用值类型判表达式。
2. **语句体**：`CONSTRUCT_BODY_ATTRS`（§7.4）——`getattr(n, attr)` 若为 list 则递归。
3. **全表达式反射**（校验用）：`validation._iter_hir_exprs`（`validation.py:132-146`）
   ——遍历 dataclass 字段，list/单值递归。
4. **变量引用反射**：`validation._iter_var_refs`（`validation.py:238-259`），含 `"="` 特例。
5. **调用收集**：`src/passes/hir_utils.collect_func_calls`
   （`hir_utils.py:316-321`）→ `_collect_func_calls_walk`（`hir_utils.py:257-313`）：
   每个节点**恰好访问一次**（bodies 走 `CONSTRUCT_BODY_ATTRS`，表达式走
   `hir_expr_positions`，CALL 实参单独走 `HirCallArg`）。
6. **变量名收集**：`hir_utils.collect_hir_var_names`（`hir_utils.py:210-224`）——
   `_HirVarCollector` 类（`hir_utils.py:47-208`）。
7. **通用 dataclass walk**：`array_use._walk`（`array_use.py:88-171`）——**泛型**
   遍历 dataclass 字段，只对两个非字段引用（I/O 格式说明符 `HirIoStmt.fmt`、
   `HirDataPair.target`、`HirSubstringRef.name`）特判，其余由字段遍历覆盖。

**设计约束**（多处注释云云，代码证实）：walker 必须 (a) 对**值类型**判断是否是
节点（`HirIoStmt.rec` 常是 int，`io_list` 项常是 str）；
(b) 不能假设某属性存在于所有节点（walker 见到各种类的节点）。

---

## 13. pass → HIR 字段写入总表

下表列出**会写 HIR 字段**的 pass（仅列 HIR 字段写入；pass 的 ctx 字段另计）。
"读"表示该 pass 主要读 HIR。

| pipeline 索引 / pass | 文件 | 写入的 HIR 字段 |
|---|---|---|
| 0 `FortranASTToHIRPass` | `ast_to_hir.py` | 构建**全部**节点；`ctx.hir_units`（`:289`）；`HirUnit` 字段（`:525-539`）；`HirParam`（`:632-639`）；`HirSymbol`（`:1653-1666`）；`HirDim`（`:1703-1750`）；`source_loc`（`:701-705/1878`）|
| 1 `HIRValidationPass` | `hir_validation.py` | （只读）|
| 2 `SymbolCollectorPass` | `symbol_collector.py` | `is_procedure`（`:199/203/224/241/245/267`）；`cpp_name`/`is_dummy`（`:220/230/259/274/698` 及构造点 `:198/346/358/520/606/628/737/830/902`）；`used_as_function`（`:522/699`）；`used_as_variable`（`:527`）；`is_common`/`common_name`/`storage_class`/`cpp_type`/`dimensions`（`:605-619/627-640`）；`is_save`（`:750/753/772`）；`is_parameter`（`:770`）；`is_f90_pointer`（`:774`）；`is_f90_target`（`:776`）；`is_allocatable`（`:778`）；`is_private`（`:780`）；`is_public`（`:782`）；`is_external`（`:318/732/737-738/740/790`）；`intent`（`:862`）；`init_value`（`:857`）；`cpp_type`（`:347/350/369/841/890`）|
| 3 `ModuleUsePass` | `module_use_pass.py` | `HirSymbol.is_parameter`（`:410` 在 `HirDeclaration.variables` 符号上；`:413` 在全局符号上）；为模块名创建裸全局 `HirSymbol`（`:313-315`）|
| 4 `CrayPointerResolverPass` | `cray_pointer_resolver.py` | `is_cray_pointee`（`:53`）；`cray_pointer_name`（`:54`）；`storage_class`（`:65-71`）；`ctx.cray_pointer_names`（`:76-78`）|
| 5 `StatementFunctionPass` | `stmt_func_detect.py` | `HirAssignment.is_stmt_func`（`:74`）；`HirSymbol.is_stmt_func`/`stmt_func_params`（`:124-129`）|
| 6 `ImplicitResolverPass` | `implicit_resolver.py` | `HirSymbol.cpp_type`（`:144/153/185`）；`HirUnit.return_type`（`:220`）；`used_as_variable`（`:162`，构造关键字——**非 SymbolCollector 的唯一写入点**）|
| 7 `EntryExpanderPass` | `entry_expander.py` | 只写 `ctx.entry_info`（`:51`），不写 HIR 字段 |
| 8 `KindResolutionPass` | `kind_resolution.py` | `HirStructureMember.kind`（`:276`）；`HirDeclaration.kind`（`:285`）；`HirSymbol.cpp_type`（`:308/313`）；`HirUnit.return_type`（`:321`）|
| 9 `CharLenResolutionPass` | `char_len_resolution.py` | `HirDeclaration.length`（`:247/392`）/`length_name`（`:248`）/`length_expr`（`:249`）；`HirStructureMember.char_len`（`:291`）/`length_name`（`:292`）/`length_expr`（`:293`）；`HirSymbol.cpp_type`（`:403/406/438/441/536/542`）；`HirUnit.return_type`（`:244/253`）|
| 10–14,17–22 分析 pass | `common_layout.py`/`format_collector.py`/`namelist_resolve_pass.py`/`cross_file_map.py`/`array_result_pass.py`/`callee_signature_pass.py` 等 | 多数写 `ctx.*`（布局、FORMAT 映射、跨文件映射、callee 签名），不改 `HirSymbol`/`HirExpr`。**例外**：`NamelistResolvePass` 写 `HirIoStmt.namelist_vars`/`nml_group`（`namelist_resolve_pass.py`）|
| 15 `DeclResolutionPass` | `decl_resolution.py` | `HirSymbol.cpp_type`（`:68/84/151/188/245/294/352/370/377`）；`cpp_name`（`:72/86/99/103`）；`is_array`（`:373`，清空）；`dimensions`（`:374`，清空）；就地改 `CppArrayType`（`lower_bounds`/`is_assumed_size`/`is_assumed_shape` `:182-184/241-243`，`is_c_array` `:614`，`local_inline_storage` `:680`）|
| 16 `ParamTypeResolutionPass` | `param_resolution.py` | `HirParam.cpp_type`（`:242/246/251/256/262/268/272`）；并改所生成 `CppArrayType` 的形状（`:171-179/191-192`）|
| 20 `CharLenPass` | `char_len.py` | `HirSymbol.is_assumed_char`（`:47/77`）；`HirParam.is_assumed_char`（`:74`）|
| 27 `ExprTypeResolutionPass` | `expr_type_resolution.py` | **每个** `HirExpr.cpp_type`（`:226/505/757`）|
| 28 `CallABIClassifierPass` | `call_abi_classifier.py` | `HirCallArg.arg_abi`（`:217`）；`HirCallArg.char_len`（`:249`）|
| 29 `CallArgCountPass` | `call_arg_count.py` | `ctx.call_arg_counts`/`_visible_counts`/`_hidden_counts`（`:46-49`）|
| 31 `HIRPreLoweringValidationPass` | `hir_validation.py` | （只读，门禁）|
| 32 `SaveParamPass` | `save_param_pass.py` | `HirSymbol.is_save`（`:104/144/161/203/248`）；`is_parameter`（`:109`）|
| 33 `ParamCollectPass` | `param_collect_pass.py` | 读 `sym.init_value`（`:118/140`）；填充 `ctx.param_globals` |
| 35 `CharToHollerithPass` | `char_to_hollerith.py` | `HirLiteral.lit_type`（`:175`）/`.value`（`:176`）/`.cpp_type`（`:177`）|
| 36 `HollerithResolvePass` | `hollerith_resolve_pass.py` | `HirExpr.cpp_type`（`:128/134/270/331/436`）；`HirLiteral.lit_type`（`:269`）；`HirSymbol.init_value`（`:433`）|
| 37 `LowerToCppIRPass` | `lower_to_cppir.py` | 读全部；写 `cpp_name`（`:860/944`，符号重命名）|

---

## 14. 不确定点与矛盾点汇总

1. **死字段**：`HirSymbol.common_offset`、`equiv_base`、`equiv_offset` 无任何
   读写点；`is_equivalence`、`init_value_str` 无生产写入者（恒为 `False`/`""`）。
   §3.3 有完整证据。**不要依赖 docstring 认为它们有值。**
2. **dead 函数**：`dim_expr.raw_array_names_from_param_globals`（`dim_expr.py:56-77`）
   全仓无调用者。
3. **注释与代码不符**：`ast_to_hir.py:9-12` 声称「只做结构转换」，但该 pass 实际
   填 `cpp_type`/`dimensions`/`is_common`（`ast_to_hir.py:1646/1662/1665`）。
4. **pass 计数不一致**：`pipeline_def.py:9` 写 40，`:65` 写 42，实际 42；
   `_PHASE2_PASSES` 头注释写 16 实际 15。相位索引从 Phase 3 起比注释编号少 1。
5. **`is_dummy` 无 `=` 形态写入**——仅以构造关键字 `is_dummy=True` 传入
   （`symbol_collector.py:220/230/259/274`），易被 grep 漏掉。
6. **`HirExpr.cpp_type` 的例外覆盖**：Hollerith 通道在 Phase 4 覆盖 Phase 3 写的
   semantic type（`nodes.py:968-971` 注释云云；`char_to_hollerith.py:177` 证实）。
7. **`待确认`**：`HirDirective`（`nodes.py:305-313`）的 `text` 由谁写入、
   `HirStructureDef`/`HirInterfaceBlock`/`HirUseStmt` 各字段在 Phase 2 的具体
   写入者——本文按需覆盖了消费面，但未穷举这三个节点的全部生产点。
8. **`HirCallArg.arg_abi` 词表**不在 HIR 层（`nodes.py:206-212`）；真实成员须查
   `src/abi/arg_classes.py` 的 `ARG_ABI_CLASSES`。

---

## 15. 相关测试（enforcement 网）

| 测试 | 钉住的不变量 |
|---|---|
| `tests/unit/test_hir_child_attr_completeness.py` | 每个表达式子字段都在 `HIR_EXPR_CHILD_ATTRS`/`HIR_EXPR_ITEM_ATTRS`（反射对比）|
| `tests/unit/test_hir_expr_position_authority.py` | class-keyed 权威完备；`Any` 补充表不遗漏；类计数固定 |
| `tests/unit/test_hir_body_attr_authority.py` | 无 walker 手写 body 属性表；表只含真实字段 |
| `tests/unit/test_hir_expr_positions.py` | 每个 walker 端到端触达每个表达式位置（43 个 (walker, position) 对）|
| `tests/unit/test_pass_diagnostics.py:87` | **只有** `ast_to_hir.py` 读 `input_data` |
| `tests/unit/test_hir_validation.py` | H001–H007 各触发条件 |
| `tests/unit/test_expr_type_resolution.py` | H008 / `ExprTypeResolutionPass` |
