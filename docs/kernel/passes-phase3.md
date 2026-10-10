# 管线 Phase 3 — 流分析 & ABI 分类 + pre-lowering gate（9 个 Pass）

> 读者假定完全不了解本项目。本文只依据 `src/` 代码下结论；注释与 docstring 仅用于定位，
> 凡只能由注释支撑的结论都显式标注「注释云云，代码未证实」。每条论断附 `相对路径:行号`。
> 文档描述的是 `/home/lurker/deepf2c` 当前工作树（分支 `corpus-agnostic-onboarding`）。

---

## 0. 本阶段的位置、契约与阅读方式

### 0.1 阶段边界

管线共 6 个 Phase，本阶段是 **Phase 3：Flow & ABI**（`src/passes/pipeline_def.py:133-161`）：

```
_PHASE3_PASSES = [
    OperatorOverloadResolvePass(),   # 24
    FlowAnalysisPass(),              # 25
    GenericInterfaceResolvePass(),   # 26
    CrossFileIncludePass(),          # 27
    ExprTypeResolutionPass(),        # 28
    CallABIClassifierPass(),         # 29
    CallArgCountPass(),              # 30
    ForwardDeclPass(),               # 31
    HIRPreLoweringValidationPass(),  # 32
]
```

（`src/passes/pipeline_def.py:133-161`；序号 0-23 属于 Phase 1/2，0-8 见
`pipeline_def.py:93-111`，Phase 2 见随后注释 16 个 pass。）

Phase 3 的输入是 **已经过 Phase 1/2 分析、类型化并交叉引用过的 HIR**（`ctx.hir_units`）、
**作用域符号表**（`ctx.global_symbols`）、以及 Phase 2 产出的各种跨单元映射。Phase 3 的
输出分成两类：

1. **原地改写 HIR**（`hir_units` 被标为 `produces`）：把泛型/重载调用改写成具体过程名；
   给每个 HIR 表达式填 `cpp_type`；给每个调用实参填 `arg_abi` / `char_len`。
2. **新增 ctx 侧表**：`flow_info`、`file_includes`、`call_arg_counts` 三兄弟、
   `_external_fwd_decls`。

Phase 4（`_PHASE4_PASSES`，`pipeline_def.py:163` 起）才做实际 lowering；Phase 3 的产物就是
lowering 可以「直接读、无需再推导」的前提，最后一个 pass 正是把这一点变成硬门禁。

### 0.2 通用 Pass 契约（`src/passes/infrastructure.py`）

每个 pass 都是 `Pass` 的子类（`infrastructure.py:394-431`），声明：

| 属性 | 含义（`infrastructure.py:410-418`） |
|---|---|
| `name` | 字符串标识，管线去重/依赖门禁用它 |
| `description` | 人类可读说明，仅文档用途 |
| `requires: Set[str]` | 本 pass **读取**的 ctx 字段 |
| `produces: Set[str]` | 本 pass **写入**（赋值或原地改写）的 ctx 字段 |
| `optional: bool` | 默认 `False`；仅当 `True` 时依赖缺失才跳过 |

依赖门禁在 `PassPipeline._dependency_gate`（`infrastructure.py:594-619`）实现：

- 计算 `unmet = p.requires - _produced`（`infrastructure.py:629-631`）；
- `unmet` 且 `p.optional` → 打印 `[SKIP]` 并跳过（`infrastructure.py:605-608`）；
- `unmet` 且非 optional → 抛 `PassDependencyError`（`infrastructure.py:617-619`），
  即**未满足依赖是致命错误，不是警告**。

**本阶段 9 个 pass 全部是 `optional=False`**（即都未覆盖 `optional` 属性，用基类默认值
`False`；逐文件确认：`operator_overload_resolve.py:48-53`、`flow_analysis.py:82-87`、
`generic_interface_resolve.py:69-75`、`cross_file.py:102-110`、
`expr_type_resolution.py:162-170`、`call_abi_classifier.py:40-45`、
`call_arg_count.py:37-43`、`forward_decls.py:68-79`、`hir_validation.py:49-52`）。
因此它们任何一个的 `requires` 在运行时不被满足，整个转换就失败。

PassResult（`infrastructure.py:123-144`）：`success(output, diagnostics)` 或
`failure(diagnostics, partial_output)`。Phase 3 中只有 gate pass 会返回 failure
（见 §9），其余 8 个恒返回 `PassResult.success(input_data)`。

字段的「写入」定义（AGENTS.md 的 produces 语义）：**赋值和原地改写（`ctx.X[k]=v`）
都算写入**。所以把 `hir_units` 里的节点字段改掉也算写入 `hir_units`。

### 0.3 顺序约束（为什么必须是这个顺序）

`pipeline_def.py` 在调用点之间插了 4 段注释，逐条对应一次真实事故。这些注释是
**代码结构的约束声明**，其约束本身由后续 pass 的读取行为强制（下面各节给出消费方行号）：

| 约束 | 依据 | 强制方式（消费方） |
|---|---|---|
| `CallABIClassifierPass` 必须在 `ExprTypeResolutionPass` **之后** | `pipeline_def.py:139-142` | classifier 的 `_get_char_len` 读 `HirExpr.cpp_type`（`call_abi_classifier.py:459-467`），而该字段只有类型 pass 填 |
| `CallArgCountPass` 必须在 `CallABIClassifierPass` **之后** | `pipeline_def.py:144-151` | `collect_call_arg_counts` 读 `HirCallArg.arg_abi` / `char_len`（`call_counts.py:45-49`） |
| `ForwardDeclPass` 必须在 `CallABIClassifierPass` **之后** | `pipeline_def.py:152-158` | `max_call_arg_counts` 同样读 `arg_abi`（`forward_decls.py:569` → `call_counts.py:45-49`） |
| `HIRPreLoweringValidationPass` 是本阶段最后一个 | `pipeline_def.py:160` | 其 H007/H008 依赖符号表、`external_module_use`、`module_rename_map`、以及类型 pass 填好的 `cpp_type` |

此外还有两条隐含顺序（不在注释里，但由 `requires` 强制）：

- `GenericInterfaceResolvePass` 读 `module_proc_map`（`generic_interface_resolve.py:73-74`），
  该字段由 Phase 2 的 `ModuleUsePass` 产出（`module_use_pass.py:74`）。
- `ExprTypeResolutionPass` 在 `_call_type` 里专门处理「泛型解析已被改写」的情形
  （`expr_type_resolution.py:630-639`）：它必须能处理 `GenericInterfaceResolvePass` 改写过
  的名字，而泛型 pass 又必须先于它运行（`pipeline_def.py:136` 在 `:138` 之前）。

**注意一个解读陷阱**：`HIRValidationPass`（Phase 1 第 1 个 pass，`pipeline_def.py:95`）
与本阶段的 `HIRPreLoweringValidationPass` 是**父子类关系**，前者的 `name` 是 `"hir-validate"`，
后者是 `"hir-pre-lowering-gate"`（`hir_validation.py:21,49`）。二者不可混淆。

### 0.4 本阶段产出的 ctx 字段一览

| 字段 | 精确形态 | 生产者 | 主要消费者 |
|---|---|---|---|
| `hir_units`（原地） | `List[HirUnit]`，节点字段被改写 | 全部 5 个改写型 pass | Phase 4 lowering |
| `flow_info` | `Dict[str, FlowUnitInfo]`，键 = `unit.name.lower()`（无名→`"_program_"`） | `FlowAnalysisPass` | `lower_to_cppir.py:2985-2997` |
| `file_includes` | `Dict[file_id, {"includes": List[str], "forward_decls": List[str]}]` | `CrossFileIncludePass` | `lower_to_cppir.py:1159-1160` |
| `call_arg_counts` | `Dict[callee_lower, int]`（最大**总** ABI 槽数） | `CallArgCountPass` | `lower_to_cppir.py:752`、`unit_hir.py:142`、`call_hir.py:415` |
| `call_arg_visible_counts` | `Dict[callee_lower, int]`（最大可见实参数） | `CallArgCountPass` | 同上 `:753 / :143 / :416` |
| `call_arg_hidden_counts` | `Dict[callee_lower, int]`（最大隐藏 CHARACTER 长度槽数） | `CallArgCountPass` | 同上 `:754 / :144 / :417` |
| `_external_fwd_decls` | `Dict[normpath(source_path), List[Tuple[str, str]]]` | `ForwardDeclPass` | `lower_to_cppir.py:1320`（`_merge_external_fwd_decls`） |

`ctx` 的字段声明位置：`infrastructure.py:239-241`（三个 counts）、`:244`（`file_includes`）、
`:247`（`flow_info`）、`:300`（`_external_fwd_decls`）。

### 0.5 本阶段依赖的两个「共享遍历权威」

AGENTS.md 规则 #8 要求：凡是多处消费的 HIR 事实，其遍历必须只有一份。Phase 3 里有两个
这样的权威，几乎每个 pass 都通过它们下降 HIR：

**（A）`hir_expr_positions(node)`**（`src/hir/nodes.py:646-662`）——按**节点类**（class-keyed）
返回该节点直接持有的所有表达式值，读取 `HIR_EXPR_ATTRS_BY_CLASS`。它取代了旧的「平铺
属性名元组」：后者是 name-keyed，含义是「某个节点有这个字段」，因此对包装节点
（`HirCase` / `HirElseIf` / `HirElsewhere`）和裸 range 对 `[[lo, hi]]` 是盲的。
值的类型决定是否为表达式：`str/int/float/bool/bytes/None` 不是，嵌套裸 list（range 对）
会展开（`nodes.py:665-673`）。

**（B）`CONSTRUCT_BODY_ATTRS`**（`src/hir/nodes.py:719-720`）——语句体（body container）
的属性名元组：

```
('body', 'then_body', 'else_body', 'else_if_blocks', 'cases', 'default_body', 'elsewhere')
```

`src/passes/hir_utils.py:20-31` 从 `src/hir/nodes.py` 重新导出它，并说明：它曾在本文件
以三个不存在的名字定义（`elseif_bodies` / `elsewhere_body` / `where_body`），且被 8 个
pass 各自手写一份四名字版本。

**为何反复强调这两个权威**：Phase 3 里几乎每个 pass 的 docstring 都记录了「手写遍历漏掉
某个分支 → 生成的 `.cpp` 编译不过」的事故（如 `cross_file.py:349-363` 的 ELSEWHERE、
`call_counts.py:61-66` 的 ELSEWHERE、`generic_interface_resolve.py:218-231` 的 `gen(j)+1`）。
本文在每处只引用代码当前的做法，不重述其历史。

---

## 1. `OperatorOverloadResolvePass`

文件：`src/passes/operator_overload_resolve.py`（290 行）。

| 项 | 值 |
|---|---|
| `name` | `"operator-overload-resolve"`（`:48`） |
| `requires` | `{"interface_map", "hir_units", "global_symbols"}`（`:52`） |
| `produces` | `{"hir_units"}`（`:53`） |
| `optional` | `False`（未覆盖） |

### 1.1 职责

解析 Fortran 的**运算符重载**与**赋值重载**（`INTERFACE OPERATOR(...)` /
`INTERFACE ASSIGNMENT(=)`）：把 `a + b` 这种二元运算、`x = y` 这种赋值，改写成对
被匹配的具体过程的调用，匹配依据是实参的 C++ 类型名（`:1-6`）。

### 1.2 数据结构（模块级）

`_OP_TO_INTERFACE`（`:23-35`）把 HIR 的运算符字符串映射到 `interface_map` 里的泛型键：

| HIR op | interface_map 键 |
|---|---|
| `+` | `operator(+)` |
| `-` | `operator(-)` |
| `*` | `operator(*)` |
| `/` | `operator(/)` |
| `.EQ.` | `operator(.EQ.)` |
| `.NE.` / `.LT.` / `.LE.` / `.GT.` / `.GE.` | `operator(.NE./.LT./.LE./.GT./.GE.)` |
| `//` | `operator(//)` |

注意：**没有 `**`**，也没有 `.AND.` / `.OR.` / `.NOT.`（`:23-35`）。因此幂运算与逻辑运算
永不通过本 pass 解析。

### 1.3 `run()` 逐步（`:55-82`）

1. `interface_map = ctx.interface_map or {}`；**若为空则直接返回成功**（`:56-58`）。
   这是本 pass 的快速短路：没有泛型接口就没有可解析的东西。
2. `h_units = ctx.hir_units or []`（`:60`）。
3. **建 `contained_index`**（`:63-68`）：遍历所有顶层 `hu` 的 `hu.contains`，把
   `child.name.lower() → child`（HirUnit）登记。注意：**只登记 CONTAINS 子程序名字**，
   键是小写。这是本 pass 匹配具体过程时唯一的签名来源。
4. **建扁平 `type_cache`**（`:70-73`）：遍历 `gs.items()`（`global_symbols.items()`），
   对每个 `sym.cpp_type is not None` 且 `hasattr(name)` 且 `name` 非空的符号，
   记 `type_cache[sym_name] = sym.cpp_type.name`。**这是 name-keyed 扁平视图，
   后写覆盖**——同一名字在多个单元里的不同类型会互相覆盖。
5. 对每个顶层 `hu`：`_walk_body(hu.body, ...)`；然后对每个 `hu.contains` 子程序：
   `_walk_body(child.body, ...)`（`:75-80`）。

### 1.4 `_walk_body` 与 `_walk_stmt`（`:84-129`）

`_walk_body`（`:84-94`）用**带下标的 while 循环**（不是 for），因为 `_walk_stmt` 可能返回
一个替换节点：若返回值非 `None`，则 `body[i] = replaced`（`:91-93`）。这是本 pass
唯一能**替换语句**的机制。

`_walk_stmt`（`:96-129`）的分支：

1. **赋值重载**（`:100-104`）：若 `stmt` 是 `HirAssignment`，调 `_resolve_assignment`；
   返回值非 `None` 时直接 `return` 它（于是整条赋值语句被替换成一个 `HirCall`）。
2. **递归进分支体**（`:108-112`）：遍历 `CONSTRUCT_BODY_ATTRS`，对每个 list 递归
   `_walk_body`。（覆盖 IF/ELSEIF/ELSE、DO、SELECT CASE cases + default、WHERE/ELSEWHERE。）
