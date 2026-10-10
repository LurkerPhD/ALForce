# Kernel — Phase 1：dict AST → typed HIR（8 个 pass）

> 读者假设：完全不了解本项目。本文**只依据代码本身**下结论；每条论断附 `相对路径:行号`。
> docstring/注释可能 stale —— 凡仅靠注释支撑的结论都标注「**注释云云（代码未证实）**」。
> 权威定义：`src/passes/pipeline_def.py`。本文只覆盖 Phase 1，即 `_PHASE1_PASSES`（`src/passes/pipeline_def.py:93-111`）。
> 其他 Phase 的概览见 [`../architecture/pipeline.md`](../architecture/pipeline.md)。

---

## 0. 本 Phase 的边界与调度

### 0.1 位置与数量

`_PHASE1_PASSES`（`src/passes/pipeline_def.py:93-111`）是 `_PIPELINE_PASSES` 的头部 8 项（`:185-186`）：

| index | pass class | 文件 | 备注 |
|---|---|---|---|
| 0 | `FortranASTToHIRPass` | `src/passes/ast_to_hir.py` | **唯一允许读 `input_data` 的 pass** |
| 1 | `HIRValidationPass` | `src/passes/hir_validation.py` | 结构校验 H001–H006 |
| 2 | `SymbolCollectorPass` | `src/passes/symbol_collector.py` | 符号表 + `_cray_pointer_map` |
| 3 | `ModuleUsePass` | `src/passes/module_use_pass.py` | module 变量 / USE 映射 / `mixed_build` |
| 4 | `CrayPointerResolverPass` | `src/passes/cray_pointer_resolver.py` | Cray pointee → `HirSymbol` 字段 |
| 5 | `StatementFunctionPass` | `src/passes/stmt_func_detect.py` | 语句函数检测（**必须早于 6**） |
| 6 | `ImplicitResolverPass` | `src/passes/implicit_resolver.py` | 隐式类型解析 |
| 7 | `EntryExpanderPass` | `src/passes/entry_expander.py` | ENTRY 点 → `ctx.entry_info` |

（pass 序号在 `_PHASE1_PASSES` 的尾部注释里从 0 编到 7；`pipeline_def.py` 的 docstring 也写 "passes 0-7 = AST→HIR (8 analysis passes)"，`:67-73`。列表顺序是权威。）

### 0.2 AST 生命周期：Phase 1 结束即销毁

`create_full_pipeline()` 设 `pipeline.purge_ast_after_n_passes = 8`（`src/passes/pipeline_def.py:88`）。
`PassPipeline._maybe_purge_ast`（`src/passes/infrastructure.py:621-627`）在 `i == purge_ast_after_n_passes - 1`（即 index 7，`EntryExpanderPass` 之后）把 pipeline 的 `data` 换成 `None`：

```python
if self.purge_ast_after_n_passes and i == self.purge_ast_after_n_passes - 1:
    ctx._purge_ast_after_hir_conversion()
    return None   # AST consumed; Phase 2+ passes MUST use ctx.hir_units
```

`ctx._purge_ast_after_hir_conversion()` 是一个空方法（`src/passes/infrastructure.py:319-340`），**purge 的真正机制是返回 `None` 替换 `data`**：
方法本身只承载解释性 docstring（那段解释是**注释**；机制是 `_maybe_purge_ast` 的返回 `None`）。

因此：**Phase 1 的 8 个 pass 中，只有 index 0 拿得到原始 dict AST**；index 1–7 拿到的 `input_data` 都还是同一个 dict（因为 purge 只在 index 7 后触发），但它们的实现全部只读 `ctx.hir_units`（见各 pass 的 `run`），不读 `input_data` 的结构（除 `HIRValidationPass`/`HIRPreLoweringValidationPass` 把 `input_data` 原样透传）。

### 0.3 依赖门（`requires` / `produces`）

`Pass` 基类（`src/passes/infrastructure.py:394-431`）声明 `requires` / `produces` / `optional`。三个约束由 `PassPipeline` 在跑之前强制：

- `_validate_deps`（`:633-667`）：每个 `requires` 字段必须被**某个** pass 的 `produces` 覆盖；且有**拓扑序**检查 —— 某 `requires` 字段的第一个 producer 的 index 必须小于该 pass 的 index（`:651-665`）。
- `_dependency_gate`（`:594-619`）：运行期依赖不满足 → 非 optional pass 抛 `PassDependencyError`（致命）；optional pass 打 stderr skip；`--pass-filter` 调试模式下只有警告。
- `_produced` 初始为 `{"parse_result"}`（`:529`），所以 `FortranASTToHIRPass.requires = {"parse_result"}`（`:68`）被满足。

Phase 1 全部 8 个 pass 的 `optional` 都是默认 `False`（没有一个类重写 `optional`；`src/passes/infrastructure.py:418` 是默认值）。

---

## 1. `FortranASTToHIRPass`（index 0）

### 1.1 元数据

| 项 | 值 | 出处 |
|---|---|---|
| 类 | `FortranASTToHIRPass` | `src/passes/ast_to_hir.py:53` |
| `name` | `"ast-to-hir"` | `:64` |
| `input_type` / `output_type` | `dict` / `dict` | `:67-68` |
| `requires` | `{"parse_result"}` | `:68` |
| `produces` | `{"hir_units"}` | `:69` |
| `optional` | `False`（默认） | `src/passes/infrastructure.py:418` |
| 构造器状态 | `self._dc`、`self._param_values` | `:71-73` |

### 1.2 职责

dict AST（`parse.json` 结构：`{"files": [{"status","source_path","id","units":[...]}]}`）→ typed HIR。构造 `list[HirUnit]` 写入 `ctx.hir_units`（`:289`）。**只做结构转换**；类型解析、隐式类型、COMMON 布局留给后续 pass（`:9-11`）。

### 1.3 `run()` 逐步流程

```
run(ctx, input_data)                         # :265-291
├─ self._dc = DiagnosticCollector()          # :266
├─ files = input_data.get("files", [])       # :270
├─ for finfo in files:                       # :271
│   ├─ if finfo.get("status") != "ok": continue          # :272-273  ← 非 ok 文件整包跳过
│   ├─ source_path = finfo.get("source_path","")         # :274
│   ├─ file_id    = finfo.get("id","")                     # :275
│   └─ for unit_dict in finfo.get("units", []):          # :276
│       ├─ self._current_file_id = file_id               # :278  ← 供 flags_for_file 用
│       ├─ hir_unit = self._convert_unit(unit_dict, source_path, file_id)   # :280
│       │     except PipelineError as e:                 # :281-285
│       │         _dc.error("E013", f"{source_path}: {e}"); hir_unit = None
│       └─ if hir_unit is not None: all_units.append(hir_unit)   # :286-287
├─ ctx.hir_units = all_units                 # :289
└─ _dc.note("N003", f"Converted {len(all_units)} unit(s) to typed HIR")  # :290
   return PassResult.success(input_data, diagnostics=self._dc)            # :291
```

错误路径：单个 unit 抛 `PipelineError` → 记 `E013` 错误诊断，丢弃该 unit（**不中断**），其余 unit 继续。`run` 恒返回 `PassResult.success`（`ok=True`），错误只在 `diagnostics` 里（`E013` 由上层决定是否致命）。

### 1.4 单单元转换：`_convert_unit`

`_convert_unit`（`:578-619`）是每个 unit 的入口：

1. `utype = unit.get("__type__","")`；`kind = _UNIT_KIND_MAP.get(utype)`（`:584-585`）。`_UNIT_KIND_MAP`（`:44-50`）是**唯一**的 unit 类型映射表：

   | dict `__type__` | `HirUnitKind` |
   |---|---|
   | `"Program"` | `PROGRAM` |
   | `"Subroutine"` | `SUBROUTINE` |
   | `"Function"` | `FUNCTION` |
   | `"BlockData"` | `BLOCK_DATA` |
   | `"Module"` | `MODULE` |

   映射不到 → `return None`（`:586-587`，该 unit 被静默丢弃）。

2. 重置 per-unit 环境（`:589-602`）：
   - `self._param_values.clear()`，再 `update(inherited_params)`（`:589-591`）。
   - `self._known_arrays` / `_known_array_sizes` / `_array_ranks` / `_unit_stmt_funcs` 从 `inherited_*` 拷贝（host association：CONTAINS 子程序继承宿主环境），再叠加自身声明（`:599-602`）。

3. 对 `body_nodes = unit.get("body", [])` 做三轮预扫描（`:605-607`）：
   - `_precollect_param_values`（`:377-395`）：找出 `PARAMETER`（`var_type=="PARAMETER"` 或 attributes 含 `PARAMETER`）的 `initial_value`，把 `name.lower() → int|float` 存入 `self._param_values`。**只收 int/float 字面量**。
   - `_precollect_array_decls`（`:397-437`）：对每个 `Declaration`，若带 `DIMENSION` attribute、或变量级 `dimension`、或声明级 `dimensions` → 该名进 `_known_arrays`；`_array_ranks[name] = len(dims)`；`_known_array_sizes[name] = _compute_array_size(dims)`（`:417`，用 `_compute_array_size` `:75-110` 折常量维；非全常量时用 `_param_values` 二次尝试 `:419-437`）。
   - `_precollect_stmt_funcs`（`:439-465`）：处理 `Dimension` 语句（变量进 `_known_arrays`）、`PointerStmt` 的 pointee（进 `_known_arrays`）、以及**语句函数雏形** —— `Assignment` 的 target 是 `ArrayRef`、名字不在 `_known_arrays`、且所有 subscript 都是 `Identifier` → 进 `_unit_stmt_funcs`（`:454-465`）。

4. `optional_names = _collect_optional_param_names(body_nodes)`（`:642-656`，扫 attributes 含 `OPTIONAL`）；`value_names = _collect_value_param_names(body_nodes)`（`:658-676`，扫 attributes 含 `VALUE`）。

5. `_scan_entry_points(body_nodes, ...)`（`:467-492`）：把 body 里内嵌的 `Subroutine`/`Function` 节点（其实是 ENTRY 点）从 body 里剔除，生成 `HirEntry(name, params, body_index=len(body_stmts))`；返回 `(entry_list, body_stmts)`。