3. **二元运算重载**（`:114-118`）：若 `stmt` 是 `HirAssignment` 且 `stmt.value` 是
   `HirBinaryOp`，调 `_resolve_binary_op`；非 None 时 `stmt.value = resolved`
   （返回值是一个 `HirFunctionCall`，即把运算改写成函数调用表达式）。
4. **I/O list**（`:120-127`）：若 `stmt` 有 `io_list`：对其中每个 `HirBinaryOp` 做
   `_resolve_binary_op` 并回写 `io_list[i]`；对每个 `HirFunctionCall` 调
   `_resolve_func_call`（原地改 `call.name`）。
5. `return None`（`:129`）。

### 1.5 三个解析入口

**`_resolve_assignment`（`:131-157`）**

- 键 `"assignment(=)"`（`:136`）；`specific_procs = interface_map.get(key)`，无则 None。
- `tgt_type = _get_expr_type(stmt.target, ...)`；`val_type = _get_expr_type(stmt.value, ...)`；
  任一为假则放弃（`:141-144`）。
- `arg_types = [tgt_type, val_type]`；`_match_procedure`；无匹配则 None。
- 返回 `HirCall(name=matched, args=[HirCallArg(expr=stmt.target), HirCallArg(expr=stmt.value)])`
  （`:151-157`）。**注意**：新建的 `HirCallArg` 没有 `arg_abi` / `char_len`
  —— 那会由**更晚的** `CallABIClassifierPass` 填（本 pass 在管线第 24 位，
  classifier 在第 29 位）。

**`_resolve_binary_op`（`:159-189`）**

- `op_iface = _OP_TO_INTERFACE.get(expr.op)`；无则 None（`:164-166`）。
- `specific_procs = interface_map.get(op_iface)`；无则 None（`:168-170`）。
- `left_type = _get_expr_type(expr.left, ...)`；`right_type = ...`；任一为假放弃（`:172-175`）。
- `_match_procedure([left_type, right_type])`；无匹配 None。
- 返回 `HirFunctionCall(name=matched, args=[HirCallArg(expr.left), HirCallArg(expr.right)],
  is_intrinsic=False)`（`:182-189`）。

**`_resolve_func_call`（`:191-205`）**：与 `GenericInterfaceResolvePass._resolve_call`
同形：`cname = call.name.lower()`；`specific_procs = interface_map.get(cname)`；取
`_get_arg_types`；`_match_procedure`；命中则 `call.name = matched`（`:205`）。

### 1.6 类型推导规则

**`_get_expr_type`（`:207-235`）**

| 输入 | 结果 |
|---|---|
| `None` | `None`（`:211-212`） |
| `HirVariable` | `type_cache.get(name.lower())`，缺失则 `default_implicit_type_name(name)`（`:212-217`） |
| `HirLiteral` | 按 `lit_type` 给**默认宽度**的名字（见下） |
| `HirFunctionCall` | `None`（`:233-234`）——**嵌套调用无法参与匹配**，整个重载放弃 |
| 其它 | `None`（`:235`） |

literal 分支（`:218-232`）与实参分支同构：

| `lit_type` | 产生的类型名 |
|---|---|
| `INTEGER` | `default_int_type_name(int_width)` |
| `REAL` | `default_real_type_name(real_width)` |
| `COMPLEX` | `complex_ctor_name(True)` |
| `LOGICAL` | `default_logical_type_name(int_width)` |
| 其它 | `default_int_type_name(int_width)` |

注意 `COMPLEX` 一律用 `complex_ctor_name(True)`（`:229`），不区分单双精度。

**`_get_arg_types`（`:237-267`）**：逐 `call.args`；`HirCallArg` 时取 `.expr`；
`None` → `"void"`；`HirVariable` → cache/implicit；`HirLiteral` → 同上表；
其它 → **整个返回 `None`**（`:265-266`）。

### 1.7 `_match_procedure`（`:269-290`）

```
for sp in specific_procs:                 # 按 interface_map 里的顺序
    child = contained_index.get(sp)       # 必须是某个单元的 CONTAINS 子程序
    if not child: continue
    if len(child.params) != len(arg_types): continue
    for hp, atype in zip(child.params, arg_types):
        if hp.cpp_type is None: -> 不匹配
        pname = hp.cpp_type.name
        if pname != atype: -> 不匹配
    -> 返回 sp
return None
```

要点：
- **按顺序取第一个匹配**（`:272`），没有歧义检测。
- 匹配键是 `hp.cpp_type.name` 与实参类型名的**字符串相等**（`:284-286`）。
- 具体过程必须能在 `contained_index` 里找到；否则跳过。这意味着**模块过程**（定义在
  别的模块的 `CONTAINS`）在本 pass 里**无法被匹配**——这与 §3 的
  `GenericInterfaceResolvePass` 不同，后者有 `module_proc_map` 单候选兜底
  （`generic_interface_resolve.py:386-389`）。

### 1.8 与 `GenericInterfaceResolvePass` 的差异（重要）

| 维度 | OperatorOverloadResolvePass | GenericInterfaceResolvePass |
|---|---|---|
| 变量类型来源 | 扁平 `type_cache`（`:70-73, :214`） | 先按**调用单元自身作用域** `lookup_in_unit`，再落扁平 cache（`generic_interface_resolve.py:310-317`） |
| 接口可见性 | 直接查全局 `interface_map` | 按单元**收窄**接口集（`_interface_scope_for`，`generic_interface_resolve.py:137-201`） |
| 无签名兜底 | 无（必须命中 `contained_index`） | `module_proc_map` 单候选兜底（`generic_interface_resolve.py:386-389`） |
| 是否替换语句 | 是（赋值 → `HirCall`，`:151`） | 否（只改 `call.name`） |

`operator_overload_resolve.py` 的注释里**没有** scoped 化的痕迹；它的 `_match_procedure`
是更早的简单版本。这是代码事实，非评价。

### 1.9 消费方与顺序约束

- 消费方是 Phase 4 lowering（读改写后的 HIR）。
- 顺序约束：本 pass 第 24 位，`GenericInterfaceResolvePass` 第 26 位——两者互不依赖，
  但都在类型相关 pass 之前；`_get_expr_type` 只读 `global_symbols`（Phase 1 产出）和
  `interface_map`（Phase 2 产出 `type_decl_pass.py:38`），不读 `cpp_type`。

---

## 2. `FlowAnalysisPass`

文件：`src/passes/flow_analysis.py`（269 行）。

| 项 | 值 |
|---|---|
| `name` | `"flow-analysis"`（`:82`） |
| `requires` | `{"hir_units"}`（`:86`） |
| `produces` | `{"flow_info"}`（`:87`） |
| `optional` | `False` |

### 2.1 职责

分析 Fortran 的老式流控结构：带标号的 `DO` 循环、共享终结语句的 DO、GOTO 跳出/重入、
`ASSIGN` / 计算 GOTO / 算术 IF / 带备选返回的 `RETURN`，把结果写进 `ctx.flow_info`
供 lowering 消费（`:1-9`）。

### 2.2 数据结构

**`DoLoopFlowInfo`**（`:36-48`，`@dataclass`）：

| 字段 | 类型 | 含义 |
|---|---|---|
| `stmt_index` | int | DO 语句在 `hu.body` 里的下标 |
| `var_name` | str | 循环变量（小写；无变量→空串） |
| `terminal_label` | int | 终结语句标号（0 = 无） |
| `terminal_stmt_index` | int | 带该标号的语句下标（-1 = 未找到） |
| `body_first` | int | 循环体首个语句下标 |
| `body_last` | int | 循环体末语句下标（含）；Pass 3 会改成终结语句下标 |
| `is_shared_terminal` | bool | 多个 DO 共享同一终结标号 |
| `exit_gotos` | `List[int]` | 跳出本循环的 GOTO 目标标号 |
| `is_infinite` | bool | 无循环变量的 DO |

**`FlowUnitInfo`**（`:50-68`）：

| 字段 | 类型 | 含义 |
|---|---|---|
| `unit_name` | str | 单元名（原始大小写） |
| `label_to_stmt` | `Dict[int,int]` | 标号 → 语句下标 |
| `do_loops` | `List[DoLoopFlowInfo]` | 按 body 顺序 |
| `assigned_targets` | `Dict[str, Set[int]]` | ASSIGN 目标变量名 → 可能的标号值集合 |
| `assign_label_codes` | `Dict[int,int]` | 标号 → 按首次出现序的 1-based 码 |
| `computed_gotos` | `List[dict]` | `{index, expr, labels}` |
| `alt_returns` | `List[dict]` | `{index, alt_index, alt_var}` |
| `stmt_to_do` | `Dict[int,int]` | 语句下标 → 所属 DO 在 `do_loops` 里的下标（-1 = 无） |

### 2.3 `run()` 逐步（`:89-99`）

```
flow_info = {}
for hu in ctx.hir_units:
    uname = hu.name.lower() if hu.name else "_program_"   # :94
    flow_info[uname] = self._analyse_unit(hu)             # :95-96
ctx.flow_info = flow_info
```

**只有键的形态**：`Dict[str, FlowUnitInfo]`。注意 `run()` **不递归 `hu.contains`**
（`:93-96` 只遍历顶层 `h_units`），所以 CONTAINS 子程序没有自己的 `flow_info` 条目。
（lowering 侧 `_load_unit_flow` 也是按 `name` 查 `ctx.flow_info`，`lower_to_cppir.py:2985-2986`。）

### 2.4 `_analyse_unit`（`:103-126`）——5 个 Pass

| Pass | 行 | 做什么 |
|---|---|---|
| 1 | `:107-110` | 遍历 `hu.body`，`label = getattr(stmt,'label',0) or 0`；有则 `label_to_stmt[label] = i` |
| 2 | `:113` | `_analyse_do_loops`：找 DO、建嵌套、终结语句链接 |
| 3 | `:116-118` | 对每个 DoLoopFlowInfo，若有 `terminal_label` 且 `terminal_stmt_index>=0`，`body_last = terminal_stmt_index` |
| 4 | `:121` | `_collect_goto_flow`：GOTO/ASSIGN/算术 IF/RETURN |
| 5 | `:124` | `_collect_assign_targets(hu.body, info)`：递归找嵌套 ASSIGN |

### 2.5 `_analyse_do_loops`（`:128-157`）

- `do_stack`（当前嵌套的 DO 下标栈）、`do_by_label`（终结标号 → DO 下标）。
- 遍历 `hu.body`，**先** `stmt_to_do[i] = do_stack[-1] if do_stack else -1`（`:133`）。
  即：一条 DO 语句本身归属**外层**循环（若在栈顶即外层），然后才入栈。
- 非 `HirDoLoop` 继续（`:134-135`）。
- 构造 `DoLoopFlowInfo`：`stmt_index=i`、`var_name=stmt.var_name.lower() if ... else ""`、
  `terminal_label=stmt.terminal_label`、`body_first=i+1`、
  `body_last=i+len(stmt.body)`、`is_infinite=not stmt.var_name`（`:136-143`）。
- `do_idx = len(info.do_loops)`；append；`do_stack.append(do_idx)`（`:144-146`）。
- 有 `terminal_label` 时（`:147-155`）：
  - `existing = do_by_label.get(label)`；若已存在，把**双方** `is_shared_terminal` 置 True
    （`:149-152`）；
  - `do_by_label[label] = do_idx`；
  - `terminal_stmt_index = label_to_stmt.get(label, -1)`。
- `_mark_do_body(stmt.body, do_idx, i+1)`（`:157`）。

**`_mark_do_body`（`:259-263`）**：对 body 里每个位置 j，`stmt_to_do[start_offset+j] = do_idx`。
只标记**一层**（不递归），且**会覆盖**外层已有的标记。因此嵌套 DO 里，内层 DO 的 body
标记为内层（因为内外层循环体在 body 里是不同区段，覆盖只发生在同一位置）。

> 代码事实：`_analyse_do_loops` 只遍历 `hu.body`（`:132`），所以**嵌在 IF/CASE 等构造体
> 内部的 DO 不会被本 pass 建条目**。`_collect_assign_targets`（§2.8）会递归进构造体，
> 但 DO 循环分析不会。是否为设计取舍，代码未说明——`待确认`。

### 2.6 `_collect_goto_flow`（`:159-166`）

遍历 `hu.body`：`HirGoto` → `_collect_goto_stmt`；**无论是否 GOTO** 都调
`_collect_assign_flow(stmt, i, info)`（`:161-166`）。

### 2.7 GOTO / ASSIGN 细节

**`_collect_goto_stmt`（`:168-197`）**：
- `target = stmt.target_label`；有目标时求 `_enclosing_do`；若 `>=0` 且
  `target_idx < dl.body_first or target_idx > dl.body_last`，则加入该 DO 的
  `exit_gotos`（去重）（`:178-186`）。
- `is_assigned and label_variable` → `assigned_targets.setdefault(var.lower(), set())`
  （初始化空集，稍后由 ASSIGN 填）（`:188-189`）。
- `is_computed` → `computed_gotos.append({"index": i, "expr": str(stmt.computed_expr) if
  ... else "", "labels": list(stmt.computed_labels)})`（`:191-197`）。

**`_collect_assign_flow`（`:199-227`）**：
- `HirAssignment` 且 `is_assign_stmt`：`target` 若属于 `_NAMED_EXPRS`（`HirVariable` /
  `HirArrayRef` / `HirSubstringRef` / `HirFunctionCall`，`:29`）则取 `.name.lower()`；
  `value` 是 `HirLiteral` 且其 `.value` 是 `int` 时，加入 `assigned_targets[var]`
  （`:201-209`）。
- `HirArithmeticIf`：三个标号 `neg_label/zero_label/pos_label`，凡落在所属 DO 之外则加入
  `exit_gotos`（`:210-220`）。
- `HirReturn` 且 `alternate_index or alternate_var` → `alt_returns.append({...})`
  （`:221-227`）。

### 2.8 `_collect_assign_targets`（`:229-257`）——递归

遍历 `body`：对 ASSIGN 语句填 `assigned_targets`，并在首次见到某标号值时按 1-based
顺序填 `assign_label_codes`（`:242-244`）。然后：

- `for attr in CONSTRUCT_BODY_ATTRS:` 递归每个 list 属性（`:247-250`）；
- **之后**（同缩进，非循环内）又单独取 `else_if_blocks` 并把每个 `eif.body` 递归一次
  （`:251-257`）。

> 代码事实：`else_if_blocks` 同时在 `CONSTRUCT_BODY_ATTRS` 里（`nodes.py:719-720`），
> 所以其 body 被**走了两遍**。对 `assigned_targets`（set）和 `assign_label_codes`
> （有 `not in` 守卫）两次遍历是幂等的，**当前无行为差异**。

**`_enclosing_do`（`:265-269`）**：`info.stmt_to_do.get(stmt_index, -1)`。

### 2.9 写出字段与消费方

`ctx.flow_info: Dict[str, FlowUnitInfo]`（`produces`，`:87`）。
消费方 `lower_to_cppir.py:2983-2997`：按当前单元名取 `FlowUnitInfo`，用
`do_loops` 建 `(var_name, terminal_label) → DoLoopFlowInfo` 查表，并把
`is_shared_terminal` 的标号收集成 `set`，作为键 `'_shared'` 塞进这张查表 dict
（`:2997`）——注意这是**往查表里塞一个特殊键**，不是塞进 `FlowUnitInfo`。
lowering 里 `stmt_hir.py:2983-2984` 读 `flow_info.get('_shared')` 判断共享终结。

---

## 3. `GenericInterfaceResolvePass`

文件：`src/passes/generic_interface_resolve.py`（389 行）。

| 项 | 值 |
|---|---|
| `name` | `"generic-interface-resolve"`（`:69`） |
| `requires` | `{"interface_map", "hir_units", "global_symbols", "module_proc_map"}`（`:73-74`） |
| `produces` | `{"hir_units"}`（`:75`） |
| `optional` | `False` |

### 3.1 职责

把**泛型接口名**的调用（`CALL gen(...)` / `x = gen(...)`）改写成按实参类型匹配到的
**具体过程名**（`:1-12`）。纯分析 + 字符串改名，**不 lowering、不替换语句结构**。

### 3.2 `run()`（`:82-135`）

1. `interface_map = ctx.interface_map or {}`；空则直接成功（`:83-85`）。
2. 建 `contained_index`（`:91-96`）：遍历所有顶层 `hu.contains`，`child.name.lower() → child`。
3. 建扁平 `type_cache`（`:114-117`）：与 §1.3-4 同构（`gs.items()` 里取 `cpp_type.name`）。
4. `module_proc_map = ctx.module_proc_map or {}`（`:120`）。
5. 对每个顶层 `hu`：
   - `unit_interface_map, unit_contained = _interface_scope_for(hu, h_units, interface_map,
     contained_index)`（`:123-124`）；
   - `_walk_body(hu.body, ..., unit_name=(hu.name or "").lower())`（`:125-127`）；
   - 对每个 `hu.contains` 子程序，用**子程序自己的 unit_name** 再走一遍 body
     （`:128-133`）——注释说明：子程序有自己作用域，其 dummy 必须由它自己回答。

### 3.3 `_interface_scope_for`（`:137-201`）——接口收窄

这是本 pass 与 §1 最大的语义差别。全局 `interface_map` 把**所有**单元的 INTERFACE 合并成
一张表，`h_units` 又是全部 MODULE；若不收窄，单元 A 会拿单元 B 的泛型接口去解析。

收窄规则：

1. `family = [hu] + hu.contains`（`:168`）。
2. `visible = family`，再加**被 family 中任一单元 `USE` 的模块**（`:172-181`）：
   扫描 family 各单元 body 里的 `HirUseStmt`，收集 `module_name.lower()` 到 `used`，
   然后对 `h_units` 里 name 在 `used` 中的模块 append 进 `visible`。
3. `declared` = visible 各单元 body 里的 `HirInterfaceBlock`（有 name 且 procedures 非空）
   的名字集合（`:182-187`）。
4. `scoped_procs` = `contained_index` 中「child 是某个 visible 单元的 contains 子程序」的项
   （`:195-198`）。
5. `scoped_ifaces = {n: interface_map[n] for n in declared if n in interface_map}`（`:199-200`）。

返回值 `(scoped_ifaces, scoped_procs)`（`:201`）。

### 3.4 遍历（`:203-256`）

**`_walk_expr_calls`（`:33-59`，模块级函数）**：递归访问表达式里的所有
`HirCall`/`HirFunctionCall`。
- 若 expr 是 call → 先 `visit(expr)`（**父先于子**，`:50-51`）；
- 若 expr 是 list → 逐项递归（`:52-55`）；
- 若无 `__dataclass_fields__` → 停（`:56-57`）；
- 否则对 `hir_expr_positions(expr)` 逐项递归（`:58-59`）。

**`_walk_body`（`:203-216`）**：逐语句调 `_walk_stmt`。
**`_walk_stmt`（`:218-256`）**：
- 若 stmt 本身是 call → `_resolve_call`（`:232-234`）；
- 对 `hir_expr_positions(stmt)` 的每个 child 走 `_walk_expr_calls(child, _visit)`，
  其中 `_visit = _resolve_call`（`:236-247`）；
- 对 `CONSTRUCT_BODY_ATTRS` 里的 list 递归 `_walk_body`（`:251-256`）。

### 3.5 `_resolve_call`（`:258-279`）

```
cname = call.name.lower()
specific_procs = interface_map.get(cname)     # 这里传进来的已是收窄后的表
if not specific_procs: return
arg_types = self._get_arg_types(call, type_cache, int_width, real_width, unit_name)
if not arg_types: return
matched = self._match_procedure(specific_procs, arg_types, contained_index, module_proc_map)
if matched: call.name = matched               # :279 原地改
```

### 3.6 `_get_arg_types`（`:281-340`）——按调用单元作用域

逐 `call.args`，取 `a.expr`（若 `HirCallArg`）或 `a`：

| 输入 | 结果 |
|---|---|
| `None` | `"void"`（`:300-301`） |
| `HirVariable` | ① 若 `self._gs` 是 `ScopedSymbolTable` 且 `unit_name` 非空 → `gs.lookup_in_unit(unit_name, vname)`，取其 `cpp_type.name`；② 否则/缺失 → 扁平 `type_cache.get(vname)`；③ 仍缺 → `default_implicit_type_name(vname)`（`:302-322`） |
| `HirLiteral` | 按 `lit_type` 给**文件默认宽度**的名字：INTEGER→`default_int_type_name(int_width)`、REAL→`default_real_type_name(real_width)`、COMPLEX→`complex_ctor_name(True)`、LOGICAL→`default_logical_type_name(int_width)`、其它→INTEGER 默认（`:323-337`） |
| 其它 | **整个返回 `None`**（复杂表达式无法解析）（`:338-339`） |

注释（`:288-296`）记录了一个实测：`LA_ISNAN(scale)` 在 `slassq` 里曾取到 `dlassq` 注册的
DOUBLE `scale`，因而不匹配单精度 `SISNAN`——这是引入 `lookup_in_unit` 的原因。
（注释云云；代码里 `:310-317` 确有该 lookup。）

### 3.7 `_match_procedure`（`:342-389`）

```
typable = [sp for sp in specific_procs if sp in contained_index]   # :364
for sp in typable:
    child = contained_index[sp]
    if len(child.params) != len(arg_types): continue
    for hp, atype in zip(child.params, arg_types):
        if hp.cpp_type is None: 不匹配
        pname = hp.cpp_type.name
        if pname != atype: 不匹配
    -> return sp
if typable:            # 有签名可查但都不匹配
    return None        # :382-385 不做无签名的猜测
procs = module_proc_map or {}
if len(specific_procs) == 1 and specific_procs[0] in procs:
    return specific_procs[0]   # :386-389 唯一模块过程 → 无签名也解析
return None
```

兜底的条件很严格：**候选中一个都不可查签名**（`typable` 为空），且**恰好一个**候选，
且它在 `module_proc_map` 里（即确知是模块过程）（`:382-389`）。多于一个就放弃——注释说
「猜会静默绑错过程」（`:361-362`）。

### 3.8 写出字段与消费方

`produces = {"hir_units"}`：原地改 `HirCall.name` / `HirFunctionCall.name`（`:279`）。
消费方：`ExprTypeResolutionPass._call_type` 专门为「泛型已改名的调用」留了兜底
（`expr_type_resolution.py:630-639`，因为它发生在 `SymbolCollectorPass` 之后，
符号表里没有改写后的名字）；以及 Phase 4 lowering。

---

## 4. `CrossFileIncludePass`

文件：`src/passes/cross_file.py`（580 行）。

| 项 | 值 |
|---|---|
| `name` | `"cross-file-include"`（`:102`） |
| `requires` | `{"func_def_file", "file_id_to_header", "interface_map", "struct_defs", "global_symbols", "entry_info", "hir_units", "type_decls"}`（`:106-109`） |
| `produces` | `{"file_includes"}`（`:110`） |
| `optional` | `False` |

### 4.1 职责

扫描所有 HIR 单元体，找出「调用了定义在**别的文件**里的过程」的地方，生成每个文件需要的
`#include` 指令（`:92-100`）。

### 4.2 输出形态

```
ctx.file_includes: Dict[file_id, {"includes": List[str], "forward_decls": List[str]}]
```

- 键 `file_id`（`hu.file_id`，`:126-128`）。
- `"includes"`：渲染成带双引号的字符串，如 `'"header.h"'`（`:563`、`:293-294`）。
- 两个 list 都经过 `list(set(...))` 去重（`:151-154`），**因此顺序不确定**。
- `"forward_decls"`：**代码事实：`sc.forward_decls` 在本文件内没有任何 `.append`**
  （`grep -n forward_decls src/passes/cross_file.py` 只命中声明 `:130`、构造 `:136`、
  输出 `:153`、以及一处注释 `:397`）。所以该 list **恒为空**。

### 4.3 `run()` 逐步（`:112-157`）

1. 取 `self._gs = ctx.global_symbols`、`func_def_file`、`file_id_to_header`、
   `interface_map`（`:113-116`）。
2. `sf_names_by_unit = _stmt_func_names_by_unit(ctx)`（`:117`）——用**单元作用域**里的
   `is_stmt_func` 符号建 `{unit_lower: Set[str]}`（`:202-219`）。
3. `entry_names = _collect_entry_names(ctx)`（`:118`）——从 `ctx.entry_info` 里取
   每个 entry 的 `name.lower()`（`:221-228`）。
4. `struct_names, local_var_names = _cross_file_names(ctx, entry_names)`（`:119-120`）：
   - `struct_names`：所有 `ctx.struct_defs` 里 `sd.name.lower()`（`:233-236`）；
   - `local_var_names`：`ctx.global_symbols.items()` 里**非 external** 的名字，再
     **减去 entry_names**（`:237-240`）。
5. 按 `hu.file_id` 分组 `ctx.hir_units`（`:124-126`）。
6. 对每个 `fid`：建空 `includes`/`forward_decls`；对每个 `hu` 建一个 `_ScanContext`
   （`:133-146`）并 `_scan_hir_unit(hu, sc)`；然后 `_scan_derived_type_refs(ctx, fid, units,
   includes)`（`:149`）；最后 `file_includes[fid] = {...}`（`:151-154`）。

### 4.4 `_ScanContext`（`:25-89`）

把每次扫描要传的上下文打包成一个对象：

| 字段 | 类型 | 用途 |
|---|---|---|
| `current_fid` | str | 当前文件 id |
| `includes` | `List[str]` | 累积的 include 字符串（**按引用共享**，`:135`） |
| `forward_decls` | `List[str]` | 累积的 forward decl（恒空，见 §4.2） |
| `func_def_file` | `Dict[str, Set[DefSite]]` | 名字 → 定义点集合 |
| `file_id_to_header` | `Dict[str, str]` | 文件 id → 头文件名 |
| `unit_param_names` | `Set[str]` | 当前单元的参数名（每个 `_scan_hir_unit` 重设） |
| `interface_map` | `Dict[str, list]` | 泛型接口名 |
| `sf_names` | `Set[str]` | 本单元的语句函数名 |
| `struct_names` | `Set[str]` | 派生类型名 |
| `local_var_names` | `Set[str]` | 已知局部变量名 |
| `local_proc_names` | `Set[str]`（默认空） | **本文件定义的过程名**（`:56`） |
| `ctx` | `Optional[PassContext]`（默认 None） | 供 `_pick_definer` 读 per-file flags |
| `unit_name` | str（默认 ""） | 当前扫描单元，供 `lookup_in_unit` |
| `used_modules` | `Set[str]`（默认空） | 本单元（含宿主）USE 的模块（`:89`） |

`local_proc_names` 与 `ctx` 被显式 default，以便「早于该字段的裸构造」仍可用
（`:52-55`、`:57-63`）。

### 4.5 扫描（`:296-474`）

**`_scan_hir_unit`（`:296-313`）**：设 `sc.unit_param_names`（`:300`）、`sc.unit_name`
（`:301`）、`sc.used_modules`（从本单元 body 的 `HirUseStmt`，`:306-309`）；
`_scan_hir_body(hu.body)`；对 `hu.contains` **递归同一个 `sc`**（`:312-313`），
所以子程序继承宿主的 USE 集（`:302-305` 注释）。

**`_scan_hir_body`（`:315-347`）**：逐语句按类型分派：
`HirCall`→`_scan_call_stmt`；`HirFunctionCall`→`_scan_function_call_stmt`；
`HirIoStmt`→`_scan_io_stmt`；`HirAssignment`→`_scan_assign_stmt`；`HirIf`→`_scan_if_stmt`；
`HirArithmeticIf`→扫条件；`HirDoLoop`→`_scan_do_loop_stmt`；`HirSelectCase`→`_scan_select_stmt`；
`HirWhere`/`HirForall`→对 `hir_expr_positions(stmt)` 每个表达式撒 `_scan_expr_for_calls`
再 `_scan_construct_branches`（`:336-347`）。