6. `_build_hir_unit(...)`（`:521-549`）：构造 `HirUnit`，字段来自 unit dict 的同名键（`:525-538`）：`kind/name/source_file/file_id/is_elemental/is_pure/is_bind_c/private_default/private_names/public_names`（后两者 lowercased）、`params`（`_convert_params`）、`body`（`_convert_body`）。然后：
   - `hir.entries = entry_list`；若为空再 `_collect_parser_entries`（`:494-519`，从 parser 的 `unit["entries"]` 读，`body_pos` 需减去 prior entries 数 `corrected_pos = body_pos - ei`）。
   - `_resolve_function_return_type(unit, hir, kind)`（`:297-375`，见 1.6）。
   - `hir.result_name = unit.get("result_name","").lower()`（`:546-548`）。

7. `_convert_contained_units(unit, ..., hir)`（`:551-576`）：对 `unit["contains"]` 逐个 `_convert_unit`，把宿主环境快照传下去（`host_arrays/host_sizes/host_ranks/host_stmt_funcs`，`host_params=dict(self._param_values)`），结果 append 到 `hir.contains`。

### 1.5 语句映射（dict AST → `HirStmt`）

调度器是 `_convert_stmt`（`:1563-1598`）。这是 **dict `__type__` → HIR 语句类的唯一分派表**：

| dict `__type__` | 转换函数 | 产出 `HirStmt` |
|---|---|---|
| `Assignment`、`Call` | `_convert_assign_stmt` `:1267-1301` | `HirAssignment` / `HirCall` |
| `IfBlock` | `_convert_if_block` `:1303-1320` | `HirIf`（含 `else_if_blocks` → `HirElseIf`、`else_body`） |
| `ArithmeticIf` | `_convert_arithmetic_if` `:1322-1333` | `HirArithmeticIf` |
| `DoLoop` | `_convert_do_loop` `:1335-1351` | `HirDoLoop` |
| `Goto`、`ComputedGoto` | `_convert_goto_stmt` `:1353-1369` | `HirGoto`（`labels` 或 `allowed_labels` → `computed_labels`） |
| `Return` | `_convert_return_stmt` `:1371-1380` | `HirReturn` |
| `Stop`、`Continue`、`CONTINUE`、`Cycle`、`Exit`、`ASTNode` | `_convert_stop_continue` `:1382-1410` | `HirStop`/`HirContinue`/`HirCycle`/`HirExit`；`ASTNode` 按 `node_type` 19/20/21 分派（`:1400-1409`） |
| `IoStatement`、`Format`、`DataStmt`、`Equivalence` | `_convert_io_format_data` `:1412-1447` | `HirIoStmt`/`HirFormat`/`HirDataStmt`/`HirEquivStmt` |
| `SelectCase` | `_convert_select_case` `:1160-1173` | `HirSelectCase` |
| `Allocate`、`Deallocate`、`PointerAssignment`、`NullifyStmt`、`PointerStmt` | `_convert_alloc_dealloc` `:1449-1489` | `HirAllocate`/`HirDeallocate`/`HirPointerAssignment`/`HirNullify`/`HirCrayPointerStmt` |
| `WhereConstruct`、`ForallConstruct` | `_convert_where_forall` `:1491-1499` | `HirWhere`/`HirForall` |
| `CppDirective` | 就地构造 `:1590-1592` | `HirCppDirective` |
| `Declaration`、`TypeDeclaration`、`StructureDeclaration`、`UseStmt`、`InterfaceBlock` | `_convert_decl_stmt` `:1501-1561` | `HirDeclaration`/`HirStructureDef`/`HirUseStmt`/`HirInterfaceBlock` |
| **其他** | —— | `return None`（`:1597-1598`，**语句被静默丢弃**） |

`_convert_body`（`:682-707`）在每次转换后**统一盖 source location**：

```python
s.source_loc = SourceLocation(file=node.get("source_file","") or "",
                              line=node.get("line",0) or 0,
                              col=node.get("col",0) or 0)     # :701-705
```

`BlockConstruct`（BLOCK … END BLOCK，F2008 8.1.4）是**唯一被展平**的构造：其 `body` 递归后直接 extend 进外层语句列表（`:687-696`），**不建节点**、无块作用域。

> 注意字段名：本项目在 HIR 层用 `source_loc`（类型 `SourceLocation`），`HirStmt.source_loc`（`src/hir/nodes.py:184`）与 `HirExpr.source_loc`（`:974`）。AGENTS.md 常提到 "SourceSpan" —— 那是概念名，HIR 代码里的字段是 `source_loc`。

### 1.6 FUNCTION 返回类型（`_resolve_function_return_type`）

`:297-375`，仅对 `kind == FUNCTION`：

- `ret_type in ("INTEGER","REAL","COMPLEX","LOGICAL")` → `_scalar_cpp_type(ret_type, ret_kind)`（`:304-305`）。
- `ret_type in ("DOUBLE PRECISION","DOUBLE")` → `_scalar_cpp_type(ret_type, 0)`（`:306-307`）。
- `ret_type` 以 `CHARACTER` 开头 → 用正则分 `*`（assumed-length → `length=-1`）与 `*<digits>`（`:308-316`），产 `CppStringType(length=...)`。
- `TYPE(<name>)` → `CppNamedType(name=<name>.lower())`（`:317-319`）。
- `ret_type` 为空 → `_return_type_from_body_decl(unit)`（`:347-375`）：扫 body 里的 `Declaration`，找名字等于函数名或 `result_name` 的变量，按其 `var_type/kind/char_len` 定类型。
- 若最终仍为 `None`，留给 `ImplicitResolverPass._resolve_function_return_types`（见 §7.5）。

`_scalar_cpp_type`（`:325-345`）**不手搓 CppFundamentalType 名**，而是走 `src/type_mapping.fortran_to_cpp_type`，并用 `flags_for_file(self._ctx, self._current_file_id)` 取该文件的 flag（`:338-343`）。

### 1.7 表达式映射（dict AST → `HirExpr`）

`_convert_expr`（`:1873-1883`）包一层，先调 `_convert_expr_inner`，成功后盖 `source_loc`（`:1877-1882`）。

`_convert_expr_inner`（`:1885-1932`）分派：

| 输入 | 产出 |
|---|---|
| 非 dict，`int`/`float`/`str` | `HirLiteral(value=..., lit_type=INTEGER/REAL/CHARACTER)`（`:1888-1896`） |
| `Literal` | `_convert_literal_expr` `:1934-1950` → `HirLiteral`（COMPLEX 的 list value 逐元素转 `HirVariable`/`HirExpr`） |
| `Identifier` | `HirVariable(name=<name>.lower())`（`:1902-1903`） |
| `BinaryOp` | `HirBinaryOp(op, left, right)`（`:1904-1909`） |
| `UnaryOp` | `HirUnaryOp(op, operand)`（`:1910-1914`） |
| `ArrayRef` | `_convert_array_ref_expr` `:1952-2003` |
| `FunctionCall` | `_convert_call_expr` `:2019-2038`（**可能返回 `HirArrayRef`**，见下） |
| `MemberAccess` | `HirMemberAccess(target, member)`（`:1919-1923`） |
| `MemberArrayRef` | `_convert_member_array_ref` `:2040-2080` |
| `ImpliedDo` | `_convert_implied_do_expr` `:2082-2093` |
| `ArrayConstructor` | `_convert_array_constructor` `:2095-2098` |
| `SubstringRef` | `_convert_substring_ref_expr` `:2100-2123` |
| 其他 | `None`（`:1932`） |

关键派生逻辑：

- **`ArrayRef` vs `FunctionCall` 的歧义消解**由 `_convert_call_expr`（`:2019-2038`）做：`if raw_name.lower() in self._known_arrays: return HirArrayRef(...)`（`:2022-2027`）。所以“名字被预扫描判定为数组”时，`name(expr)` 建 `HirArrayRef` 而非 `HirFunctionCall`。
- **intrinsic 标记**：`is_intrin = node.get("is_intrinsic", False)`；**若名字在本单元 `_unit_stmt_funcs` 里则不加** `INTRINSIC_NAMES`（`:2031-2033`）—— 语句函数遮蔽 intrinsic。
- **`a(scalar, :)` 展开**（`:1960-1976`）：当名字是已知数组、range 形如 `[scalar, None]`、且 `_array_ranks.get(name, 2) > 1` → 展开成 `HirArrayRef(name, [first_idx, [None, None]])`；rank-1 数组的 `a(1:)`/`a(:)` **不展开**，走 `HirSubstringRef`。
- `HirArrayRef.indices` 元素类型是混合的：标量 subscript 是 `HirExpr`，range subscript 是 `[lo, hi]`（元素可 `None`）。`_convert_mixed_indices`（`:2005-2017`）负责这个混合形状。

### 1.8 声明与 `is_array` 等派生字段

`_convert_declaration`（`:1600-1651`）：

1. `_normalize_decl_header`（`:1668-1694`）→ `(var_type, raw_length)`；无 `var_type` 且无维度 → `return None, None`（声明被丢）；`CHARACTER*(*)` → `length=-1`。
2. `is_meta`：`var_type.upper() in ("DIMENSION","SAVE","EXTERNAL","NAMELIST","PARAMETER","COMMON","IMPLICIT","PROCEDURE","")`（`:1612-1615`）。这是**唯一次**的 Fortran 关键字分类点，`HirDeclaration.is_meta` 存之。
3. 每个 `variables` 项 → `HirSymbol`（`_make_decl_symbol` `:1653-1666`）：
   - `cpp_name = vname`（此时未 mangle）；
   - `cpp_type = _convert_decl_cpp_type(...)`；
   - `fortran_type = "" if is_meta else vi.get("type", var_type)`；
   - **`is_array = len(dims) > 0`**（`:1662`）；
   - `dimensions = dims`（`_convert_decl_dimensions` `:1696-1711` 产 `List[HirDim]`）；
   - `init_value = _convert_expr(raw_init)`；
   - `is_common = (var_type.upper() == "COMMON")`。