**`_scan_construct_branches`（`:349-385`）**：遍历 `CONSTRUCT_BODY_ATTRS`；对每个 child：
- `HirCase` → 扫其 `selectors` 的 low/high，再 `_scan_hir_body(child.body)`；
- `HirElseIf` → 扫 `condition`，再 body；
- `HirElsewhere` → 扫 `mask`，再 body；
- 其它 `HirStmt` → `_scan_hir_body([child])`；
- 否则当表达式扫（`:364-385`）。

**`_scan_call_stmt`（`:388-403`）**：`_check_call_target(stmt.name)`；对每个 arg：
若 arg.expr 是 `HirVariable` 且符号 `is_external` → 也 `_check_call_target(其名)`
（外部过程作为实参传递）；再 `_scan_expr_for_calls`。

**`_scan_function_call_stmt`（`:405-413`）**：非 intrinsic 才 `_check_call_target`；
args 一律递归扫（intrinsic 的实参里可能含非 intrinsic 调用）。

**`_scan_expr_for_calls`（`:458-474`）**：若 expr 是非 intrinsic 的 `HirFunctionCall` →
`_check_call_target`；再对 `hir_expr_positions(expr)` 递归。

其余 `_scan_io_stmt` / `_scan_assign_stmt` / `_scan_if_stmt` / `_scan_do_loop_stmt` /
`_scan_select_stmt`（`:415-456`）分别覆盖各自表达式位置。

### 4.6 `_check_call_target`（`:476-581`）——include 决策点

逐步：

1. `cname_lower = cname.lower()`。
2. **dummy 参数判断**（`:484-506`）：若 `cname_lower in sc.unit_param_names`：
   - 取 `_own = self._gs.lookup_in_unit(sc.unit_name, cname_lower)`（`:501-503`）；
   - 若 `_own` 为 None 或它不是 `is_external` / `used_as_function` → **直接 return**
     （`:504-506`）。即：本单元自己作用域里这个 dummy 不是过程 → 不是跨文件调用。
   - 注释（`:485-500`）说明为何必须问 `lookup_in_unit` 而非全局表：全局表按名键，
     `stgsyl.f` 的 `INTEGER LDE` dummy 与 `dblat2.f` 的 `LOGICAL FUNCTION LDE` 冲突，
     会把调用方引到 `BLAS/TESTING/dblat2.h`（连带重复的 `xerbla_`）。
3. **已定义目标**（`:511-564`）：`def_sites = sc.func_def_file.get(cname_lower)`；若存在：
   - 若 `cname_lower in sc.local_proc_names` → **return**（本文件自己也定义了，不是跨文件，
     `:525-526`）；
   - 选 definer：先取「`module_child` 且 `owner_module in sc.used_modules`」的候选
     （`:546-550`）；否则取非 module_child 的（`:552`）；再否则取全部（`:553-554`）；
     `cands.discard(sc.current_fid)`（`:555`）；空则 return（`:556-557`）；
   - `def_fid = _pick_definer(cands, sc)`（`:560`）；`hdr = sc.file_id_to_header.get(def_fid)`；
     有 hdr 且未在 includes 里则 append `'"hdr"'`（`:561-563`）；return。
4. **其余跳过规则**（`:565-580`，依次）：`interface_map` 里有 → return；
   `sf_names` 里有 → return；`local_var_names` 里有 → return；
   `INTRINSIC_NAMES` 里 → return；`struct_names` 里有 → return。
5. 落空则不产生 include（本 pass 是「保守」的：只有确定目标才加）。

**`_pick_definer`（`:159-200`）**：当多个文件都定义同名过程时选一个：
- 优先「与调用文件 flags 相同（`flags_for_file(...).int_width` 相等）」的候选（`:189-194`）；
- 再优先「与调用文件同顶层目录」的（`:196-199`）；
- 否则按排序取第一个（`:200`）。

### 4.7 `_scan_derived_type_refs`（`:243-294`）

为「本文件声明了、但结构体定义在另一转换文件」的派生类型加 include：

- 若 `ctx.type_decls` 或 `ctx.struct_defs` 为空 → 直接 return（`:268-269`）。
- 由 `struct_defs` 建 `defining_file: {struct_name_lower: file_id}`（首次定义为准，
  `:271-276`）。
- `referenced`：对每个 unit，取 `type_decls.get((file_id, hu.name), {}).values()` 的
  每个 `cpp_type`，用 `collect_named_type_names` 收集其中的具名类型（`:279-282`）。
- 对每个 referenced 名：`def_fid = defining_file.get(name)`；若存在且 `!= file_id`，
  取 `hdr = file_id_to_header[def_fid]`，append `'"hdr"'`（去重）（`:286-294`）。

注释（`:260-264`）说明：未转换的 native 模块走 `external_struct_defs` 另一条路，
不会到这里。

### 4.8 消费方

`lower_to_cppir.py:1159-1160`：

```
cpp_includes = list(ctx.file_includes.get(file_id, {}).get('includes', []))
forward_decls = list(ctx.file_includes.get(file_id, {}).get('forward_decls', []))
```

`includes` 进生成 `.cpp` 的 `#include`；`forward_decls`（恒空）参与后续 forward decl 合并。

---

## 5. `ExprTypeResolutionPass`

文件：`src/passes/expr_type_resolution.py`（758 行）。**本阶段最核心的 pass**：它给每个
HIR 表达式填 `cpp_type`，也就是「这个表达式在 Fortran 里是什么类型」。

| 项 | 值 |
|---|---|
| `name` | `"expr-type-resolution"`（`:162`） |
| `requires` | `{"hir_units", "global_symbols", "callee_signatures", "struct_defs", "external_module_use", "external_struct_defs", "interface_map", "module_rename_map"}`（`:166-169`） |
| `produces` | `{"hir_units"}`（`:170`） |
| `optional` | `False` |

### 5.1 语义边界（代码约束）

`cpp_type` 只承载**Fortran 语义类型**（kind / 宽度 / 数组性），**不**编码「发射形态」
（COMMON 的 `common_ref` 包装、Cray pointee 解引用、隐藏长度参数、ABI 宽度等）
（`:20-23` 注释）。无法解析的表达式**保留 `None`，绝不猜**（`:25-26`）；由
`HIRPreLoweringValidationPass` 的 H008 兜底（§9）。

### 5.2 `run()`（`:172-183`）

```
flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                         compiler=ctx.fortran_compiler)    # :173-175
self._ctx = ctx
self._flags = flags
self._struct_member_types = _build_struct_member_types(ctx)  # :178
self._unit_params = collect_unit_param_decls(ctx.hir_units)  # :179
self._unresolved = 0                                          # :180
for hu in ctx.hir_units or []: self._resolve_unit(hu)        # :181-182
```

`_build_struct_member_types`（`:187-200`）：由 `ctx.struct_defs`（已转换模块）与
`ctx.external_struct_defs`（native 模块）合并出 `{struct_name_lower: {member_name_lower:
CppType}}`（`sd.name.lower()`、`m.name.lower()`，后写覆盖）。

`collect_unit_param_decls`（`src/hir/params.py:22-41`）：
`{unit_name_lower: {param_name_lower: HirDeclaration}}`，只收 `var_type == "PARAMETER"` 或
attributes 含 `PARAMETER` 的声明；递归 `contains`。

### 5.3 `_resolve_unit`（`:204-220`）

```
gs.set_current_unit(hu.name.lower(), host_key=host_key, file_id=hu.file_id or "")
try:
    for stmt in hu.body: self._walk(stmt)
finally:
    gs.set_current_unit(None)
for child in hu.contains:
    self._resolve_unit(child, host_key=unit_scope_key(hu))
```

`host_key` 是「本单元是某 CONTAINS 子程序时其直接宿主」的**作用域键**，与符号表的宿主链一致
（`:208-211` 注释；消费见 `_lookup_in_hosts`）。

### 5.4 `_walk`（`:222-237`）

```
if isinstance(node, HirExpr):
    if node.cpp_type is None:
        node.cpp_type = self._resolve_expr(node)
        if node.cpp_type is None: self._unresolved += 1
for fname in _cached_fields(type(node)):
    val = getattr(node, fname)
    if isinstance(val, list):
        for v in val:
            if _cached_fields(type(v)): self._walk(v)
    elif _cached_fields(type(val)): self._walk(val)
```

- **先解析自身（若为 HirExpr 且未定型），再下降所有 dataclass 字段。**
- `_cached_fields`（`:70-77`）缓存 `dataclasses.fields(t)` 的名字元组（`_FIELDS_BY_TYPE`，
  `:67`），非 dataclass 缓存 `()`。注释（`:60-66`）说这是为了修一个每访问对象调一次
  `dataclasses.fields` 的热点（LAPACK 上 ~2.8M 次）。
- 由于 `_walk` 遍历**所有** dataclass 字段（不只表达式字段），语句节点里的每个嵌套
  dataclass 都会被走到。

### 5.5 `_resolve_expr` 分派（`:241-266`）

| 节点类 | 处理函数 |
|---|---|
| `HirLiteral` | `_literal_type`（§5.7） |
| `HirVariable` | `_symbol_type(expr.name)`（§5.6） |
| `HirArrayRef` | `_array_element_type(expr.name)`（§5.8） |
| `HirSubstringRef` | `target is not None` → `_member_slice_type`；否则 `_symbol_type(expr.name)`（§5.9） |
| `HirBinaryOp` | `_binary_type`（§5.11） |
| `HirUnaryOp` | `_unary_type`（§5.12） |
| `HirFunctionCall` | `_call_type`（§5.13） |
| `HirMemberAccess` | `_member_type`（§5.10） |
| `HirImpliedDo` | `_first_element_type(expr.body)` |
| `HirArrayConstructor` | `_first_element_type(expr.elements)` |
| 其它 | `None`（`:266`） |

`_first_element_type`（`:739-745`）：取列表中**第一个非 None 的类型**。

### 5.6 变量名解析（`_symbol` / `_symbol_type`）

**`_symbol(name)`（`:268-294`）**——返回 `HirSymbol` 或 None：

1. `low = name.lower()`；处理 **USE-rename 别名**：`rkey = (当前 file_id, 当前 unit)`，
   `alias = module_rename_map[rkey].get(low)`；有则 `low = alias.lower()`（`:279-283`）。
2. `sym = gs.lookup_current(low)`（`:284`）。
3. 缺 → `sym = gs.lookup_global(low)`（COMMON 成员在全局作用域；`:285-289`）。
4. 缺 → `sym = _lookup_in_hosts(low)`（宿主链；`:290-293`）。

**`_lookup_in_hosts`**：遍历 `gs.host_chain(self._current_unit)`（**作用域键**链），
对每个宿主 `gs.lookup_in_key(host_key, low)`，首个命中返回。宿主链是符号表的权威
事实（由 SymbolCollector 记录），本 pass 读它而不重推。

按**键**而非名字：一个文件里两个宿主各有同名 CONTAINS 子程序时，宿主名会落到
「第一个注册的同名单元」（`gap_same_named_contains_host_member_type`）。

**`_symbol_type(name)`（`:296-395`）**——把名字解析成 `CppType`，**这是最长的一个**：

1. 处理 USE-rename 别名（同 `_symbol`，`:299-306`），再 `sym = self._symbol(low)`。
2. 若 `sym is None` → **probe `external_module_use`**（`:308-346`）：
   - 从 `[self._current_key]` 加「宿主链各 `(file_id, host)`」累积 `ext`（`:329-335`）；
   - `info = ext.get((name or "").lower())`——**用原拼写（未改名的）**，因为该 map 以
     使用单元源码里的**局部拼写**为键（注释 `:318-328`）；
   - `info["cpp_type"]` 非 None → 返回；否则返回 None（`:337-346`）。
3. 若仍 `sym is None` →（`:347-372`）：
   - 名字在本单元 PARAMETER 表里 → `_param_type(low)`（§5.7b）；
   - `intrinsic_module_constant_ref(name)` → `f2c_r{real_width}`（如 `IEEE_QUIET_NAN`）；
   - `intrinsic_module_kind(name)` 非 None → `f2c_i{int_width}`（kind 选择符如 `C_INT`）；
   - `_is_numeric_literal(low)` → `f2c_i{int_width}`（如 DATA 重复计数）；
   - 否则 None。
4. `t = sym.cpp_type`；非 None → 返回（`:373-375`）。
5. 若符号是过程（`is_procedure` / `is_external` / `is_stmt_func`，`:380-382`）：
   - 查 `callee_signatures[low]["return_type"]`，非 None 且非 void → 返回（`:383-387`）；
   - 否则 `default_implicit_cpp_type(low, int_width, real_width)`（`:388-390`）。
6. `_is_numeric_literal(low)` → `f2c_i{int_width}`（`:391-394`）。
7. 否则 None（`:395`）。

**`_param_type`（`:412-423`）**：从 `_unit_params[unit][low].variables` 找同名 symbol，
用 `_literal_kind(init_value)`；失败则兜底 `f2c_i{int_width}`。

**`_literal_kind`（`:425-448`）**：PARAMETER 初始化表达式的 kind：`HirLiteral` 的
`lit_type` 为 INTEGER → `f2c_i{iw}`；REAL/DOUBLE → `F2C_DOUBLE_CTOR`（DOUBLE）或
`default_real_type_name(rw)`（REAL）配 `rw` 宽度；`HirBinaryOp`/`HirUnaryOp` → 递归其
left/right/operand 取第一个非 None。

### 5.7 `_literal_type`（`:450-484`）

| `lit_type` | 结果 |
|---|---|
| `INTEGER` | `expr.kind` 非 0 → `CppFundamentalType(int_type_name(kind), kind)`；否则 `f2c_i{int_width}`（`:453-462`） |
| `REAL` | `CppFundamentalType(F2C_REAL_CTOR, rw)`（`:463-464`） |
| `DOUBLE` | `CppFundamentalType(F2C_DOUBLE_CTOR, double_precision_size(flags))`（`:465-467`） |
| `LOGICAL` | `CppFundamentalType(F2C_LOGICAL_CTOR, iw)`（`:468-469`） |
| `CHARACTER` | 去掉外层引号、把成对引号还原后 `CppStringType(length=len(s))`（`:470-474`） |
| `COMPLEX` | `CppFundamentalType(complex_ctor_name(False), rw*2)`（`:475-476`） |
| `DOUBLE_COMPLEX` | `CppFundamentalType(complex_ctor_name(True), 16)`（`:477-478`） |
| `HOLLERITH` | `f2c_i{int_width}`（Hollerith 是无类型整数常量）（`:479-483`） |
| 其它 | `None`（`:484`） |