`_convert_decl_cpp_type`（`:1752-1856`）解析类型：

- `TYPE(<name>)` → `CppNamedType(<name>.lower())`；特例 `TYPE(c_ptr)` → `CppPointerType(CppFundamentalType("void",0))`（`:1757-1769`）。
- `PROCEDURE` → 返回 `None`（结果类型由 `TypeDeclPass` 在单元粒度解析；`:1770-1777`）。
- 空类型或 `is_meta` → `None`（`:1778-1779`）。
- 否则走 `fortran_to_cpp_type(FortranType.from_decl(...), flags)`（`:1855-1856`）。CHARACTER 长度：变量级 `char_len` 优先；`cl == -2` 或 `length_deferred` → deferred（`:1799-1809`）；`cl < 0` → `None`；裸 CHARACTER → `1`（`:1810-1812`）。
- **数组维度**用**已解析**的 `dims`（`HirDim`）而非原始符号串（`:1818-1854`），以保证 `REAL :: arr(n)`（`n` 是 PARAMETER）能内联成常量 extent。显式 `(lo:hi)` 保持二元 list 形状（否则丢下界）。

`HirDim`（`src/hir/nodes.py:157-173`）的字段：`lower: Optional[int]`、`upper: Optional[int]`、`dim_expr: str`、`lower_expr/upper_expr: Optional[HirExpr]`。

### 1.9 DATA 语句的特殊处理（`_expand_implied_do_target`）

`DATA` 的 implied-DO 展开是这一 pass 里最易错的逻辑（`:171-263`、`:839-1158`）。要点：

- `_expand_implied_do_target`（`:171-250`）递归展开嵌套 implied-DO，把 DO 变量**代入 body 自带的 subscript**（`:241-248` 的 `ArrayRef` 分支）。注释强调：把 `MM(1,J)` 错展成 `MM(K)` 是**静默**错误（`f2c::arr` 的扁平访问会落到真实元素而编译通过，LAPACK `slaruv.f` 的 RNG 因此进入吸收态）。
- `_ast_int_value`（`:112-169`）折常量表达式（`Literal`/`Identifier`（查 `_param_values`）/`UnaryOp`/`BinaryOp`），**未知标识符返回 `None`（不是 1）**。
- 分组用 parser 的 `target_groups`/`value_groups`（`:847-882`）；`_pair_data_grouped`（`:887-938`）处理；无 group 信息时 `_pair_data_sequential`（`:1002-1047`）。
- `DataRepeatCount` 会按 `_param_values` 展开（`:850-877`）。

### 1.10 该 pass 的耦合点

- 写出 `ctx.hir_units`（`List[HirUnit]`）—— Phase 1 其余全部 pass 与 Phase 2+ 都读它。
- 读 `ctx` 仅用于 `flags_for_file`（`:338`、`:1782`）——即 `int_width`/`real_width`/`fortran_compiler`/`file_flags`。
- **嵌套调用**：`module_use_pass` 的 native-module 派生会**再次**调用 `FortranASTToHIRPass().run(sub, {...})`（`src/passes/module_use_pass.py:1434`、`:1473`），在一个子 `PassContext` 上重建 HIR。这不是 pipeline 里的第 0 个 pass，而是 pass 3 内部的一次独立调用。

---

## 2. `HIRValidationPass`（index 1）

### 2.1 元数据

| 项 | 值 | 出处 |
|---|---|---|
| 类 | `HIRValidationPass` | `src/passes/hir_validation.py:18` |
| `name` | `"hir-validate"` | `:21` |
| `requires` | `{"hir_units"}` | `:25` |
| `produces` | `set()`（空） | `:26` |
| `optional` | `False` | 默认 |

### 2.2 算法

```
run(ctx, input_data)                          # :28-34
├─ dc = DiagnosticCollector()                 # :29
├─ for d in validate_hir_units(ctx.hir_units or []): dc.emit(d)   # :30-31
└─ if dc.has_errors: return PassResult.failure(dc, input_data)    # :32-33
   return PassResult.success(input_data, diagnostics=dc)          # :34
```

**无参数校验**：不带 `symbols`/`check_expr_types`，所以只跑结构检查（H001–H006），不跑 H007/H008。`produces` 为空 —— 它不写任何 ctx 字段。

### 2.3 检查项（`src/hir/validation.py`）

`validate_hir_units`（`:27-81`）对每个 unit 调 `_validate_unit`（`:268-312`）：

| 码 | 条件 | 出处 |
|---|---|---|
| H001 | `FUNCTION` 且 `name` 为空 | `:276-277` |
| H002 | `is_stmt_func` 的 assignment target 不是 `HirArrayRef` | `:282-287` |
| H003 | `is_stmt_func` 的 `target.indices` 为空 | `:288-291` |
| H004 | `HirCrayPointerStmt` 的 pair 缺 `pointer_name` | `:294-299` |
| H005 | 同上，缺 `pointee_name` | `:300-302` |
| H006 | `hu.is_pure` 且 body 中有 `HirIoStmt` | `:305-310` |

失败即 `PassResult.failure`（`has_errors` 为真时）。注意：H002/H003 只有 `StatementFunctionPass`（index 5）跑过才可能触发 —— 但 `HIRValidationPass` 在 index 1 先跑，此时 `is_stmt_func` 还未被设置，所以这两条在**本 pass 里是死条件**（Phase 3 的 `HIRPreLoweringValidationPass` 会再跑一次，那时才有效）。

### 2.4 与 `HIRPreLoweringValidationPass` 的关系

`HIRPreLoweringValidationPass`（`src/passes/hir_validation.py:37-67`）**继承** `HIRValidationPass`，`name = "hir-pre-lowering-gate"`，但它在 **Phase 3 末尾**（`_PHASE3_PASSES` 的最后一项，`src/passes/pipeline_def.py:160`），**不属于 Phase 1**。它额外要求：

- `requires = {"hir_units", "global_symbols", "external_module_use", "module_rename_map"}`（`:51-52`）；
- 调 `validate_hir_units(...)` 时传 `symbols=ctx.global_symbols`、`external_module_use=ctx.external_module_use`、`check_expr_types=True`、`unit_params=collect_unit_param_decls(ctx.hir_units)`、`module_rename_map=ctx.module_rename_map`（`:56-63`），从而启用 **H007**（名字解析，`validation.py:149-211`）与 **H008**（表达式类型非 None，`validation.py:84-102`）。

本文件把它的**存在**点出，是因为 `HIRValidationPass` 的“加重版”在 Phase 3；Phase 1 的 index 1 只做结构校验。

---

## 3. `SymbolCollectorPass`（index 2）

### 3.1 元数据

| 项 | 值 | 出处 |
|---|---|---|
| 类 | `SymbolCollectorPass` | `src/passes/symbol_collector.py:65` |
| `name` | `"symbol-collect"` | `:80` |
| `requires` | `{"hir_units"}` | `:84` |
| `produces` | `{"global_symbols", "_cray_pointer_map"}` | `:85` |
| `optional` | `False` | 默认 |
| 实例状态 | `_symbols`、`_dc`、`_cray_pointer_map`、`_implicit_rules`，run 内新增 `_scope_keys`、`_unnamed_unit_count` | `:87-99`、`:112-113` |

### 3.2 符号表结构：`ScopedSymbolTable`（`src/symbol_table.py`）

- scope 0 = global（跨单元实体：SUBROUTINE/FUNCTION/ENTRY 名、COMMON 成员、EXTERNAL、intrinsics）；每个 program unit 一个 scope（`src/symbol_table.py:35-58`）。
- **scope key 是 `(file_id, unit_name_lower)`**，不是 name 单独（`:48`）。理由（注释）：LAPACK 有 14 个同名 `XERBLA`，name-keyed 会让他们共享一张表。
- `lookup()`（`:289-335`）innermost-first：unit scope → host-association 链（CONTAINS 子程序）→ global，且 **global 里排除“纯 COMMON 成员”**（`sym.is_common and not sym.is_procedure` 被跳过）。
- `lookup_current` / `lookup_global` / `lookup_in_unit` / `lookup_flat` 是受限查找（`:337-356`、`:254-272`）。
- dict 协议：`get` = `lookup`（`:383-396`）；`__setitem__` = `declare_current`（`:407-408`）；`items()/values()/keys()` 走 `_merged()` 扁平视图（`:425-432`）。
- 语义查询：`is_function`（仅 `is_procedure`，`:497-500`）、`is_procedure`（`is_procedure or is_external`，`:502-513`）、`is_dummy_param`（`:519-527`）。

### 3.3 `run()` 逐步流程（两阶段）

```
run(ctx, input_data)                              # :101-189
├─ self._symbols = ctx.global_symbols             # :106   ← 表就是 ctx 的那个对象，就地填
├─ self._cray_pointer_map = {}                    # :107
├─ self._scope_keys = {}; self._unnamed_unit_count = 0   # :112-113
│
├─ Phase 1: for hu in ctx.hir_units:              # :115-123
│     flags = TypeMappingFlags(int_width, real_width, name_suffix, compiler)  # :117-122
│     self._collect_from_hir_unit(hu, flags)      # :123
│
├─ Phase 2: for hu in ctx.hir_units: _annotate(hu)   # :178-179
│     _annotate 内部（:160-178）:
│        set_current_unit(_scope_name_for(hu), host_key=..., file_id=hu.file_id)
│        imported = _use_imported_local_names(hu, inherited)   # :130-158
│        _annotate_unit_usage(hu, imported)                     # :469-527
│        对 hu.contains 递归，host_key=unit_scope_key(hu)
│
├─ self._symbols.set_current_unit(None)           # :184  ← 收尾清 current unit
├─ ctx._cray_pointer_map = dict(self._cray_pointer_map)   # :187
└─ return PassResult.success(input_data, diagnostics=self._dc)   # :189
```

**为什么分两阶段**（代码注释，`:125-129`）：Phase 2 的 `_annotate_unit_usage` 需要看到**所有**单元的类型与过程名已登记，否则一个“名叫 X 的调用”会因 X 尚未注册而被误判为 implicit external。

### 3.4 符号表是怎么被填起来的（Phase 1 的 `_collect_from_hir_unit`）

`_collect_from_hir_unit`（`:398-468`）对每个 unit 依次：

1. **进入单元 scope**：若 `kind in {SUBROUTINE, FUNCTION, PROGRAM, MODULE, BLOCK_DATA}` → `enter_scope(_scope_name_for(hu), file_id=hu.file_id)`（`:416-424`）。`_scope_name_for`（`:371-396`）：有名单元用 `name.lower()`；无名单元（实践中只有无名 BLOCK DATA）用合成键 `_f2c_unnamed_unit_N`（下划线开头，不可能是合法 Fortran 标识符起始）。

2. **登记单元名/哑元/ENTRY**：`_register_unit_symbols`（`:276-281`）：
   - SUBROUTINE → `_register_subroutine_symbols`（`:193-230`）：单元名进 **global** scope，`HirSymbol(cpp_name=emit_abi_func_name(uname), is_procedure=True, is_elemental=...)`；若已存在则只置 `is_procedure=True`（并处理“COMMON 成员名 == 过程名”的合并：把 `is_array=False, dimensions=[]`，`:211-214`）。每个 param → **unit** scope 的 `is_dummy=True` 符号（若当前 scope 还没有该名，`:216-220`）。每个 ENTRY 名 → **global** `is_procedure=True`；ENTRY 的 param 同样进 unit scope。
   - FUNCTION 同构 → `_register_function_symbols`（`:232-274`）：额外带 `fortran_type=_cpp_type_name(hu.return_type)` 与 `cpp_type=hu.return_type`（`:234-243`）。

3. **收本单元 IMPLICIT 规则**：`_collect_implicit_rules`（`:283-289`）调共享遍历 `collect_implicit_rules(hu)`（`src/hir/implicit.py:54-80`），并**保留默认规则**：`self._implicit_rules = rules or default_implicit_rules()`（`:288-289`）——即使 `IMPLICIT NONE`，这里也只当作“声明了却没类型的名字的最后兜底”。

4. **预登记 EXTERNAL（global）**：`_pre_register_external_symbols`（`:291-299`）：body 里 `var_type=="EXTERNAL"` 的名字，若 global 还没有 → `declare_global(name, HirSymbol(name, cpp_name=name))`。

5. **扫 body 声明**：`_collect_declarations(hu.body, flags, dummy_names)`（`:644-659`）。它会**递归进构造体的 body**（`CONSTRUCT_BODY_ATTRS`），因为 BLOCK 的局部声明落在可执行体内。`dummy_names = {hp.name.lower() for hp in hu.params if hp.name and not hp.is_alternate_return}`（`:445-446`）。

   `_collect_hir_declaration`（`:661-716`）按 `var_type` 分派：

   | `var_type` | 行为 | 出处 |
   |---|---|---|
   | `PARAMETER` | **直接 return，不登记**（交给 Phase 4 的 `SaveParamPass`/`ParamCollectPass`） | `:675-676` |
   | `COMMON` | `_collect_common_members(stmt, stmt.common_name or "_BLANK_", flags)` | `:678-680` |
   | `EXTERNAL` | `_collect_external_decl(stmt, dummy_names)` | `:683-684` |
   | `PROCEDURE` | 只登记名字，`used_as_function=True`（类型留给 `TypeDeclPass`） | `:687-700` |
   | `SAVE` | `_collect_save_decl`（置 `is_save`） | `:702-703` |
   | `IMPLICIT`、`NAMELIST` | 逐个名 `_add_or_update_symbol` | `:706-711` |
   | 其他（常规类型） | `_collect_regular_decl(sym, flags, kind, length, attributes)` | `:713-716` |

6. **传播 EXTERNAL 到 unit scope**：`_collect_external_flags`（`:301-318`）：`var_type=="EXTERNAL"` 的名字，若当前 scope 有同名符号 → 置 `is_external=True`（这样 ABI 分类/参数解析无论声明顺序都能看到）。

7. **Cray pointer**：`_collect_cray_pointers`（`:320-369`）：`HirCrayPointerStmt` 的每个 pair：
   - pointer 名 → `HirSymbol(cpp_type=CppFundamentalType(int_type_name(8), 8))`（`:343-350`）；
   - `self._cray_pointer_map[(uname, pointee)] = pointer`（`:351-355`）；
   - pointee 名 → `is_array=True, dimensions=hdims`（`:356-369`）。

8. **递归 CONTAINS**：`set_host(unit_scope_key(child), unit_scope_key(hu))` —— 宿主记录两端都是**作用域键** `(file_id, unit_name)`；同名子程序的键相同而名字不唯一，用名字会把两个宿主混为一谈。

### 3.5 COMMON 的登记（`:529-640`）

`_collect_common_members`（`:529-538`）逐 member 调 `_collect_common_member`（`:540-564`）：

- 若有 unit-scope 的显式类型声明（如 `character*8 cc` 在 `common /g/ cc` 之前）→ 用它的 `cpp_type`/`fortran_type` 覆盖（`:551-560`）。
- `_common_member_type`（`:566-586`）解析类型：显式 `fortran_type` 且非 `("", "INTEGER", "REAL")` → `fortran_to_cpp_type`；否则用 `self._implicit_rules.get(vname[0], ("REAL",0))` 走隐式（`:575-585`）。
- `_register_common_global`（`:588-619`）：往 **global** scope 登记合并布局符号（`is_common=True, storage_class="COMMON", common_name=...`）。若同名已是 global procedure，则不覆盖其 `cpp_type`/`is_array`（保留过程身份）。
- `_register_common_current`（`:621-640`）：往 **unit** scope 登记该单元自己的 COMMON 视图（dims/type 可能与本单元声明一致）。

> **COMMON 的真实布局（字节偏移）不在这里算** —— 那是 `CommonLayoutPass`（Phase 2）的唯一职责（`:74-75`）。本 pass 只登记成员符号。

### 3.6 常规声明的登记（`_collect_regular_decl`，`:792-875`）

1. `ft = sym.fortran_type`（meta 声明为空串，`:801`）。
2. `cpp_type` 来源优先级：`TYPE(...)` → `CppNamedType`；否则 `sym.cpp_type`（ast_to_hir 已给）；否则 `fortran_to_cpp_type(from_decl(ft,kind,length))`；**都空则走 `_implicit_rules` 兜底**（`:813-821`）。
3. `existing = lookup_current(vname)`，没有则 `declare_current`（`:828-831`）。**声明永远落在当前 unit scope**，即便 global 已有同名。
4. 同步字段：`fortran_type`（`:832-835`）、`cpp_type`（`:836-841`）、`is_array`/`dimensions`（`:842-844`）、`init_value`（`:856-857`）。
5. `_apply_decl_attributes(existing, attributes)`（`:755-790`）：设置 `is_parameter/is_save/is_f90_pointer/is_f90_target/is_allocatable/is_private/is_public/is_external`。其中 `PARAMETER` attribute **在这里就置 `is_parameter`**（注释说明：曾只在 Phase 4 登记，导致 #15 维度渲染把 PARAMETER 数组当运行时类）。
6. `INTENT(...)` → `existing.intent`（`:859-863`）。
7. `_sync_common_layout(existing, vname)`（`:877-895`）：若是 COMMON 成员，把显式类型/数组性同步到 global 布局符号（除非 global 符号是 procedure）。

### 3.7 Phase 2：用法标注（`_annotate_unit_usage`，`:469-527`）

- `collect_func_calls(s, call_names, gs=self._symbols)`（`src/passes/hir_utils.py:316-321`）收调用名；对每个调用名，若当前 scope 无同名符号且 global 也不是它 → `declare_current(cname, HirSymbol(...))` 并 `used_as_function=True`（`:497-522`）。
  - 例外：`imported`（USE 导入的 local 名，`:130-158` 收集）**不 mint**（`:514-515`）；已在任何地方定义的名字也不 mint（`:506-507`）。
- `collect_hir_var_names(hu.body)`（`src/passes/hir_utils.py:210-224`）收变量名 → 若当前 scope 有同名 → `used_as_variable=True`（`:524-527`）。
- `_use_imported_local_names`（`:130-158`）从 `HirUseStmt.rename_pairs` 的 local 半提取（host association 沿 CONTAINS 下传）。

### 3.8 ctx 字段形态

| 字段 | 类型 / 形状 | 说明 |
|---|---|---|
| `ctx.global_symbols` | `ScopedSymbolTable`（存 `HirSymbol`） | **就地填充**，不是新建对象 |
| `ctx._cray_pointer_map` | `Dict[Tuple[str,str], str]`：`(unit_name_lower, pointee_name_lower) → pointer_name_lower` | `:351-355`；键含 unit 是为了同名 pointee 各自标注 |

### 3.9 边界与耦合

- **隐式规则介入前的状态**：本 pass 结束时，符号表里**每个已声明名字都有具体 `cpp_type`**（含由 `_implicit_rules` 兜底的 COMMON 成员与“声明了但没类型”的名字）。尚未处理的是**完全未声明**的名字与 FUNCTION 返回类型 —— 那是 `ImplicitResolverPass` 的活（§7）。
- 读 `ctx.name_suffix`（`:120`）与 `flags_for_file`（`:116`）。
- 被 `CrayPointerResolverPass` 依赖：后者 `requires` 里有 `_cray_pointer_map`。
- **不登记 PARAMETER 值**：`_collect_hir_declaration` 对 `var_type=="PARAMETER"` 直接 return（`:675-676`）。

---

## 4. `ModuleUsePass`（index 3）

### 4.1 元数据

| 项 | 值 | 出处 |
|---|---|---|
| 类 | `ModuleUsePass` | `src/passes/module_use_pass.py:66` |
| `name` | `"module-use"` | `:69` |
| `requires` | `{"hir_units", "global_symbols"}` | `:73` |
| `produces` | `{"module_vars","module_use_map","module_proc_map","module_rename_map","module_rename_owner","module_visibility","global_symbols","external_module_use","external_struct_defs","mixed_build"}` | `:74-78` |
| `optional` | `False` | 默认 |
| 类级 fallback | `_dc: DiagnosticCollector = DiagnosticCollector()`（`__init__` 每实例再建一个） | `:89-93` |