类型名常量语义（`src/abi/names.py:18-24`）：`F2C_INTEGER_CTOR = "f2c_i{w}"`、
`F2C_REAL_CTOR = "f2c_r{w}"`、`F2C_LOGICAL_CTOR = "f2c_l{w}"` 都是**模板**，由
`CppFundamentalType` 用类型自身的 `size` 替换 `{w}`；`F2C_DOUBLE_CTOR = "f2c_r8"` 是定值。
所以 `CppFundamentalType(F2C_REAL_CTOR, rw)` 得到 `f2c_r{rw}`，与
`default_real_type_name(rw)`（`names.py:75-77`）一致。

`_is_numeric_literal`（`:52-57`）：正则 `^[+-]?(\d+(\.\d*)?|\.\d+)([eEdD][+-]?\d+)?$`。

### 5.8 数组元素（`_array_element_type`，`:489-494`）

`t = _symbol_type(name)`；若 `t` 是 `CppArrayType` → `t.element_type`；否则原样返回 `t`。
语义：`a(i)` 是标量。

### 5.9 子串与成员切片

- `HirSubstringRef` 且 `target is None` → `_symbol_type(expr.name)`（把子串当它所属变量的类型；
  对 CHARACTER 而言反正返回的是 `CppStringType`）（`:248-253`）。
- `HirSubstringRef` 且 `target is not None`（`o%items(1:3)`）→ `_member_slice_type`（`:692-698`）：
  `_resolve_struct_name(expr.target)` 得到结构名，再查 `_struct_member_types[struct][expr.name.lower()]`。

### 5.10 成员访问（`_member_type`，`:684-690`）

`sname = _resolve_struct_name(expr.target)`；None → None；否则
`_struct_member_types.get(sname, {}).get(expr.member.lower())`。

`_resolve_struct_name`（`:700-737`）——把 target 表达式解析成**小写的结构名**，分支：

| target 类型 | 取法 |
|---|---|
| `HirVariable` / `HirArrayRef` | `_symbol_type(name)`；`CppNamedType`→`.name`；`CppArrayType` 其 element 是 `CppNamedType`→该 name；否则 None（`:707-713`） |
| `HirMemberAccess` | `_member_type(target)`；同上取 name（`:714-719`） |
| `HirSubstringRef` | `_member_slice_type(target)`；同上（`:720-727`） |
| `HirFunctionCall` | `_symbol_type(name)`；若 `CppArrayType` 且 element 是 `CppNamedType`→element.name；若 `CppNamedType`→name（`:728-736`） |
| 其它 | None（`:737`） |

`_is_struct_name`（`:676-682`）：遍历 `struct_defs.values()`，若 `sd.name == name`（**精确
比较，调用处传的是 `.lower()`**，`:608`）→ True。

### 5.11 二元运算（`_binary_type`，`:496-535`）

| 情形 | 结果 |
|---|---|
| `op == "="` | `rt = _resolve(expr.right)`；`lt = _resolve(expr.left)`；若 `lt is None` 且 left 是 `HirVariable` → 把 left 的 `cpp_type` **就地设成 rt** 并 `lt = rt`（关键字实参/赋值目标名不算变量）；返回 `rt or lt`（`:497-507`） |
| `op == "//"` | `CppStringType(length=0)`（`:508-509`） |
| `op in {"+","-","*","/","**"}` | 若任一侧是 `CppArrayType` → 逐元素：元素类型 `_promote(elem_l, elem_r)`，形状沿用数组侧的 `extents/lower_bounds/is_c_array/is_assumed_size/is_assumed_shape/view_base`；`elem` 为 None 则 None（`:510-531`）。否则 `_promote(lt, rt)`（`:532`） |
| 其它（比较/逻辑/等价） | `CppFundamentalType(F2C_LOGICAL_CTOR, int_width)`（`:533-535`） |

`_resolve(expr)`（`:747-758`）：None 保护；`cpp_type` 为 None 时调 `_resolve_expr` 并写回。

### 5.12 一元运算（`_unary_type`，`:537-542`）

| op | 结果 |
|---|---|
| `-` / `+` | `_resolve(expr.operand)` |
| `.NOT.` | `f2c_l{int_width}` |
| 其它 | `None` |

### 5.13 调用（`_call_type`，`:544-639`）——顺序很关键

1. **intrinsic**（`:548-569`）：先试 `_reduction_intrinsic_type`（MAX/MIN 家族）；命中返回，
   否则返回 `None`（H008 对 intrinsic 豁免，见 §9.4）。
2. `sig = callee_signatures.get(expr.name.lower())`（`:570-574`）：有 `return_type` →
   非 void 则返回，void 则 `None`。
3. **interface_map** 里有该名（`:579-586`）：返回 `f2c_i{int_width}`（抽象 INTERFACE
   函数的默认返回）。
4. `t = _symbol_type(expr.name)`：
   - `CppNamedType` → 返回 `t`（派生类型构造调用 `point(1,2)`）（`:589-591`）；
   - `CppArrayType`（`:592-607`）：若符号 `is_array and not is_procedure` → `t.element_type`；
     否则 `t`。（解释：USE 导入的模块数组 `names(i)` 被建模成 call。）
5. `_is_struct_name(name.lower())` → `CppNamedType(name=name.lower())`（`:608-609`）。
6. `t is not None` → 返回 `t`（标量类型；`:610-629`）。
7. 兜底 → `default_implicit_cpp_type(name, int_width, real_width)`（`:637-639`）。

**`_reduction_intrinsic_type`（`:641-674`）**：若 `expr.name.upper()` 不在
`REDUCTION_TYPE_INTRINSICS`（`src/intrinsics.py`）→ None。否则对每个 arg 取 `.expr` 的类型
（已定时读 `cpp_type`，否则 `_resolve_expr`），任一 None → 整体 None；用 `_promote`
折叠所有实参类型（`:661-674`）。注释（`:549-565`）解释：MAX/MIN 的结果类型是实参类型的
函数（F2018 16.9.116），不在此处定型会让 `MAX(a, N + MAX(...))` 落到扁平表的 r8 helper。

### 5.14 `_promote`（`:80-135`）——Fortran 算术结果类型

先 `lt == rt → lt`（`:100-101`）；任一 None → None（`:98-99`）。
`_kind_of`：integer=1、real=2、complex=3、其它=0（`:103-111`）；任一为 0 → None（`:113-114`）。

| 情形 | 结果 |
|---|---|
| complex(3) + real(2) | `_complex_of_width(max(_component_width(lt), rt.size))`（`:123-125`） |
| real(2) + complex(3) | `_complex_of_width(max(lt.size, _component_width(rt)))`（`:126-128`） |
| integer(1) + real(2) | `rt`（real 侧）（`:130-131`） |
| real(2) + integer(1) | `lt`（`:132-133`） |
| complex+complex / real+real / int+int | 取 `.size` 较大者（`:135`） |

`_component_width`（`:138-149`）：先查 `src.intrinsics._COMPLEX_COMPONENT_WIDTH[type.name]`；
否则 `size // 2`（下限 1）。`_complex_of_width`（`:152-156`）：
`CppFundamentalType(complex_type_name(w), w*2)`。

注释（`:117-122`）记录：若 complex+real 直接返回 real 类型，`(X/S)` 会被定型为实数，
外层泛型 `SQRT` 走 `std::sqrt`，clahqr 里产生 NaN、复数 QR 不收敛——所以此处必须返回复数。

### 5.15 写出字段与消费方

`produces = {"hir_units"}`：给每个 `HirExpr.cpp_type` 赋值（`:226`、`:504-505`、`:757`）。
消费方：
- `CallABIClassifierPass._get_char_len` 读它取隐藏长度（`call_abi_classifier.py:459-467`）；
- H008 检查（§9.4）；
- Phase 4 lowering 的表达式类型推导。

---

## 6. `CallABIClassifierPass`

文件：`src/passes/call_abi_classifier.py`（468 行）。

| 项 | 值 |
|---|---|
| `name` | `"call-abi-classifier"`（`:40`） |
| `requires` | `{"hir_units", "global_symbols", "callee_signatures"}`（`:44`） |
| `produces` | `{"hir_units"}`（`:45`） |
| `optional` | `False` |

### 6.1 职责

遍历所有 HIR 单元，给每个**调用实参**（`HirCallArg`）标注它如何通过 void* ABI 边界：
写入 `HirCallArg.arg_abi`，并在 CHARACTER 情形写 `HirCallArg.char_len`（`:1-9`）。
lowering 之后可直接读 `arg_abi`，不必再从符号表/`assumed_char_params` 重推。

### 6.2 预备索引（`run()`，`:47-99`）

1. `h_units`、`gs`（`:48-49`）；`callee_signatures = ctx.callee_signatures or {}`（`:60`）。
2. `unit_names = {name for name, sig in callee_signatures.items() if not sig.get("is_contained")}`
   （`:61-62`）——**顶层单元 + ENTRY**，排除 CONTAINS 子程序（它们不参与 ABI 分类）。
3. 遍历 `callee_signatures.items()`（跳过 `is_contained`，`:70-72`），对每个 `sig`：
   - `params = sig.get("params", [])`（`:73`）；
   - **`ac_index[name]`** = `{i : hp.is_assumed_char}` 的索引集（仅非空时登记）（`:74-76`）
     ——「该形参是 CHARACTER*(*)」；
   - **`char_index[name]`** = `{i : declared_char_len}`（`:77-90`）：形参 `cpp_type` 是
     `CppStringType` → 用其 `.length`；是 `CppArrayType` 且 element 是 `CppStringType`
     → 用 element 的 `.length`（CHARACTER 数组 dummy 的隐藏长度是**元素长度**）；
   - **`all_params[name]`** = 该单元 `params` 名字小写集（`:93-94`），**仅当 `not sig.get("is_entry")`**
     ——dummy 检测只看单元自身形参，不含 ENTRY 形参。
   - `is_entry` / `is_contained` 字段来自 `CalleeSignaturePass`（`callee_signature_pass.py:66-100`）。

### 6.3 `_classify_unit`（`:101-125`）

```
gs.set_current_unit(hu.name.lower(), file_id=hu.file_id or "")     # :107-108
current_params = {hp.name.lower() for hp in hu.params}             # :109
current_name = hu.name.lower()                                     # :110
current_entry_names = entry_names_of(hu)                           # :111
local_var_refs = collect_hir_var_names(hu.body, include_call_args=False)  # :116
for stmt in hu.body: _classify_stmt(...)                           # :117-120
for contained in hu.contains: self._classify_unit(contained, ...)  # :123-125
```

要点：
- `local_var_refs` 用 `collect_hir_var_names(..., include_call_args=False)`
  （`hir_utils.py:210-224`）——**排除只出现在调用实参位置的名字**（那些可能是作为
  dummy 传递的过程名，不是局部变量）（`:112-115`）。
- `entry_names_of`（`src/hir/entries.py:17-20`）：`{e.name.lower() for e in hu.entries}`。

### 6.4 `_classify_stmt`（`:127-200`）——递归

1. 若 `node` 是 `HirCall` 或 `HirFunctionCall`（`:133-146`）：
   - 对 `HirFunctionCall` 先判**数组伪装成调用**：`_asym = gs.get(node.name.lower())`；
     若 `_asym is not None and _asym.is_array` → `_is_array_ref = True`（`:139-142`）；
   - 非数组引用 → `_classify_call_args(...)`（`:143-146`）。
2. 若 `node` 是 `HirStmt`：对每个 `CONSTRUCT_BODY_ATTRS` 里的 list 递归（`:166-172`）。
3. 对 `hir_expr_positions(node)` 的每个 child：若 child 是 `HirCallArg` 取 `.expr`；
   是 `HirExpr` → 递归（`:190-196`）。

> 注意 `HirImpliedDo.body` 只经第 3 步（表达式权威）到达，不经第 2 步（语句体权威），
> 因为 `HirImpliedDo` 不是 `HirStmt`；注释（`:159-165`）说早先两者都走会 2^depth 重复。
> `HirCallArg` 不是 `HirExpr` 子类，所以第 3 步显式解包 `.expr`（`:191`）。

### 6.5 `_classify_call_args`（`:202-249`）

```
callee_name = node.name.lower()
callee_char_dict = char_index.get(callee_name, {})
ac_set = ac_index.get(callee_name, set())
for i, a in enumerate(node.args):
    if not isinstance(a, HirCallArg): continue
    declared_char_len = callee_char_dict.get(i, 0)          # :216
    a.arg_abi = self._classify_arg(a.expr, i, ac_set, gs, unit_names,
                   current_params, all_params,
                   declared_char_len=declared_char_len,
                   current_name=current_name, entry_names=entry_names,
                   local_var_refs=local_var_refs)            # :217-222
    if a.arg_abi == "char_star" \
            or (a.arg_abi == "array" and self._is_char_array_arg(a.expr, gs)):
        a.char_len = self._get_char_len(a.expr, declared_char_len)   # :223-249
```

要点：
- 隐藏长度只在此两情形写：`char_star`，或 `array` 且实参是**CHARACTER 数组**
  （`:223-224`）。整 CHARACTER 数组保留形态学 `array` ABI（数据指针），元素长度走 `char_len`。
- `char_len` 的**值**：优先 callee 声明的长度（`declared_char_len > 0`），否则取实参
  自身的语义长度（§6.9）。

### 6.6 `_classify_arg`（`:251-298`）——决策顺序

1. `expr is None` → `"scalar"`（`:259-260`）。
2. `char_abi = _classify_char_arg(...)`；非 None → 返回（`:262-265`）。
3. `isinstance(expr, HirLiteral) or not isinstance(expr, HirVariable)` → `"literal"`
   （`:267-269`）——**不是变量引用的任何表达式都归 literal**。