模块级常量：`MAX_NATIVE_INDEX_DEPTH = 8`、`MAX_NATIVE_INDEX_FILES = 20000`（`:51-52`）；`_MODULE_HEADER_RE = re.compile(r'^[ \t]*(?:SUB)?MODULE\b', re.IGNORECASE|re.MULTILINE)`（`:62-63`）。

### 4.2 `run()` 逐步流程

```
run(ctx, input_data)                                    # :95-278
├─ self._dc = DiagnosticCollector()
├─ ctx.mixed_build = not any(hu.kind == PROGRAM for hu in ctx.hir_units)     # :103-104
│
├─ Phase 1: (module_vars, module_visibility) = _collect_module_vars(ctx.hir_units, ctx)
│              ctx.module_visibility = module_visibility                      # :107-108
│
├─ Phase 2 初始化（:111-144）:
│     module_use_map, module_rename_map, external_module_use, rename_owner = {}
│     converted_modules = {hu.name.lower() for hu in MODULE}                  # :126-127
│     module_file_map  = {name_lower: file_id}                                # :133-134
│     (external_module_vars, external_structs, external_module_procs)
│          = _collect_external_module_vars(ctx, converted_modules)           # :137-138
│     converted_exports = _build_converted_module_exports(...)                # :143-144
│
├─ for hu in h_units: _scan_hir_use(hu, ...)                                  # :146-151
│
├─ 写 ctx: module_vars / module_use_map / module_rename_map /
│          module_rename_owner / external_module_use                          # :153-157
├─ ctx.external_struct_defs = _collect_external_struct_defs(...)              # :161-162
│
├─ Phase 2 第 3 部分: 把 module 变量符号装进 using unit 的 scope            # :177-255
├─ Phase 3.1: cycles = _detect_use_cycles(h_units); 每个 cycle 记 W040         # :261-265
├─ Phase 3.2: module_proc_map = _build_module_proc_map(h_units)
│                 module_proc_map.update(external_module_procs)
│                 ctx.module_proc_map = module_proc_map                        # :274-276
└─ return PassResult.success(input_data, diagnostics=self._dc)                # :278
```

### 4.3 Phase 1：module 变量收集（`_collect_module_vars`，`:280-316`）

对每个 `HirUnitKind.MODULE`：

- 从 `hu.private_default`、`hu.public_names`、`hu.private_names` 拿可见性规则（`:293-297`）。
- 扫 body 里的 `HirDeclaration`，每个 `sym` → `_record_module_var`（`:340-413`）。
- `module_visibility[mname] = visibility`（`:307-308`）；`module_vars[mname] = info_list`（`:309-310`）。
- module 名本身也登记进 `ctx.global_symbols`（`HirSymbol(name=mname)`，`:311-315`）。

`_var_visibility`（`:318-338`，`@staticmethod`）是可见性**唯一权威**：declaration 上的 PRIVATE/PUBLIC attribute 先胜，其次显式 `private ::` / `public ::` 名单，最后模块默认。

`_record_module_var`（`:340-413`）产出的每个 `info` 是 dict：

```python
{"name": vname, "cpp_type": cpp_type, "is_parameter": is_param, "init_value": sym.init_value}
```
（`:401-406`）。`cpp_type` 可被 deferred-shape（`dim_expr == ':'`）包成 `CppArrayType(is_assumed_shape=True)`（`:382-399`）。若 global 无同名 → `gs.declare_global(vname, sym)`（`:408-411`）。

### 4.4 Phase 2：USE 扫描（`_scan_hir_use`，`:428-626`）

对每个 `HirUseStmt`（含 CONTAINS 递归）：

- intrinsic module（`module_name.upper() in INTRINSIC_MODULE_NAMES`）→ `continue`（`:470-471`，它们的实体由 intrinsic 表在 lowering 解析，无需记录，也**不得**落入 external 告警路径）。
- `imported, rename_updates = _use_imported_names(stmt, mod_vars, visibility, rename_owner)`（`:474-475`）；`rename_updates` 累进 `module_rename_map[key]`（`:476-479`）；`imported` 去重后进 `module_use_map[key]`（`:481-486`）。
- 之后分三种情形（`:491-618`）：

  | 情形 | 条件 | 动作 |
  |---|---|---|
  | external module | `module_name not in converted_modules` | 有 `ext_vars` → `_record_external_module_imports`；否则若 `stmt.rename_pairs` 非空 → `W041` 警告（`:492-504`） |
  | converted 但跨文件 | `module_file_map.get(module_name) != hu.file_id` | 从 `converted_exports[module_name]` 取导出，PARAMETER 折成字面量（`:533-579`） |
  | converted 同文件 | else | 记录 `external_module_use`（**跳过 PARAMETER**，同文件 PARAMETER 走 file-scope static 裸名，`:603-618`） |

`_use_imports_name`（`:1755-1770`，`@staticmethod`）：有 `only_flag` 时只认 `rename_pairs` 的 original 名；否则全部公开名。

`_use_imported_names`（`:1831-1894`）：有 ONLY + rename_pairs → 逐个匹配；否则全导入 + 叠加 rename。同时把 `(local, original) → module` 记进 `rename_owner`（identity 对 `local==original` 跳过，`:1854-1856`）。

### 4.5 external（native）module 的解析（`:689-1601`）

这是本 pass 最重的部分：定义了但**未转换**的 module 需要从其源码文件读声明。流程：

- `_collect_external_module_vars`（`:689-881`）：收集所有 USE 到的 module 名，减去 converted；用两级目录（`unit_dirs`，再 `unit_dirs` 的 parent，`:759`）建 native index：
  - `_index_native_sources`（`:1200-1325`）：os.walk，深度上限 8 / 文件上限 20000，先用 `_MODULE_HEADER_RE` 文本门（一次 lex/parse 的成本远高于一次 regex），再 `FortranLexer`+`FortranParser` 解析；把 `module_name → path`（首个定义者胜）记进 `module_sources`；超限记 `W044`（`:1307-1325`），解析失败记 `W043`（`:1288-1291`）。
  - `_closure_sources`（`:1326-1375`）：从 seeds 出发沿 USE 求闭包（正确性要求，不是优化：把无关 module 一起 lower 会让它们的同名变量在共享 global scope 里碰撞）。
  - `_build_indexed`（`:1377-1383`）→ `_derive_native_modules`（`:1431-1601`）：建一个**子 `PassContext`**（继承本 session 的 `int_width/real_width/fortran_compiler/name_suffix/fno_automatic`，并置 `sub.mixed_build = True`），调用 `FortranASTToHIRPass().run(sub, ...)`，再依次跑 `KindResolutionPass / CharLenResolutionPass / TypeDeclPass`（`:1492-1503`，任一抛异常 → `W048` 并**放弃整个上下文**返回 `{}`，即“退化为无类型信息”而非“静默给默认宽度”）。
  - `_resolve`（`:791-873`）递归解析每个 module 的导出集：own declarations + 沿 USE 重导出（每个变量带 `owner`），做 PRIVATE 过滤；`_resolve_char_lengths`（`:883-948`）与 `_resolve_module_var_kinds`（`:991-1058`）把跨文件的 CHARACTER 长度与 kind selector 折出来。
- `_scan_module_file`（`:1603-1642`）：单个未走到 index 的文件走**同一套** Path A 派生（lex+parse → ast_to_hir → collect+resolvers），保证两条路径给同样的事实；读失败记 `W042`、解析失败记 `W043`。

### 4.6 `converted_exports`（`_build_converted_module_exports`，`:1644-1753`）

给**已转换**的 module 算“传递公开实体集”：own declarations + USE 重导出（每个带 `owner`）。递归用 `visiting` 防环（`:1666`、`:1672-1673`）。已转换 module 的 PARAMETER 用 `_hir_param_init_to_cpp`（`:1772-1799`，委托 `src/param_expr.resolve_hir_param_expr`）折成 C++ 字面量，并在 `param_values` 里按声明序累积以支持链式定义（`:1718-1744`）。

### 4.7 ctx 字段形态（本 pass 的产出）

| 字段 | 类型 / 形状 | 内容 | 出处 |
|---|---|---|---|
| `module_vars` | `Dict[str, List[Dict]]`：`module_lower → [{"name","cpp_type","is_parameter","init_value"}]` | 已转换 module 的顶层变量。`cpp_type: CppType`、`init_value: Optional[HirExpr]` | `:280-316`、`:401-406` |
| `module_use_map` | `Dict[Tuple[str,str], List[str]]`：`(file_id, unit_lower) → [local_name_lower]` | 每个 using 单元导入的 local 名 | `:481-486` |
| `module_rename_map` | `Dict[Tuple[str,str], Dict[str,str]]`：`(file_id, unit) → {local: original}` | USE 重命名映射 | `:476-479` |
| `module_rename_owner` | `Dict[Tuple[str,str], str]`：`(local_alias_lower, original_lower) → module_lower` | 别名来自哪个 module（当两个 module 导出同名 original 时唯一可判定） | `:1842-1856` |
| `module_visibility` | `Dict[str, Dict[str,str]]`：`module_lower → {name_lower: "public"\|"private"}` | 模块可见性 | `:307-308` |
| `module_proc_map` | `Dict[str, str]`：`proc_lower → module_lower` | 已转换 + external module 的过程 | `:274-276` |
| `external_module_use` | `Dict[Tuple[str,str], Dict[str, Dict]]`：`(file_id, unit) → {local → {"module","name","cpp_type","is_parameter","init_value","lit_type"}}` | USE 导入的、符号在**另一 TU**（external module 或跨文件已转换 module）的变量 | `:680-687` |
| `external_struct_defs` | `Dict[str, list]`：`file_id → [CppStructDef]` | using 单元必须在自己 `.h` 里重发的派生类型 struct body（嵌套成员先发） | `:1147-1198` |
| `mixed_build` | `bool` | 本次会话是否保留 native PROGRAM（`not any(PROGRAM)`） | `:103-104` |
| `global_symbols` | `ScopedSymbolTable` | 就地安装 module 名、module 变量符号（`:311-315`、`:408-411`、`:177-255`） | —— |

> 顶部 docstring（`:9-15`）只列了 `module_vars` / `module_use_map` / `module_rename_map` 三个，**少于代码实际产出的 10 个 `produces`** —— docstring 不完整，`produces`（`:74-78`）才是权威。

### 4.8 消费方

- `module_use_map`：`ImplicitResolverPass`（§7，`requires` 里有它）、`save_param_pass`（Phase 4）、`lower_to_cppir`。
- `module_vars`：`decl_resolution`、`kind_resolution`、`char_len_resolution`、`type_decl_pass`、`module_type_snapshots`、`lower_to_cppir`。
- `module_visibility`：`lower_to_cppir`。
- `module_proc_map`：`forward_decls`、`generic_interface_resolve`、`lower_to_cppir`、`src/lowering/expr_hir.py`。
- `external_module_use`：`src/lowering/{expr_hir,stmt_hir,unit_hir}.py`，以及 Phase 3 的 `HIRPreLoweringValidationPass`（作为 H007 的补充解析来源）。
- `external_struct_defs`：`cross_file`、`expr_type_resolution`、`lower_to_cppir`。
- `mixed_build`：`type_decl_pass`（struct 布局镜像编译器 ABI）、`emit_pass`（派生 `F2C_MIXED_BUILD` 宏）。
- `module_rename_map`：`src/hir/validation.py`（H007 接受 rename 别名）、`src/lowering/expr_hir.py`。

### 4.9 边界与错误路径（诊断码）

| 码 | 触发 | 出处 |
|---|---|---|
| `W040` | USE 依赖环 | `:261-265` |
| `W041` | USE external module，但其变量类型无法解析 | `:496-504` |
| `W042` | 读 external module 源文件失败 | `:1628-1631` |
| `W043` | 解析 module 源码失败（index 与单文件两处） | `:1288-1291`、`:1638-1641` |
| `W044` | native index 触到深度/文件上限 | `:1307-1325` |
| `W048` | native 派生链（Kind/CharLen/TypeDecl）失败 → 放弃整个上下文 | `:1496-1503` |
| `W050` | module 变量的 kind selector 无法解析（保持默认宽度） | `:1048-1053` |

`_detect_use_cycles`（`:1896-1944`）：模块名 → 它 USE 的模块图，DFS + active-stack 找 back edge。

### 4.10 耦合点

- **嵌套 pipeline**：`_derive_native_modules` 内部再跑 `FortranASTToHIRPass` + 三个 Phase 2 pass（`:1434-1437`、`:1473`、`:1492-1493`）。所以 Phase 1 的 pass 3 内部调用了 Phase 1 的 pass 0 与 Phase 2 的若干 pass。
- `ImplicitResolverPass.requires` 含 `module_use_map`，故 **pass 3 必须先于 pass 6**（拓扑序由 `_validate_deps` 检查）。
- 就地写 `global_symbols`（`produces` 里含它）。

---

## 5. `CrayPointerResolverPass`（index 4）

### 5.1 元数据

| 项 | 值 | 出处 |
|---|---|---|
| 类 | `CrayPointerResolverPass` | `src/passes/cray_pointer_resolver.py:22` |
| `name` | `"cray-pointer-resolver"` | `:29` |
| `requires` | `{"_cray_pointer_map", "global_symbols"}` | `:33` |
| `produces` | `{"global_symbols","cray_pointer_names","cray_pointee_names","cray_ptr_to_pointees"}` | `:34-35` |
| `optional` | `False` | 默认 |

### 5.2 算法（`run`，`:37-97`）

```
run(ctx, input_data)
├─ cray_map = ctx._cray_pointer_map
├─ if not cray_map: return PassResult.success(input_data)      # :39-40  ← 空图直接返回
├─ for (uname, pointee_name), ptr_name in cray_map.items():    # :47-59
│     gs.set_current_unit(uname or None)
│     sym = lookup_current(pointee) or lookup_global(pointee)   # :49-51
│     if sym: sym.is_cray_pointee = True
│             sym.cray_pointer_name = ptr_name.lower()
│             self._check_pointee(sym, pointee_name, uname)
│     ptr_sym = lookup_current(ptr) or lookup_global(ptr)       # :56-57
│     if ptr_sym: self._check_pointer(ptr_sym, ptr_name, uname)
├─ gs.set_current_unit(None)
├─ for sym in gs.values():                                      # :63-71
│     if sym.is_cray_pointee: storage_class = "CRAY_POINTEE"
│     elif sym.is_common:     storage_class = "COMMON"
│     elif sym.is_parameter:  storage_class = "PARAM"
│     elif not sym.storage_class: storage_class = "LOCAL"
├─ ctx.cray_pointer_names = {sym.cray_pointer_name for sym in gs.values()
│                            if sym.is_cray_pointee and sym.cray_pointer_name}    # :76-79
├─ ctx.cray_pointee_names = {name for name, sym in gs.items()
│                            if sym.is_cray_pointee and sym.cray_pointer_name}    # :86-89
├─ ctx.cray_ptr_to_pointees = {ptr_lower: {pointee_lower, ...}}                  # :90-95
└─ return PassResult.success(input_data, diagnostics=self._dc)
```

关键：**它不建新符号**，只把 pointee/pointer 关系写到已有的 `HirSymbol` 字段上（`is_cray_pointee`、`cray_pointer_name`），并把三组**预计算集合**写进 ctx，让 lowering 做 O(1) 查询而不是每次重扫。

### 5.3 语义检查（诊断）

| 码 | 条件 | 出处 |
|---|---|---|
| `W030` | pointer 是数组 | `:103-109` |
| `W031` | pointer 不是整型 | `:110-117` |
| `W032` | pointee 有 `init_value` 或 `init_value_str` | `:121-128` |
| `W033` | pointee 是 `is_allocatable` | `:129-134` |
| `W034` | pointee 是 `is_f90_target` | `:135-140` |

全部是 **warning**（不是 error），不产生 `PassResult.failure`。

### 5.4 ctx 字段形态

| 字段 | 类型 | 说明 |
|---|---|---|
| `cray_pointer_names` | `Set[str]` | 携带 pointee 的 pointer 变量名（lower） |
| `cray_pointee_names` | `Set[str]` | 项目范围 pointee 名（lower） |
| `cray_ptr_to_pointees` | `Dict[str, Set[str]]` | `pointer_lower → {pointee_lower}` |

消费方：`src/lowering/decl_hir.py`（三者）、`src/lowering/stmt_hir.py`（`cray_pointer_names`）。

### 5.5 注释 vs 代码

docstring 说“After this pass, lowering no longer needs `ctx._cray_pointer_map`”（`:10`）—— **注释云云（代码未证实）**：本 pass 确实读它并在之后不再需要，但“lowering 不再需要”这一句不在本文件代码里可证；`_cray_pointer_map` 仍留在 ctx 上。`ImplicitResolverPass` 的 `requires` 里仍有 `_cray_pointer_map`（`src/passes/implicit_resolver.py:50`），即它跑在再后面**仍会读**。

---

## 6. `StatementFunctionPass`（index 5）

### 6.1 元数据

| 项 | 值 | 出处 |
|---|---|---|
| 类 | `StatementFunctionPass` | `src/passes/stmt_func_detect.py:37` |
| `name` | `"stmt-func-detect"` | `:45` |
| `requires` | `{"hir_units", "global_symbols"}` | `:49` |
| `produces` | `{"hir_units", "global_symbols"}`（就地变异） | `:50` |
| `optional` | `False` | 默认 |

### 6.2 算法（`run`，`:52-79`）

```
run(ctx, input_data)
├─ for hu in ctx.hir_units:                                   # :58
│     gs.set_current_unit(hu.name.lower() or None, file_id=hu.file_id or "")   # :65-66
│     for s in hu.body:                                       # :68
│         if not self._is_stmt_func_assignment(s, gs): continue
│         name = s.target.name.lower()
│         if not name: continue
│         s.is_stmt_func = True                               # :74  ← 写 HIR 节点
│         stmt_func_names.add(name)
│         self._symbolize_stmt_func(s, name, gs)              # :76
├─ gs.set_current_unit(None)
└─ return PassResult.success(input_data)
```

注意：`stmt_func_names` 局部变量被收集但**未被使用**（`:56`、`:75`）—— 实际登记走 `_symbolize_stmt_func` 写符号表。

### 6.3 判定规则（`_is_stmt_func_assignment`，`:81-103`）

三条全满足才算语句函数：

1. `isinstance(s, HirAssignment)`（`:88-89`）；
2. `target` 是 `HirArrayRef` 且 `name` 非空（`:90-95`）；
3. `sym = gs.get(name)`，若存在且 `is_array` → **不是**语句函数（`:97-99`）（已知数组的赋值是数组赋值）；
4. `target.indices` 非空，且**全部**是 `HirVariable`（哑元） (`:100-103`)。

（docstring 里说“不需要名字未声明” —— 语句函数的返回类型可以提前用 `real*8 f` 声明，代码也确实不检查“未声明”。）

### 6.4 符号登记（`_symbolize_stmt_func`，`:105-129`）

在**当前 unit scope**（不是 global）：
- 若 `lookup_current(name)` 为空 → `HirSymbol(name, cpp_name=name, is_stmt_func=True, stmt_func_params=dummy_names)` 并 `declare_current`；
- 否则置该符号的 `is_stmt_func=True` 与 `stmt_func_params`。

`dummy_names = [i.name.lower() for i in target.indices if isinstance(i, HirVariable) and i.name]`（`:120-121`）。

注释（`:106-112`）说明：**必须是 unit-scope**，不能盖 global —— 同名 EXTERNAL/ENTRY/过程在别的单元会被错分类。

### 6.5 为什么必须在 `ImplicitResolverPass`（index 6）之前

这是代码层的硬约束，不只是注释：

`StatementFunctionPass` 写 `HirAssignment.is_stmt_func`（`:74`）。而 `ImplicitResolverPass._collect_defined_procs`（`src/passes/implicit_resolver.py:342-370`）**读这个标志**：