4. `name = expr.name.lower()`；`sym = gs.get(name)`；`cur_sym = gs.lookup_current(name)`（`:271-273`）。
5. **external**（`:275-280`）：`sym and sym.is_external`：若 `name in current_params` →
   `"external_dummy"`（dummy 函数指针，直接传 void*）；否则 `"external_func"`。
6. **unit 名**（`:281-289`）：`name in unit_names`：若 `name == current_name` 或在
   `entry_names` → `"scalar"`（自身函数名 = 返回变量）；若 `name in current_params` 或
   `cur_sym is not None` 或 `name in local_var_refs` → `"scalar"`（变量遮蔽）；
   否则 → `"external_func"`（作为实参传递的函数）。
7. **数组**（`:291-295`）：`sym and sym.is_array` → `"array"`。
8. 默认 → `"scalar"`（`:297-298`）。

### 6.7 `_classify_char_arg`（`:300-351`）——CHARACTER 专项

| 条件 | 返回 |
|---|---|
| `idx in ac_set`（形参是 CHARACTER*(*)）且 `_is_non_character_arg(expr)` | `"char_star_null"`（`:305-311`） |
| `idx in ac_set`（其余） | `"char_star"`（`:312`） |
| `declared_char_len > 0` 且 `expr` **不是** `HirVariable`（如子串，非平凡表达式） | `"char_star"`（`:313-316`） |
| `declared_char_len > 0` 且 `_is_character_expr(expr)` | `"char_star"`（固定长度 dummy + CHARACTER 变量实参；`:328-330`） |
| `declared_char_len <= 0` 且 **非** `_is_char_array_arg` 且 `_is_character_expr(expr)` | `"char_star"`（`:347-350`） |
| 其它 | `None`（`:351`） |

关键语义（`:317-346` 注释）：**Fortran ABI 在每个 CHARACTER 实参后都传一个字符串长度**，
固定长度与假定长度、数组实参（传元素长度）都一样。所以一个「错位」的 CHARACTER 实参
（越过 INTEGER dummy，或超出最后形参）**仍保留它的槽**；callee 只在自己声明了 CHARACTER
dummy 的位置读该槽，否则无害忽略。

### 6.8 四个判定谓词

**`_is_char_array_arg`（`:353-375`）**：实参必须是 `HirVariable`；`gs.lookup(name)` 存在且
`is_array`；其 `cpp_type` 是 `CppArrayType`；且 element 是 `CppStringType`。

**`_is_character_expr`（`:377-398`）**：
- `HirLiteral`：`(lit_type or "").upper() == "CHARACTER"`；
- `HirVariable`/`HirArrayRef`：查符号 `cpp_type`；若是 `CppArrayType` 取其 element；
  `isinstance(_ct, CppStringType)`；
- 其它：`expr.cpp_type` 是 `CppStringType`。

**`_is_non_character_arg`（`:400-427`）**（判定「确定不是 CHARACTER」）：
- `HirLiteral`：`lit_type.upper() not in ("CHARACTER","HOLLERITH")`（`:411-412`）；
- `HirVariable`：符号缺失或是数组 → False（保守，保持 char_star 路径）；`cpp_type is None`
  → False；`cpp_type` 是 `CppStringType` → False；`fortran_type` 以 `CHARACTER` 开头 → False；
  否则 True（`:413-426`）；
- 其它 → False（`:427`）。

**`_get_char_len`（`:429-468`）**：
- `declared_char_len > 0` → 用它（`:441-442`）；
- `HirLiteral` 且 `lit_type == "CHARACTER"` → 去引号（含成对引号还原）后 `len`（`:443-450`）；
- `HirLiteral` 且 `lit_type.upper() == "HOLLERITH"` → 正则 `(\d+)[Hh](.*)` 取数字；
  取不到 → `len(s)`（`:451-458`）；
- `expr.cpp_type` 是 `CppStringType` 且 `length > 0` → `length`（`:459-463`）；
- `expr.cpp_type` 是 `CppArrayType` 且 element 是 `CppStringType` 且 `element.length > 0`
  → 该 length（`:464-467`）；
- 否则 `0`（`:468`）。

注意 `char_len == 0` 是一个**合法值**：它表示「这是 CHARACTER 实参但长度未知/为 0」，
下游 `wrap_call_arg` 会据 `callee_is_assumed_char` 决定是否传运行时 `.size()`
（`call_lowering.py:361-382`）。

### 6.9 写出字段与消费方

`produces = {"hir_units"}`：写 `HirCallArg.arg_abi`（`:217`）与 `HirCallArg.char_len`（`:249`）。
消费方：
- `CallArgCountPass`（经 `collect_call_arg_counts`，`call_counts.py:45-49`）；
- `ForwardDeclPass`（经 `max_call_arg_counts`，同）；
- `hollerith_resolve_pass.py:144-148`（读 `arg_abi == "char_star"`）；
- Phase 4 lowering（`stmt_hir.py:1555-1556`、`stmt_hir.py:4024`、`call_hir.py`）。

---

## 7. `CallArgCountPass`

文件：`src/passes/call_arg_count.py`（50 行，最薄的一个）。

| 项 | 值 |
|---|---|
| `name` | `"call-arg-count"`（`:37`） |
| `requires` | `{"hir_units"}`（`:41`） |
| `produces` | `{"call_arg_counts", "call_arg_visible_counts", "call_arg_hidden_counts"}`（`:42-43`） |
| `optional` | `False` |

### 7.1 算法（`:45-50`）

```
totals, visibles, hiddens = collect_call_arg_counts(ctx.hir_units)   # :46
ctx.call_arg_counts = totals
ctx.call_arg_visible_counts = visibles
ctx.call_arg_hidden_counts = hiddens
return PassResult.success(input_data)
```

**本 pass 不含任何自身遍历**：计数完全委托给 `src/hir/call_counts.collect_call_arg_counts`
（`:46`，import 见 `:31`），以便与 `ForwardDeclPass` 共用同一次遍历（AGENTS.md 规则 #8；
注释 `:20-24`）。注意 `collect_call_arg_counts` 这里**没有传 `gs`**（`:46`），所以它不会
过滤「数组伪装成调用」的节点——该过滤只在传了 `gs` 时生效（`call_counts.py:40-43`）。
（`ForwardDeclPass` 传了 `gs`，见 §8.2；因此两份表在这一点上口径不同——`待确认` 是否有实际影响。）

### 7.2 `collect_call_arg_counts`（`src/hir/call_counts.py:97-117`）

```
totals, visibles, hiddens = {}, {}, {}
for hu in h_units:
    for body in _unit_bodies(hu):          # 含 CONTAINS，递归
        for s in body: _scan(s, totals, visibles, hiddens, gs)
```

`_unit_bodies`（`:89-94`）：`[hu.body] + 递归各 contains 的 body`。

### 7.3 `_scan`（`:35-86`）——单次遍历同时算三张表

对每个 `HirCall`/`HirFunctionCall` 节点 `n`：

1. `nm = n.name.lower()`（`:39`）。
2. 若 `HirFunctionCall` 且 `gs` 非 None 且 `gs.get(nm).is_array` → **return**（不计数）
   （`:40-43`）。
3. `v = len(n.args)`（可见实参数）（`:44`）。
4. `h =` 满足下列之一的实参数（`:45-49`）：
   - `getattr(a,'arg_abi','') in ("char_star","char_star_null")`，或
   - `getattr(a,'arg_abi','') == "array" and getattr(a,'char_len',0) > 0`。
5. `t = v + h`（`:50`）。
6. 对三张表分别取**最大值**（互不耦合）：
   - `totals[nm] = max(旧, t)`（`:51-52`）；
   - `visibles[nm] = max(旧, v)`（`:53-54`）；
   - `hiddens[nm] = max(旧, h)`（`:55-56`）。

递归：`n.args`（`:57-60`）；`CONSTRUCT_BODY_ATTRS` 各 list（`:67-71`）；
`hir_expr_positions(n)`（`:85-86`）。

### 7.4 三张表的语义（关键）

| 表 | 值 | 含义 |
|---|---|---|
| `call_arg_counts` | `max(t)` | 任一调用点发出的**最大总 ABI 槽数** = 可见 + 隐藏 |
| `call_arg_visible_counts` | `max(v)` | 最大**可见实参数** |
| `call_arg_hidden_counts` | `max(h)` | 最大**隐藏 CHARACTER 长度槽数** |

**三张表各自独立取最大值**，因此
`call_arg_counts[name]` **不等于** `call_arg_visible_counts[name] + call_arg_hidden_counts[name]`
——两个最大值可能来自不同的调用点（`call_counts.py:106-108` 明确断言这一点）。

### 7.5 消费方与用途

`finalize_params`（`src/lowering/unit_hir.py:131-203`）用这三张表给**被调用者签名补位**：

- `max_total = call_counts.get(name, -1)`；`max_visible`；`max_hidden`（`:145-147`）；
- 仅当 `max_total > len(params)` 才补（`:148`）：
  - 数出尾部连续的 `is_hidden_len_param`（`abi/calling.py:45-53`），
    `insert_at = len(params) - n_hidden_trailing`（`:170-176`）；
  - `pad_visible = max(0, max_visible - n_visible_decl)` → 插在 `insert_at` 前的
    `_extra_<i>` **void\*** 形参（`:179-186`）；
  - `pad_hidden = max(0, max_hidden - n_hidden_decl)` → 追加 `_f2c_len__extra_<i>` 形参
    （类型 `f2c_len`）（`:187-193`）；
- 尾部所有 hidden len 形参设 `default_value = "-1"`（`:198-202`），使传更少隐藏长度的
  调用点也能编译。

调用点侧对称补齐：`src/lowering/call_hir.py:415-438`（有定义时按 visible/hidden 分别补
`nullptr` / `0`；无定义时按 `call_counts` 补 `nullptr`）。

**为何必须分两张表**：注释（`call_arg_count.py:12-18`、`unit_hir.py:149-169`）说明——
多出的**可见**实参补成 `void*`，多出的**隐藏长度**必须补成 `f2c_len`；两者混用会让
长度槽被当成 `void*` 而编译失败。

---

## 8. `ForwardDeclPass`

文件：`src/passes/forward_decls.py`（727 行）。

| 项 | 值 |
|---|---|
| `name` | `"forward-decls"`（`:68`） |
| `requires` | `{"global_symbols", "hir_units", "implicit_types", "interface_map", "struct_defs", "module_rename_map", "func_def_file", "array_result_functions", "bind_c_interface_names", "bind_c_interface_params", "callee_signatures", "entry_names", "module_proc_map", "module_rename_owner"}`（`:72-78`） |
| `produces` | `{"_external_fwd_decls"}`（`:79`） |
| `optional` | `False` |

### 8.1 输出形态（关键）

```
ctx._external_fwd_decls: Dict[str, List[Tuple[str, str]]]
```

- 键 `str` = `os.path.normpath(source_path)`（`:8, :98, :118`）。
- 值 `List[Tuple[str, str]]`：每项 `(rendered_decl, declared_name)`（`:11-12`）：
  - `rendered_decl` = 完整声明字符串，如
    `"f2c_r8 F2C_ABI_PROC(name)(void*, void*);"`；
  - `declared_name` = 该声明对应的**裸 Fortran 名**——消费方据此按名去重，无需正则解析文本
    （`:12-13`）。别名场景下它是复合键 `f"{orig}\0{owner}"`（`:146`）。

### 8.2 `run()` 逐步（`:556-609`）

1. `gs`、`h_units`、`impl_types = ctx.implicit_types or {}`、
   `array_result_funcs = ctx.array_result_functions or set()`（`:557-560`）。
2. `struct_names` = 所有 `ctx.struct_defs` 的 `sd.name.lower()`（`:561-564`）。
3. `call_arg_counts = max_call_arg_counts(h_units, gs=gs)`（`:569`）——**单值 total 视图**
   （`call_counts.py:120-131`，内部调 `collect_call_arg_counts` 并只取 totals）。
   注释（`:153-158`）说明：它读 classifier 写的 `arg_abi`/`char_len`，因此必须在其后运行。
4. `alt_return_targets`：对每个 hu 递归扫带 `alt_return_labels` 的 `HirCall` 名
   （`:570-571` → `_collect_alt_return_targets` `:676-727`）。
5. `all_param_names`：从 `callee_signatures` 收集所有形参名小写（`:577-580`）。
6. `all_units_lower, h_unit_names, external_lower = _collect_unit_and_external_names(
   callee_signatures, gs, all_param_names)`（`:581-583` → `:273-294`）：
   - `h_unit_names = set(callee_signatures.keys())`；
   - `all_units_lower = 同 h_unit_names`，再加所有 `is_external`（且不在 all_param_names）的名字；
   - `external_lower` = 后加的那些 external 名。
7. `file_call_targets, call_stmt_targets, file_alias_owners = _collect_file_call_targets(...)`
   （`:585-587` → `:311-402`）。
8. `file_id_map, unit_by_name, entry_by_name, impl_type_by_name, param_count_by_name =
   _build_indexed_lookups(...)`（`:588-590` → `:404-457`）。
9. `sf_names_by_source, file_callee_types = _collect_stmt_func_callee_types(h_units, gs)`
   （`:591-592` → `:459-507`）。
10. `result = _emit_all_file_fwd_decls(...)`（`:596-606`）。
11. `ctx._external_fwd_decls = result`（`:608`）。

### 8.3 `_collect_file_call_targets`（`:311-402`）

对每个 hu、每个 body（`_unit_bodies` 含 CONTAINS）：
- `HirCall`（有 `name`）→ 加入 `file_call_targets[sf]` 与 `call_stmt_targets[sf]`（`:329-331`）；
- `collect_func_calls(s, tset, include_names=external_lower, call_stmt_result=cst, gs=gs)`
  （`:332-333`）——`external_lower` 里的名字即使与 intrinsic 同名也保留；
- `_collect_external_arg_targets(s, tset, cst, gs)`（`:334`）——EXTERNAL 过程作为实参传递的
  也算目标（`:252-271`）。