```python
for stmt in (getattr(hu, 'body', None) or []):
    if not (isinstance(stmt, HirAssignment) and getattr(stmt, 'is_stmt_func', False)):
        continue
    _target = getattr(stmt, 'target', None)
    _n = getattr(_target, 'name', '')
    if isinstance(_n, str) and _n:
        procs.add(_n.lower())
```

`_type_undeclared_vars` 又用 `_defined_procs` 跳过这些名字（`src/passes/implicit_resolver.py:387-393`），从而**不为语句函数名 mint 隐式变量**。顺序反了 → 一个“定义但从不调用”的语句函数会被 mint 成变量（`f2c_i4 and_ = {0};`），与 emitter 的 `auto and_ = [&](...)` lambda **重复定义**（pipeline_def.py:99-108 的长注释记录了 `'redefinition of and_'`）。

另一条代码级依赖：`_is_stmt_func_assignment` 用 `gs.get(name)` 判 `is_array`（`:97-98`），而 `is_array` 在 `SymbolCollectorPass`（index 2）已填好 —— 故 pass 5 的 `requires` 含 `global_symbols`。

> `produces` 同时含 `hir_units` 与 `global_symbols`，是因为它**就地变异**了 HIR 节点与符号表（AGENTS.md 的 `produces` 语义：in-place mutation IS writing）。

---

## 7. `ImplicitResolverPass`（index 6）

### 7.1 元数据

| 项 | 值 | 出处 |
|---|---|---|
| 类 | `ImplicitResolverPass` | `src/passes/implicit_resolver.py:40` |
| `name` | `"implicit-resolver"` | `:46` |
| `requires` | `{"global_symbols", "hir_units", "_cray_pointer_map", "module_use_map"}` | `:50-51` |
| `produces` | `{"implicit_types", "global_symbols"}` | `:52` |
| `optional` | `False` | 默认 |

### 7.2 隐式类型首字母规则的**代码实现**

规则的单一权威在 `src/hir/implicit.py`：

- `_DEFAULT_IMPLICIT`（`:40-46`）：对 `a`..`z`，`if _letter in 'ijklmn' → ("INTEGER", 0) else ("REAL", 0)`。
- `default_implicit_rules()`（`:49-51`）：返回它的副本。
- `collect_implicit_rules(hu)`（`:54-80`）：从默认开始，遍历 body 里的 `HirDeclaration`；若 `var_type == "IMPLICIT"`：
  - `implicit_rules` 为空（`len==0`）→ `is_implicit_none=True; rules = {}`（`:75-77`）；
  - 非空 dict → `rules.update({k: _rule(v) for k,v in ir.items()})`（`:78-79`）。
  - 返回 `(rules, is_implicit_none)`。

本 pass 里首字母规则的**使用点**：

| 位置 | 代码 | 出处 |
|---|---|---|
| 未声明变量 | `first_letter = vname[0] if vname else 'i'; fort_type = rules.get(first_letter, ("REAL", 0))` | `:412-414` |
| 未声明哑元 | `_first = _pname[0] if _pname else 'i'; _ft = rules.get(_first, ("REAL", 0))` | `:438-441` |
| 函数调用目标 | `first_letter = fname[0] if fname else 'i'; ...` | `:448-451` |
| FUNCTION 返回类型 | `type_name = hu.result_name or hu.name; first = type_name[0].lower(); fort_type = rules.get(first, ("REAL", 0))` | `:217-219` |

`(type, kind)` → `CppType` 全部委托 `_fort_str_to_cpp`（`:772-785`，调 `src/type_mapping.fortran_rule_to_cpp_type`）。

> 空名一律取 `'i'` → INTEGER，与 `src/hir/implicit.py:90-91` 的 `default_implicit_base` 一致。

### 7.3 `run()` 逐步流程（`:57-103`）

```
run(ctx, input_data)
├─ cray_ptr_names = _collect_cray_ptr_names(ctx)                 # :59、:105-118
│      = ctx._cray_pointer_map 的 values ∪ ctx.global_symbols 里带 cray_pointer_name 的
├─ 初始化 result 三张表: implicit_types / func_call_types / external_names_by_unit
├─ use_imported = {key: set(names) for key, names in ctx.module_use_map.items()}   # :75-77
├─ for hu in h_units:                                             # :78-88
│     flags = TypeMappingFlags(...从 flags_for_file...)
│     _resolve_hir_unit(hu, implicit_types, func_call_types, flags,
│                       cray_ptr_names, external_names_by_unit, use_imported)
├─ ctx.implicit_types = implicit_types                            # :90
├─ _write_implicit_types(gs, implicit_types, external_names_by_unit)   # :94
├─ _write_func_call_types(gs, func_call_types)                    # :97
├─ gs.set_current_unit(None)                                      # :98
├─ _resolve_function_return_types(h_units, ctx)                   # :101
└─ return PassResult.success(input_data, diagnostics=self._dc)
```

### 7.4 单单元解析（`_resolve_hir_unit`，`:223-301`）

1. `rules, is_implicit_none = collect_implicit_rules(hu)`（`:240`）。
2. **IMPLICIT NONE 分支**（`:242-265`）：`result[key] = {}`、`func_result[key] = {}`、`external_result[key] = set()`；把 `_collect_declared_names(hu)` + USE imports 作为 `host_declared` 传给 CONTAINS 子程序（`:258-264`），然后 return。**本单元不 mint 任何隐式变量**。
3. 否则：`declared, unit_external = _collect_declared_names(hu)`（`:267`，`:309-339`）。
   - `declared` = 所有 params（非 alt-return）+ 单元名（可作返回变量）+ 所有声明变量名（COMMON 成员也算 declared）+ USE 导入名 + `host_declared`（host association，`:272-279`）。
   - **EXTERNAL 名不计入 `declared`**，而进 `unit_external`（`:322-326`）。
4. 收变量引用：`_collect_var_refs_from_body(hu.body, all_refs, func_call_names, first_locs)`（`:284-285`，`:467-508`）。
5. `unit_types = _type_undeclared_vars(...)`（`:287-290`，`:372-428`）。
6. `_type_implicit_params(hu, unit_types, rules, flags)`（`:291`，`:430-441`）：对每个 param，若不在 `unit_types` → 按首字母补。
7. `func_types = _type_func_call_names(func_call_names, rules, flags)`（`:292`，`:443-452`）。
8. 写 `result[key] / func_result[key] / external_result[key]`；递归 CONTAINS（`:298-301`）。

### 7.5 未声明变量的类型判定（`_type_undeclared_vars`，`:372-428`）

对 `sorted(all_refs)` 每个 `vname`，**跳过**条件依次：

| 跳过条件 | 出处 | 原因 |
|---|---|---|
| `vname in declared` | `:385` | 已声明 |
| `vname in func_call_names` | `:385` | 是函数名 |
| `vname in _defined_procs` | `:387-393` | **本单元定义了该过程**（语句函数 / CONTAINS），mint 会遮蔽定义 |
| `vname in unit_external` | `:394-400` | 本单元 EXTERNAL 声明，是过程 |
| `intrinsic_module_entity(vname)` | `:401-407` | intrinsic module 实体（`C_INT` 等），是常量/kind selector |
| `vname in cray_ptr_names` | `:408-411` | Cray pointer 恒为 `INTEGER*8` |

否则：`first_letter` → `rules.get(...)` → `unit_types[vname] = _fort_str_to_cpp(...)`，并发 `W001`（Implicitly typed variable）警告（`:421-427`）。

`_defined_procs = unit_defined_procs or set()`（`:382`），来自 `_collect_defined_procs`（§6.5）—— 这就是与 pass 5 的代码级耦合点。

### 7.6 引用收集（`_collect_var_refs_from_body`，`:467-508`）

按语句类型分派，**并用类键权威 `hir_expr_positions` 兜底**：

- 复合语句（`HirDoLoop`/`HirIf`/`HirArithmeticIf`/`HirSelectCase`/`HirWhere`/`HirForall`）→ `_collect_compound_refs`（`:586-605`）；
- `HirEquivStmt` → `_collect_equiv_member_refs`（`:661-678`）；
- `HirIoStmt` → `_collect_io_specifier_refs`（`:680-705`，迭代 `INQUIRE_RESULT_VARS` 权威）；
- `HirDeclaration` → **只**走 `_collect_decl_type_spec_refs`（`:510-530`，只收 `length_inquiry`，**不**走 `length_expr`/`kind_name`，因为那些是 kind selector 不是变量）；
- 其他 → `_collect_stmt_leaf_refs`（`:532-584`），最后对 `hir_expr_positions(stmt)` 的每个子表达式递归。

`_collect_from_expr`（`:707-769`）关键区分：**只有 `HirVariable`/`HirArrayRef`/`HirSubstringRef` 的 `name` 是变量引用**；`HirFunctionCall` 且非 intrinsic → 记进 `result` 与 `func_names`（`:731-757`）。注释记录了“按名过滤 intrinsic 名单”与“按名豁免”是同一个错误（`:739-754`）——判别依据是“本单元是否定义了该过程”，即 `_defined_procs`。

### 7.7 写回符号表（`:120-186`）

- `_write_implicit_types`（`:120-129`）：`set_current_unit(uname, file_id)`，逐名 `_write_unit_implicit_var`（`:131-163`）：
  - 若 `lookup_current(vname)` 存在且 `cpp_type is None` → 补类型；存在就不动。
  - 若 `lookup_global(vname)` 存在且非 COMMON 且非过程 → 补 global 的 `cpp_type`（不 mint 局部遮蔽，`:149-154`）。
  - 若 `vname in unit_external` → 不 mint（`:159-160`）。
  - 否则 `HirSymbol(name, cpp_name=safe_ident(vname), cpp_type, used_as_variable=True)` 写进**当前 unit scope**（`gs[vname] = sym`，`:161-163`）。
- `_write_func_call_types`（`:165-185`）：函数调用目标的隐式返回类型；`is_function` 的跳过；否则写/补 `sym.cpp_type`。供 `ForwardDeclPass` 读。

### 7.8 FUNCTION 返回类型补全（`_resolve_function_return_types`，`:187-221`）

对每个 FUNCTION 且 `return_type is None` 的 unit：`collect_implicit_rules(hu)` → `type_name = hu.result_name or hu.name` → 首字母 → `_fort_str_to_cpp`，写回 `hu.return_type`。

> RESULT 子句语义（F2008 12.6.2.2）：类型跟 RESULT 变量名，不跟函数名（`:213-217`）。

### 7.9 ctx 字段形态

| 字段 | 类型 | 说明 |
|---|---|---|
| `ctx.implicit_types` | `Dict[Tuple[str,str], Dict[str, CppType]]`：`(file_id, unit_lower) → {var_lower: CppType}` | 本单元**隐式**类型的变量。`produces` 声明为 `implicit_types` |

（`func_call_types` / `external_names_by_unit` 是内部临时表，**不写进 ctx**；它们的效果落在 `global_symbols` 上。）

消费方：`src/lowering/entry_hir.py`、`src/lowering/stmt_hir.py`、`src/steps/step6_transpile.py`。

### 7.10 边界 / 顺序 / 耦合

- `requires` 含 `module_use_map` ⇒ pass 3 必须先跑。
- `requires` 含 `_cray_pointer_map` ⇒ pass 2 必须先跑（且 pass 4 已消费过它）。
- 依赖 pass 5 的 `is_stmt_func`（§6.5）。
- 只发 `W001` 警告，从不 `PassResult.failure`。

---

## 8. `EntryExpanderPass`（index 7）

### 8.1 元数据

| 项 | 值 | 出处 |
|---|---|---|
| 类 | `EntryExpanderPass` | `src/passes/entry_expander.py:22` |
| `name` | `"entry-expander"` | `:34` |
| `requires` | `{"hir_units"}` | `:38` |
| `produces` | `{"entry_info"}` | `:39` |
| `optional` | `False` | 默认 |

### 8.2 算法（`run`，`:44-57`）

```
run(ctx, input_data)
├─ entry_info: Dict[tuple, List[dict]] = {}
├─ for hu in ctx.hir_units: self._scan_hir_unit(hu, entry_info)   # :48-49
├─ ctx.entry_info = entry_info                                    # :51
├─ if entry_info: _dc.note("N002", f"Found {total} ENTRY point(s) in {len(entry_info)} unit(s)")   # :52-55
└─ return PassResult.success(input_data, diagnostics=self._dc)    # :57
```

`_scan_hir_unit`（`:59-94`）：

- 只在 `hu.kind in (SUBROUTINE, FUNCTION)` 且 `hu.entries` 非空时记录（`:69-78`）；否则递归 `hu.contains`。
- key = `(hu.file_id, hu.name)`（`:80`，注意：unit 名**未 lowercased**）。
- 每个 entry → `{"name", "body_pos": entry.body_index, "params": [{"name", "type"}], "alt_returns": int}`（`:82-90`）。`type` 是 `"alt_return"`（若 `p.is_alternate_return`）否则 `"var"`；`alt_returns = sum(1 for p in entry.params if p.is_alternate_return)`。
- 递归 `hu.contains`（`:93-94`）。

### 8.3 ctx 字段形态

| 字段 | 类型 / 形状 | 出处 |
|---|---|---|
| `ctx.entry_info` | `Dict[Tuple[str,str], List[dict]]`：`(file_id, parent_unit_name) → [{"name": str, "body_pos": int, "params": [{"name": str, "type": "alt_return"\|"var"}], "alt_returns": int}]` | `:46`、`:84-90` |

消费方：`src/steps/step6_transpile.py`（以及 lowering 的 ENTRY 上下文）。

### 8.4 注释 vs 代码（**重要矛盾**）

模块 docstring 说：“This pass detects subroutines with ENTRY points and **splits them into multiple logical units** — one for the main entry and one for each ENTRY point.”（`:4-7`）

**注释云云（代码未证实）**：`run()` 与 `_scan_hir_unit()` 只是**读取** `hu.entries` 并写 `ctx.entry_info`（`:46`、`:51`、`:84-90`），**没有任何拆分/复制 `HirUnit` 的代码**。类名 `EntryExpanderPass` 与 docstring 的“expander/split”描述，与实际实现（一个 detection/annotation pass）不符。真正的 ENTRY 展开/mangling 发生在 lowering。

---

## 9. 顺序约束与耦合总表

### 9.1 硬顺序约束（代码级）

| 约束 | 机制（代码） | 出处 |
|---|---|---|
| pass 0 → 其余全部 | pass 0 写 `ctx.hir_units`，其余 pass 的 `requires` 都含它 | `pipeline_def.py:93-111`；各 pass 元数据 |
| pass 3 → pass 6 | `ImplicitResolverPass.requires` 含 `module_use_map`（pass 3 的 `produces`） | `implicit_resolver.py:50-51`；`module_use_pass.py:74` |
| pass 2 → pass 4 | `CrayPointerResolverPass.requires` 含 `_cray_pointer_map`（pass 2 的 `produces`） | `cray_pointer_resolver.py:33`；`symbol_collector.py:85` |
| pass 2 → pass 5 | pass 5 用 `gs.get(name).is_array` 判定语句函数 | `stmt_func_detect.py:97-98` |
| **pass 5 → pass 6** | pass 6 的 `_collect_defined_procs` 读 `HirAssignment.is_stmt_func`（pass 5 写） | `pipeline_def.py:99-108`；`stmt_func_detect.py:74`；`implicit_resolver.py:342-370` |

`PassPipeline._validate_deps`（`src/passes/infrastructure.py:633-667`）会在跑之前检查这五条（拓扑序检查 `:651-665`）。

### 9.2 Phase 1 全部 ctx 产出（形状汇总）

| pass | 字段 | 类型 / 形状 |
|---|---|---|
| 0 | `hir_units` | `List[HirUnit]` |
| 1 | —— | （无） |
| 2 | `global_symbols` | `ScopedSymbolTable`（就地填） |
| 2 | `_cray_pointer_map` | `Dict[Tuple[str,str], str]` = `(unit_lower, pointee_lower) → pointer_lower` |
| 3 | `module_vars` | `Dict[str, List[Dict]]` |
| 3 | `module_use_map` | `Dict[Tuple[str,str], List[str]]` |
| 3 | `module_proc_map` | `Dict[str, str]` |
| 3 | `module_rename_map` | `Dict[Tuple[str,str], Dict[str,str]]` |
| 3 | `module_rename_owner` | `Dict[Tuple[str,str], str]` |
| 3 | `module_visibility` | `Dict[str, Dict[str,str]]` |
| 3 | `external_module_use` | `Dict[Tuple[str,str], Dict[str, Dict]]` |
| 3 | `external_struct_defs` | `Dict[str, list]`（file_id → `[CppStructDef]`） |
| 3 | `mixed_build` | `bool` |
| 3 | `global_symbols` | （就地） |
| 4 | `cray_pointer_names` / `cray_pointee_names` | `Set[str]` |
| 4 | `cray_ptr_to_pointees` | `Dict[str, Set[str]]` |
| 4 | `global_symbols` | （就地） |
| 5 | `hir_units` / `global_symbols` | （就地变异 `is_stmt_func`） |
| 6 | `implicit_types` | `Dict[Tuple[str,str], Dict[str, CppType]]` |
| 6 | `global_symbols` | （就地） |
| 7 | `entry_info` | `Dict[Tuple[str,str], List[dict]]` |

### 9.3 跨 Phase 耦合点

- **Phase 2/3 读 Phase 1 产出**：`hir_units`（全 Phase 2/3）、`global_symbols`（多处）、`module_*` / `external_module_use`（`KindResolutionPass`、`CharLenResolutionPass`、`TypeDeclPass`、`CrossFileMapPass` 等）、`implicit_types`、`entry_info`、`cray_*`。
- **Phase 3 的 `HIRPreLoweringValidationPass`** 是 `HIRValidationPass` 的加重版（§2.4），它要求 `global_symbols` / `external_module_use` / `module_rename_map` 均已就绪 —— 这些正是 Phase 1 的 pass 2/3 产出的。
- **pass 0 被 pass 3 内部复用**：`module_use_pass._derive_native_modules` 直接 `FortranASTToHIRPass().run(sub, ...)`（`:1473`）。

---

## 10. 不确定 / 待确认

| 项 | 状态 |
|---|---|
| `EntryExpanderPass` 的“拆分为多个逻辑单元” | **注释与代码矛盾**：docstring 声称拆分（`entry_expander.py:4-7`），代码只写 `entry_info`（`:44-57`、`:59-94`）。实际拆分在 lowering。**已按代码事实记录**。 |
| `CrayPointerResolverPass` “lowering 不再需要 `_cray_pointer_map`” | **注释云云（代码未证实）**：`implicit_resolver.py:50` 的 `requires` 仍含它。 |
| `module_use_pass.py` 顶部 docstring 只列 3 个产出 | docstring 不完整；`produces`（`:74-78`）列 10 个，代码写 10 个。 |
| `HIRValidationPass` 的 H002/H003 | 在 index 1 时 `is_stmt_func` 尚未设置（pass 5 才设），故这两条在本 pass 里是**死条件**；有效执行在 Phase 3 的 pre-lowering gate。 |
| `StatementFunctionPass.stmt_func_names` | 局部变量收集后**未被使用**（`:56`、`:75`）—— 是否应为 dead code，**待确认**（不排除预留给未来消费）。 |
| `pass 5` 类名 vs 文件名 | 类名 `StatementFunctionPass`（`stmt_func_detect.py:37`）与 pass `name = "stmt-func-detect"`（`:45`）不一致于文件名 `stmt_func_detect.py`；文档统一用类名 + `name`。 |
| HIR 的 source 位置字段名 | 代码用 `source_loc`（`nodes.py:184`、`:974`），类型 `SourceLocation`；AGENTS.md 的 “SourceSpan” 是概念名。 |
| `ctx.hir_units` 里 unit 名的 case | ast_to_hir 保留原样（`unit.get("name","")`，`:529`），SymbolCollector 等消费处自行 `.lower()`；`entry_info` 的 key 用 `hu.name`（**未 lower**，`entry_expander.py:80`）。跨 pass 键的一致性由各自消费者保证。 |