然后对每个 `sf` 做剔除（`:393-401`）：
- 减去「非 BIND(C) 的 interface_map 名字」：`set(interface_map.keys()) - bind_c_iface`（`:395-396`）；
- 减去「intrinsic 名但不是 external 遮蔽的」：`intrin_lower - external_lower`（`:400`）；
- 减去所有别名局部名 `all_alias_names`（`:401`）。

`file_alias_owners`（`:361-392`）：`sf → {orig_name: {owner_module}}`。仅当
「本文件确实调用了该别名」（`local not in called_here` → skip，`:382-383`）且
「`_alias_targets_array` 为 False」（别名指向的是过程不是数组，`:387-388`）时登记，
owner 取自 `ctx.module_rename_owner.get((local, orig))`（`:389-392`）。

`_alias_targets_array`（`:37-58`）：对 `(local, orig)` 两个拼写查符号表，若某个
`is_array and not is_procedure` → True（是数组变量，不能声明成函数）。

### 8.4 `_build_indexed_lookups`（`:404-457`）

预建 O(1) 查表：

| 表 | 内容 |
|---|---|
| `file_id_map` | `{hu.source_file: hu.file_id}`（`:409`） |
| `unit_by_name` | `{hu.name.lower(): HuUnit}`（首次为准）（`:413-416`） |
| `entry_by_name` | `set(ctx.entry_names or ())`（`:419`） |
| `impl_type_by_name` | `ctx.implicit_types` 展平成 `{name: CppType}`（首次为准）（`:420-424`） |
| `param_count_by_name` | 见下 |

`param_count_by_name`（`:425-455`）——每个单元/ENTRY 的 **ABI 形参数**：

```
real_params = [hp for hp in hu.params if hp.name and not hp.is_alternate_return]
hidden = sum(1 for hp in hu.params if hp.name and
             needs_hidden_char_len(hp.is_assumed_char, hp.cpp_type))
extra = 0
if hu.kind == FUNCTION and isinstance(hu.return_type, CppStringType) \
        and hu.return_type.length == -1: extra = 2      # CHARACTER*(*) 返回：结果缓冲 + 长度
if n in array_result_funcs: extra += 1                  # 数组返回：隐藏结果槽
param_count_by_name[n] = len(real_params) + hidden + extra
```

（`:430-443`；ENTRY 版本 `:444-455` 只加 `len(real_params) + hidden`。）
`needs_hidden_char_len`（`src/abi/calling.py:15-42`）是「某 dummy 是否预留隐藏长度槽」的
**唯一权威**：`is_assumed_char` → True；数组 dummy 的 element 是 `CppStringType` 且
`length > 0` → True；否则 `CppStringType` 且 `length > 0` → True。

### 8.5 `_collect_stmt_func_callee_types`（`:459-507`）

按**源文件**聚合：
- `sf_names_by_source[sf]`：该文件各单元作用域里 `is_stmt_func` 的符号名（`:491-492`）；
- `file_callee_types[sf][name]`：该文件里「过程样」符号（`is_external` / `is_stmt_func` /
  `used_as_function`）的 `cpp_type`（`:498-505`）。

注释（`:469-480`）说明：一个语句函数**只在其定义单元可见**，同名的跨文件调用仍是外部过程，
所以按文件聚合比全局聚合更贴近语义。

### 8.6 `_emit_all_file_fwd_decls`（`:509-554`）

- `external_names`：所有 `gs.items()` 里 `is_external` 的名字（`:522-523`）。
- `ret_memo`：`(source_path, name) → 返回类型名`，按文件记忆化（`:525-539`）。
- 对每个 source_path（排序）调 `_emit_file_fwd_decls`（`:543-553`）。

**`_emit_file_fwd_decls`（`:81-118`）**：对每个文件依次 append 三类声明，全部经 `seen` 去重：

1. `_extern_fwd_decls`（`decls.extend(...)`，`:103-107`）；
2. `_call_target_fwd_decls`（`:108-113`）；
3. `_alias_target_fwd_decls`（`:114-116`）；
最后 `result[curr_norm] = decls`（`:118`）。

### 8.7 三类声明的生成规则

**`_extern_fwd_decls`（`:150-198`）**——只对**EXTERNAL 且本文件调用**的函数：

对每个 `name in external_names`：
- 若 `name not in local_targets` → skip（本文件没调）（`:163-164`）；
- 若在 `func_def_file` → skip（别处有定义，走 cross-file include）（`:165-166`）；
- 若在 `all_param_names` / `h_unit_names` → skip（`:167-170`）；
- 返回类型：`name in sf_call_stmts` → `"void"`（CALL 目标 = 子程序）；否则
  `_resolve_ret(name, gs.get(name.lower()))`（`:171-182`）；
- `n_args = call_arg_counts.get(name, 1)`（`:183`）——**默认 1**；
- 若在 `bind_c_interface_names` → 裸 C 名 + 全 void*：
  `f"{ret} {_bind_c_name}({', '.join(['void*']*n_args)});"`（`:188-190`）；
- 否则 `emit_abi_fwd_decl(ret, name, n_args, mod_name=module_proc_map.get(name,""))`（`:192-194`）；
- 新则 `decls.append((sig, name))` 并加入 `seen`（`:195-197`）。

**`_call_target_fwd_decls`（`:200-250`）**——对**转换里根本没定义**的调用目标：

对每个 `cname in sorted(local_targets)`，依次跳过：在 `func_def_file`、在 `all_units_lower`、
在 `all_param_names`、在本文件语句函数名、在 `struct_names`、`any(cname in s for s in seen)`
（`:211-222`）；
- 若在 `bind_c_interface_names`（`:225-240`）：取 `bind_c_interface_params[cname]`；**空则
  skip**（不猜签名，让调用走系统声明，如 `time(3)`）；否则 `void C名(param_types...);`；
- 否则 `_resolve_ret` + `n_args = param_count_by_name.get(cname, call_arg_counts.get(cname,1))`
  + `emit_abi_fwd_decl(..., mod_name=module_proc_map.get(cname,""))`（`:242-247`）；
- append 并加入 `seen`。

**`_alias_target_fwd_decls`（`:120-148`）**——USE-rename 别名目标（`:121-148`）：

对每个 `orig in sorted(alias_owners)`：`ret = _resolve_ret(orig, gs.get(orig))`；
`n_args = param_count_by_name.get(orig, call_arg_counts.get(orig, 1))`；对每个 owner：
`sig = emit_abi_fwd_decl(ret, orig, n_args, mod_name=owner)`；新则 append
`(sig, f"{orig}\0{owner}")`——**复合键**，因为同一原名可能来自两个模块、需要两条不同声明
（`:140-146`）。

### 8.8 返回类型解析（`_resolve_ret_type`，`:611-661`）——优先级

| 序 | 条件 | 返回 |
|---|---|---|
| 0 | `name in array_result_funcs` | `"void"`（数组值函数走隐藏参数 ABI）（`:624-626`） |
| 0b | `caller_cpp_type`（调用单元自身声明）非 None 且非 void | `_cpp_type_ret_name(caller_cpp_type)`（`:628-632`） |
| 1 | `sym.cpp_type` 非 void | `_cpp_type_ret_name(sym.cpp_type)`（`:634-638`） |
| 2 | `unit_by_name[name].kind == SUBROUTINE` | 有形参 `is_alternate_return` → `F2C_INTEGER_NAME`；否则 `"void"`（`:640-645`） |
| 3 | `name in entry_by_name` | `"void"`（`:647-649`） |
| 3b | `name in alt_return_targets` | `F2C_INTEGER_NAME`（跨文件 alt-return）（`:651-653`） |
| 4 | `impl_type_by_name[name]` 有 `name` | 该 name（`:655-658`） |
| 5 | 兜底 | `default_implicit_type_name(name)` 或 `F2C_REAL_NAME`（`:660-661`） |

`_cpp_type_ret_name`（`:663-674`）：None/void → None；`CppStringType` → `"void"`
（CHARACTER 函数走隐藏参数 ABI）；有 `.name` → 该 name。

### 8.9 声明渲染（`emit_abi_fwd_decl`，`src/cpp_ir/emitter.py:1943-1961`）

```
args = ", ".join(["void*"] * n_args)                    # :1959
sym  = DEFAULT_TARGET.declared_symbol(name, mod_name, is_bind_c)   # :1960
return f"{ret} {sym}({args});"                          # :1961
```

即普通过程渲染成 `ret F2C_ABI_PROC(name)(void*, ...);`，模块过程渲染成
`ret F2C_ABI_MODULE(mod, name)(void*, ...);`（`:1947-1952`）。**`_extern` 与
`_call_target` 路径里的 fallback 声明一律把所有槽写成 `void*`**——这正是「必须在其后运行、
且要读 `arg_abi` 算对 `n_args`」的原因（`pipeline_def.py:152-158`）。

### 8.10 消费方

`lower_to_cppir.py:1313-1320`：`ext_decls = ctx._external_fwd_decls.get(normpath(source_path), [])`；
随后按 `seen_fwd`（渲染文本）与 `seen_fwd_names`（普通过程名）去重合并
（`:1327-1311`）。复合键 `"\0"` 的处理在 `:1329-1349`：从声明里截取
`F2C_ABI_...(...)` 宏调用（**含空格**，不能用空白分词）作为符号去重键。

---

## 9. `HIRPreLoweringValidationPass`

文件：`src/passes/hir_validation.py`（67 行）。它与 Phase 1 的 `HIRValidationPass`
**同文件**，是后者的子类（`:37`）。

| 项 | 值 |
|---|---|
| `name` | `"hir-pre-lowering-gate"`（`:49`） |
| `requires` | `{"hir_units", "global_symbols", "external_module_use", "module_rename_map"}`（`:51-52`） |
| `produces` | **继承父类的 `set()`**（父类 `:26` 定义 `produces: Set[str] = set()`；子类未覆盖） |
| `optional` | `False` |

> 注意 `requires` 里**没有** `check_expr_types`——那是 `run()` 传给
> `validate_hir_units` 的参数（`check_expr_types=True`，`:61`），不是 ctx 字段。
> 也**不读** `interface_map`。

### 9.1 `run()`（`:54-67`）

```
dc = DiagnosticCollector()                                  # :55
unit_params = collect_unit_param_decls(ctx.hir_units)       # :56
for d in validate_hir_units(
        ctx.hir_units or [],
        symbols=ctx.global_symbols,
        external_module_use=ctx.external_module_use,
        check_expr_types=True,
        unit_params=unit_params,
        module_rename_map=ctx.module_rename_map):
    dc.emit(d)                                              # :57-64
if dc.has_errors:
    return PassResult.failure(dc, partial_output=input_data)  # :65-66
return PassResult.success(input_data, diagnostics=dc)       # :67
```

即：收集所有诊断；**只要有 error 就失败**（`PassResult.failure`），否则成功但仍带诊断。
与父类 `HIRValidationPass.run`（`:28-34`）的区别是父类**不传** symbols/check_expr_types，
只做结构检查。

### 9.2 `validate_hir_units`（`src/hir/validation.py:27-81`）

对每个 hu：`_validate_unit(hu)`（结构 H001-H006）；`symbols is not None` 时
`_validate_names`（H007）；`check_expr_types` 时 `_validate_expr_types`（H008）；
再对 `hu.contains` 递归（带上 `hosts + [hu.name.lower()]`，`:73-80`）。
返回 `List[Diagnostic]`；空表示全部通过（`:41-42`）。

### 9.3 结构检查 H001-H006（`_validate_unit`，`:268-312`）

| 码 | 检查 | 报错条件 |
|---|---|---|
| H001 | FUNCTION 有名字 | `hu.kind == FUNCTION and not hu.name`（`:276-277`） |
| H002 | 语句函数赋值目标是 `HirArrayRef` | `stmt.is_stmt_func` 且 target 不是 ArrayRef（`:282-287`） |
| H003 | 语句函数至少一个哑元下标 | H002 通过但 `target.indices` 为空（`:288-291`） |
| H004 | Cray 指针有 pointer_name | `HirCrayPointerStmt` 的 pair 缺 pointer_name（`:295-299`） |
| H005 | Cray 指针有 pointee_name | pair 缺 pointee_name（`:300-302`） |
| H006 | PURE 过程无 I/O | `hu.is_pure` 且 body 含 `HirIoStmt`（`:304-310`） |

### 9.4 H007 —— 名字解析门（`_validate_names`，`:149-211`）

目的（`:156-163`）：每个变量引用必须在作用域符号表里解析得到，否则 lowering 会「静默默认」。
遍历每个语句经 `_iter_var_refs`（`:238-259`）得到的引用节点，对每个名字 `n`：

跳过（即**不算未解析**）的条件，按代码顺序：

1. `not n` 或 `n.startswith('_')`（`:185`）；
2. `HirSubstringRef` 且 `target is not None`（成员链切片，名字是成员不是变量）（`:187-189`）；
3. `not (n[0].isalpha() or n[0] == '_')`（数字 token 被建模成名字，如 DATA 计数）（`:190-191`）；
4. `n.lower() in ext_imports`（USE 导入的 native 模块名）（`:192-193`）；
5. `low in unit_params_local`（单元 PARAMETER，晚于 gate 注册）（`:194-196`）；
6. `low in rename_local`（USE-rename 别名，解析到模块原名）（`:197-198`）；
7. `_is_intrinsic_module_constant(n)`（`C_NULL_PTR` / `ERROR_UNIT` / `C_INT` 等，
   `:227-235` 调 `intrinsic_module_constant_ref` 或 `intrinsic_module_kind`）（`:199-200`）。

以上都不满足，且 `symbols.lookup(low) is None` 且不在任何宿主链 scope 里
（`_lookup_in_hosts`，`:214-224`）→ 报 **H007**（`:201-208`）。

关键输入：
- `ext_imports = external_module_use.get((hu.file_id, hu.name.lower()))`，并叠加宿主链
  各 `(file_id, host)` 的导入（宿主关联）（`:165-171`）；
- `unit_params_local = unit_params.get(hu.name.lower(), {})`（`:172`）；
- `rename_local = module_rename_map.get((hu.file_id, hu.name.lower()), {})`（`:177-178`）；
- 每个单元先 `symbols.set_current_unit(...)`，`finally` 重置（`:179-210`）。

`_iter_var_refs`（`:238-259`）的一处特殊：`HirBinaryOp` 且 `op == "="` 时**只递归 right、
不递归 left**（`:242-247`）——因为 `keyword = value` 或赋值目标的 left 是名字/目标，
不是变量引用。

### 9.5 H008 —— 表达式类型门（`_validate_expr_types`，`:84-102`）

对每个语句，`_iter_hir_exprs`（`:132-146`，前序）得每个 HIR 表达式节点；若
`node.cpp_type is None` 且**不豁免** → 报 **H008**（`:94-101`）。

**豁免规则 `_is_h008_exempt`（`:105-129`）**：

1. `HirFunctionCall` 且 `is_intrinsic` → 豁免（结果类型在 intrinsic/runtime 域，由 lowering 解析）
   （`:115-116`）；
2. 空 `HirArrayConstructor`（无元素，无从推元素类型）→ 豁免（`:117-118`）；
3. `HirBinaryOp`：left 或 right 任一豁免 → 豁免（`:119-120`）；
4. `HirUnaryOp`：operand 豁免 → 豁免（`:121-122`）；
5. `HirArrayConstructor`/`HirImpliedDo`：元素非空且**全部**豁免 → 豁免（`:123-128`）。

这与 §5 的 `ExprTypeResolutionPass` 是**成对**的：pass 填 `cpp_type`，gate 断言它非 None
（豁免项除外）。这正是「lowering 可以无防御地读表达式类型」的依据（`hir_validation.py:44-46`
注释，且 `_is_h008_exempt` 的代码 `:105-129` 与之一致）。

### 9.6 「lowering 可以依赖它们」的确切含义

- **H007 保证**每个变量引用能解析到符号 → lowering 读 `symbol.xxx` 时 `None` 表示
  「不该发生」，而非「未知」；
- **H008 保证**每个非豁免表达式有 `cpp_type` → lowering 读 `expr.cpp_type` 无需默认值。

注意：这是**门禁**（有 error 即 `PassResult.failure`，管线 fail-fast），不是「修正」——
它不改任何东西，`produces` 为空集（`hir_validation.py:26`）。

---

## 10. 横向专题 A：参数 ABI 类别的完整枚举与判定

### 10.1 类别词汇表（唯一权威）

`src/abi/arg_classes.py:39-48` 定义 `ARG_ABI_CLASSES`（`FrozenSet[str]`，8 个）：

| 类 | 含义（`:39-48` 注释） |
|---|---|
| `array` | 整个数组 / 数组元素按指针传 |
| `char_star` | CHARACTER 实参：数据指针 + 隐藏长度 |
| `char_star_null` | 非 CHARACTER 实参传给 CHARACTER*(*) dummy：null + 0 |
| `external_dummy` | EXTERNAL dummy：指向调用者过程实参的指针 |
| `external_func` | 外部 FUNCTION：`reinterpret_cast<void*>(&fn)` |
| `literal` | 物化临时量（无可寻址存储） |
| `omitted` | OPTIONAL dummy 被省略：**在其槽位**放裸 nullptr |
| `scalar` | 普通标量：取地址 |

`MIN_ARG_ABI_CLASSES = 8`（`:56`，写字面量而非从集合推导，防「截断的集合自我同意」）。
`is_known_arg_abi`（`:59-61`）、`require_arg_abi`（`:74-80`，未知类抛
`UnknownArgAbiClass`，`:64-71`）。模块**不 import `src.hir`**（`:29-32`），只放字符串与
纯谓词。

### 10.2 生产者（本阶段内外）

| 类 | 生产点 |
|---|---|
| `array` / `literal` / `scalar` / `external_func` / `external_dummy` / `char_star` / `char_star_null` | `CallABIClassifierPass._classify_arg`（`call_abi_classifier.py:251-298`）与 `_classify_char_arg`（`:300-351`）——**Phase 3** |
| `omitted` | Phase 4 lowering：`src/lowering/call_hir.py:486-498`（`_empty_arg_abi` 返回 `"omitted"`） |

`src/abi/arg_classes.py:20-22` 的注释（注释云云）说模块 docstring 曾列 7 类、
`call_lowering` 列 8 类、`nodes.py` 提了一个无生产者的 `subroutine_dummy`；`test_abi_class_authority.py`
是守卫（`:24-27` 注释）。

### 10.3 消费者与槽位装饰（`wrap_call_arg`，`call_lowering.py:55-234`）

签名带一批布尔参数：`char_len`、`is_raw_ptr`、`is_descriptor_view`、`is_bare_c_array`、
`callee_is_assumed_char`、`is_const_lvalue`、`is_substr_lvalue`、`declared_cpp_type`、
`int_width`、`real_width`（`:55-68`）。返回
`(wrapped_expr, extra_stmts, new_temp_counter, second_arg)`，其中 **`second_arg` 是隐藏长度**
（`CppLiteral` 或 `.size()` 调用）（`:94-96`）。

分派（`:101-234`）：

| `abi` | 行为 |
|---|---|
| `char_star` | `_wrap_char_star(...)`（`:101-106`） |
| `char_star_null` | `_wrap_char_star_null(temp_counter)`：声明 `void* _f2c_cat_{tc} = nullptr`，返回 `(该变量, stmts, tc, CppLiteral("0"))`（`:107-108, :493-508`） |
| `omitted` | 返回 `CppLiteral("nullptr")`，`second_arg=None`（**裸 nullptr 留在原位**，不包 `f2c_arg`）（`:109-116`） |
| `scalar` | `is_const_lvalue` 或 `arg_expr` 是 `CppLiteral` → `CppF2CArg(...)`；否则 `CppAddrOf(...)`（`:117-135`） |
| `array` | `declared_cpp_type` 是数值 fundamental → `CppAddrOf`；`is_descriptor_view` → `.base()`；`is_bare_c_array` → 裸名；否则 `CppF2CArg(...)`。`char_len>0` 时 `second_arg = CppLiteral(str(char_len))`（`:136-213`） |
| `external_func` | `_wrap_external_func(ea)`：`reinterpret_cast<void*>(&emit_abi_func_name(name))`（`:214-215, :237-244`） |
| `external_dummy` | `_wrap_external_dummy(ea)`：`CppVariableRef(f"_p_{name}")`（`:216-218, :247-250`） |
| `literal` | 先 `pack_descriptor_slice`（非连续段打包），再 `CppF2CArg(...)`（`:219-225`） |
| 其它 | `require_arg_abi(abi)`（未知类抛异常），再 `AssertionError`（已知类但无 arm，`:226-234`） |

**无尾随默认分支**是刻意的（`:226-231`）：旧代码的默认 `CppF2CArg` 会把未识别实参包成
无隐藏长度，callee 读到一个从未被填的槽。

### 10.4 隐藏 CHARACTER 长度的完整规则

**规则来源**：`needs_hidden_char_len`（`src/abi/calling.py:15-42`）——**唯一权威**。
注释（`:18-30`）称：Fortran ABI 在每个 CHARACTER 实参之后传一个字符串长度，固定长度、
假定长度、数组（元素长度）皆然；并称已对 gfortran dump-tree
（`callee(toktyp, errtok, thru, 8, 20, 3)` 对应 `CHARACTER(8) TOKTYP(3)`）与 ifort 反汇编
核实。（注释云云；代码 `:32-42` 实现该谓词。）

**声明侧**（callee 签名）预留 `_f2c_len_<name>` 槽：`hidden_len_param_name`
（`calling.py:56-68`）是槽名拼写的唯一权威；`is_hidden_len_param`（`:45-53`）
以 `startswith("_f2c_len_")` 判定。

**调用侧**（call site）：
- classifier 决定是否存在槽（`CallABIClassifierPass._classify_call_args`，§6.5）：
  `char_star` 或（`array` 且 CHARACTER 数组）时写 `char_len`；
- `wrap_call_arg` 的 `char_star` 与 `array` 分支据 `char_len > 0` 产出 `second_arg`
  （`call_lowering.py:212, :361-382`）；
- 对 `char_star` 的 lvalue 情形，`_wrap_char_star_lvalue`（`:312-382`）：
  - `char_len > 0` → `second_arg = CppLiteral(str(char_len))`（`:363-367`）；
  - `char_len == 0` 且是简单变量 → `second_arg = <var>.size()`（`:368-372`）；
  - `char_len == 0` 且是数组元素 → `second_arg = arg_expr.size()`（`:373-381`）。
- 子串 lvalue（`_wrap_char_star_substr`，`:385-440`）：常界 → `CppLiteral(hi-lo+1)`；
  变界 → `hi - lo + 1` 表达式（`:427-438`）。
- 非可寻址表达式（`_wrap_char_star_temp`，`:453-490`）：`char_len > 0` 或字符串字面量 →
  物化 `fstring<N>` 临时量并传 `CppLiteral(str(char_len))`；否则物化临时量并传 `.size()`。

**补位**：`finalize_params` 会给被调用者签名按 `call_arg_hidden_counts` 追加 `f2c_len` 槽，
并给尾部长度槽 `default_value="-1"`（§7.5），因此调用点稀疏传长度也能编译。

---

## 11. 横向专题 B：`HirCallArg` 与其如何决定槽位数

### 11.1 `HirCallArg`（`src/hir/nodes.py:203-216`）

```python
@dataclass
class HirCallArg:
    expr: Optional[HirExpr] = None
    arg_abi: str = ""   # ABI classification (set by CallABIClassifierPass)
    char_len: int = 0   # hidden CHARACTER length (for CHARACTER*(*) args)
```

三个字段：`expr`（实参表达式）、`arg_abi`（ABI 类，Phase 3 填）、`char_len`（隐藏长度）。
其 docstring（`:204-213`）刻意**不**重述类别集合，改指向 `abi.arg_classes`（注释云云：
曾因三处 prose 漂移出事故）。

`HirCall`（`:219-229`）持有 `args: List[HirCallArg]`、`alt_return_labels: List[int]`、
`keyword_args: List[(dummy_lower, arg_index)]`。

### 11.2 一个调用点的 ABI 槽位数

对某个调用点，其发出的槽位 = **可见实参数 + 该点实际存在的隐藏长度槽数**：

- 可见数 = `len(node.args)`（`call_counts.py:44`）；
- 隐藏数 = 满足 `arg_abi in {char_star, char_star_null}` 或
  (`arg_abi == "array"` 且 `char_len > 0`) 的实参数个数（`call_counts.py:45-49`）。
- 总 = 二者之和（`call_counts.py:50`）。

**每槽的形态**（由 `wrap_call_arg` 决定，§10.3）：可见槽可能是 `T*`（`CppAddrOf`）、
`void*`（`CppF2CArg`）、裸 `nullptr`（omitted）等；隐藏槽是 `f2c_len` 值
（`CppLiteral` / `.size()`）。**两者类型不同**，这正是三张 counts 表必须分开的原因
（§7.4）。

### 11.3 三张表的最终用途对照

| 表 | 谁读 | 用途 |
|---|---|---|
| `call_arg_counts` | `ForwardDeclPass`（无定义的 fallback，全 void*）（`forward_decls.py:569`）；`call_hir.py:433-437`（无定义调用点的补齐） | 总槽数 |
| `call_arg_visible_counts` | `finalize_params`（`unit_hir.py:143,179`）；`call_hir.py:416,418` | 多余可见实参 → 插 `void*` |
| `call_arg_hidden_counts` | `finalize_params`（`unit_hir.py:144,180`）；`call_hir.py:417,420` | 多余隐藏长度 → 追加 `f2c_len` |

---

## 12. 附录：顺序与易错点速查

1. **Phase 3 的 9 个 pass 全部非 optional**（§0.2）。任一 `requires` 未满足即抛
   `PassDependencyError`（`infrastructure.py:617-619`）。
2. **改 HIR 的 5 个 pass**：OperatorOverloadResolve、GenericInterfaceResolve、
   ExprTypeResolution、CallABIClassifier（以及 `HIRPreLoweringValidationPass` 只读不写）。
   它们的 `produces` 都写 `hir_units`。
3. **只写 ctx 表的 4 个 pass**：FlowAnalysis（`flow_info`）、CrossFileInclude
   （`file_includes`）、CallArgCount（三个 counts）、ForwardDecl（`_external_fwd_decls`）。
4. **`CrossFileIncludePass` 输出的 `forward_decls` 恒为空**（§4.2，代码事实）。
5. **`OperatorOverloadResolvePass` 的 `type_cache` 是扁平 name-keyed**（§1.3-4）；
   `GenericInterfaceResolvePass` 用调用单元自身作用域优先（§3.6）。同名跨单元时二者
   行为不同。
6. **`HirCallArg.char_len == 0` 是合法值**（CHARACTER 但长度未知/为 0），与「没有隐藏槽」
   靠 `arg_abi` 区分（§6.9、§10.4）。
7. **`call_arg_counts[name] != visible + hidden`**（§7.4）——两个最大值可能来自不同调用点。
8. **`ForwardDeclPass` 的 fallback 声明全是 `void*`**（§8.9），所以它必须在 classifier
   之后运行才能数对 `n_args`（`pipeline_def.py:152-158`）。
9. **`HIRPreLoweringValidationPass` 与 `HIRValidationPass` 是父子类**（同文件），
   `name` 不同（`"hir-pre-lowering-gate"` vs `"hir-validate"`），`produces` 都为空集。
10. **`HIRPreLoweringValidationPass.requires` 无 `interface_map`、无 `check_expr_types`**
    ——后者是 `run()` 的实参（§9）。
11. **两个共享遍历权威**：`hir_expr_positions`（class-keyed 表达式）与
    `CONSTRUCT_BODY_ATTRS`（语句体）。Phase 3 的手写遍历基本都已改走它们（§0.5）。
12. **`collect_call_arg_counts` 在 `CallArgCountPass` 里未传 `gs`**，在 `ForwardDeclPass`
    里传了——数组伪装成调用的过滤口径不同（§7.1）。是否有实际影响 `待确认`。

---

*本文只描述 Phase 3（`pipeline_def.py:133-161`）的 9 个 pass 及其直接依赖的 ABI/遍历权威。
未覆盖 Phase 4 的 lowering 实现细节，除为说明消费方所必需的行号引用。*
