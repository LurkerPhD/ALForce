# Phase 2 — 跨单元分析（Cross-unit analysis，15 个 pass）

> 本文是 **Phase 2 的逐行级开发设计文档**。读者被假定完全不了解本项目。
>
> **事实来源纪律**：本文所有结论只依据代码本身。每条论断都附 `相对路径:行号`。
> docstring / 注释只用于**定位**，不作为事实依据；凡只能靠注释支撑的结论一律标注
> 「注释云云，代码未证实」。凡代码行为不能确定处标注 `待确认`。
>
> 权威顺序：以 `src/passes/pipeline_def.py` 的 `_PHASE2_PASSES` **顺序**为准；
> `docs/reference/passes.md` 的表格用于加速定位，但**事实以代码为准**。

---

## 0. 定位与阅读指引

### 0.1 Phase 2 在整条流水线中的位置

`src/passes/pipeline_def.py:185-186` 定义：

```
_PIPELINE_PASSES = _PHASE1_PASSES + _PHASE2_PASSES + _PHASE3_PASSES
                 + _PHASE4_PASSES + _PHASE5_PASSES + _PHASE6_PASSES
```

Phase 1（`src/passes/pipeline_def.py:88-113`）把 dict AST 桥接成 typed HIR：

| index | pass |
|---|---|
| 0 | `FortranASTToHIRPass` |
| 1 | `HIRValidationPass` |
| 2 | `SymbolCollectorPass` |
| 3 | `ModuleUsePass` |
| 4 | `CrayPointerResolverPass` |
| 5 | `StatementFunctionPass` |
| 6 | `ImplicitResolverPass` |
| 7 | `EntryExpanderPass` |

**关键不变式**：`PassPipeline.purge_ast_after_n_passes = 8`
（`src/passes/pipeline_def.py:85`，`src/passes/infrastructure.py:476-477`）。
`_maybe_purge_ast`（`src/passes/infrastructure.py:617-623`）在第 8 个 pass 跑完后
（`i == purge_ast_after_n_passes - 1`）把 `data` 置为 `None`。因此 **Phase 2 的任何
pass 都不可能读到 `input_data`**——它只从 `ctx` 读 HIR。这正是
`test_only_ast_to_hir_reads_input_data()` 所强制的
（`AGENTS.md` Phase 1 invariant）。

### 0.2 Phase 2 的 15 个 pass（权威顺序）

`src/passes/pipeline_def.py:114-130`：

| 序号 (本文件) | index | 类 | `name` | 文件 |
|:--:|:--:|---|---|---|
| 1 | 8 | `KindResolutionPass` | `kind-resolution` | `src/passes/kind_resolution.py` |
| 2 | 9 | `CharLenResolutionPass` | `char-len-resolution` | `src/passes/char_len_resolution.py` |
| 3 | 10 | `CommonLayoutPass` | `common-layout` | `src/passes/common_layout.py` |
| 4 | 11 | `EquivAnalyzerPass` | `equiv-analyzer` | `src/passes/equiv_analyzer.py` |
| 5 | 12 | `CommonLoweringPass` | `common-lowering` | `src/passes/common_lowering.py` |
| 6 | 13 | `BlockDataPass` | `blockdata` | `src/passes/blockdata_pass.py` |
| 7 | 14 | `TypeDeclPass` | `type-decl` | `src/passes/type_decl_pass.py` |
| 8 | 15 | `DeclResolutionPass` | `decl-resolution` | `src/passes/decl_resolution.py` |
| 9 | 16 | `ParamTypeResolutionPass` | `param-type-resolution` | `src/passes/param_resolution.py` |
| 10 | 17 | `FormatCollectorPass` | `format-collector` | `src/passes/format_collector.py` |
| 11 | 18 | `NamelistResolvePass` | `namelist-resolve` | `src/passes/namelist_resolve_pass.py` |
| 12 | 19 | `CrossFileMapPass` | `cross-file-map` | `src/passes/cross_file_map.py` |
| 13 | 20 | `CharLenPass` | `char-len` | `src/passes/char_len.py` |
| 14 | 21 | `ArrayResultPass` | `array-result` | `src/passes/array_result_pass.py` |
| 15 | 22 | `CalleeSignaturePass` | `callee-signature` | `src/passes/callee_signature_pass.py` |

> **矛盾点 M1**：`src/passes/pipeline_def.py:114` 的注释写
> `# ── Phase 2: Cross-unit analysis (16 passes) ──`，第 76-77 行的
> `create_full_pipeline()` docstring 写 `2: passes 8-23 = cross-unit analysis
> (16 passes)`；但 `_PHASE2_PASSES` 实际只有 **15 个元素**（index 8..22）。
> 同样 `_PHASE3_PASSES` 的注释把首个 Phase 3 pass 编为 24
> （`src/passes/pipeline_def.py:134`），而 `docs/reference/passes.md:37`
> 把同一个 `OperatorOverloadResolvePass` 编为 23。**两者相差一**。
> 结论：`pipeline_def.py` 的「16 passes / 8-23」系列注释是 stale 的，
> 代码事实是 **15 个 pass，index 8..22**；index 23 在编号上缺失。
> 本文按代码事实（15 个）书写。

### 0.3 执行契约（所有 pass 共用）

`Pass` 基类（`src/passes/infrastructure.py:394-434`）字段：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `name` | `str` | `""` | pass 标识，用于 `--pass-filter` / `stop_after` |
| `description` | `str` | `""` | 人类可读说明 |
| `input_type` | `Type` | `object` | 文档/校验用 |
| `output_type` | `Type` | `object` | 文档/校验用 |
| `requires` | `Set[str]` | `set()` | 本 pass **读**的 `ctx` 字段名 |
| `produces` | `Set[str]` | `set()` | 本 pass **写**的 `ctx` 字段名 |
| `optional` | `bool` | `False` | 依赖未满足时是否可跳过 |

**`optional` 的事实**：全仓库没有任何 pass 覆写 `optional`
（`grep -rn "^\s*optional\s*[:=]" src/passes/*.py` 只命中基类默认声明
`src/passes/infrastructure.py:407` 与注释）。因此 **Phase 2 的 15 个 pass
全部 `optional = False`**。

**依赖门**（`PassPipeline._dependency_gate`，`src/passes/infrastructure.py:594-617`）：

```
unmet = p.requires - self._produced
if not unmet:            return True     # 放行
if p.optional:           skip (stderr)   # 本阶段不适用
if self.pass_filter:     WARN + run      # 调试模式（LLVM opt 风格）
raise PassDependencyError(...)           # 生产路径：硬失败
```

即：未满足的 `requires` 在正常模式下是**致命错误**，不是 warning。
`_produced` 初始为 `{"parse_result"}`（`src/passes/infrastructure.py:529`），
每跑完一个 pass 把它的 `produces` 并入。

**`produces` 语义**：赋值（`ctx.X = ...`）**和**就地修改
（`ctx.X[k] = v` / `ctx.X.attr = v`）都算写。`produces` 不含 `produces` 自身
不写的字段（`AGENTS.md` 「produces semantics」）。

`run()` 返回 `PassResult`（`src/passes/infrastructure.py:123-144`）：
`PassResult.success(output, diagnostics=dc)` 或
`PassResult.failure(dc, partial_output=...)`。**Phase 2 的 15 个 pass 全部只
返回 `success`**——它们不自己判失败，错误通过 `DiagnosticCollector` 上报
（`CommonLayoutPass` 的 W005、`TypeDeclPass` 的 `E_CODEGEN_TYPE`、
`CalleeSignaturePass` 的 C001/C002）。

### 0.4 `PassContext` 中 Phase 2 相关字段的声明（权威默认值）

来源：`src/passes/infrastructure.py:161-315`。

| 字段 | 声明类型 | 默认 | 声明行 |
|---|---|---|---|
| `int_width` | `int` | `4` | 173 |
| `real_width` | `int` | `8` | 174 |
| `fortran_compiler` | `str` | `"gfortran"` | 175 |
| `file_flags` | `Dict[str, FileCompileFlags]` | `{}` | 182 |
| `mixed_build` | `bool` | `False` | 192 |
| `tree_roots` | `List[str]` | `[]` | 202 |
| `global_symbols` | `ScopedSymbolTable` | 新实例 | 205 |
| `hir_units` | `List[Any]`（= `List[HirUnit]`） | `[]` | 208 |
| `implicit_types` | `Dict[tuple, Dict[str, Any]]` | `{}` | 211（Phase 1 `ImplicitResolverPass` 产出） |
| `common_layouts` | `Dict[str, Dict]` | `{}` | 212 |
| `common_blocks_ir` | `List[Any]`（=`List[CppCommonBlock]`） | `[]` | 213 |
| `file_common_blocks` | `Dict[str, list]` | `{}` | 217 |
| `equiv_groups` | `Dict[tuple, list]` | `{}` | 218 |
| `blockdata_inits` | `List[dict]` | `[]` | 219 |
| `type_decls` | `Dict[tuple, Dict]` | `{}` | 220 |
| `struct_defs` | `Dict[str, list]` | `{}` | 221 |
| `interface_map` | `Dict[str, Any]` | `{}` | 222 |
| `bind_c_interface_names` | `Dict[str, str]` | `{}` | 223 |
| `bind_c_interface_params` | `Dict[str, list]` | `{}` | 224 |
| `format_labels` | `Dict[tuple, Dict[int, str]]` | `{}` | 234 |
| `assumed_char_params` | `Dict[str, list]` | `{}` | 235 |
| `assumed_char_returns` | `Set[str]` | `set()` | 236 |
| `array_result_functions` | `Set[str]` | `set()` | 237 |
| `array_result_shapes` | `Dict[str, "CppArrayType"]` | `{}` | 238 |
| `func_def_file` | `Dict[str, Set["DefSite"]]` | `{}` | 242 |
| `file_id_to_header` | `Dict[str, str]` | `{}` | 243 |
| `module_vars` | `Dict[str, Any]` | `{}` | 266（Phase 1 `ModuleUsePass` 产出） |
| `external_module_use` | `Dict[Tuple[str,str], Dict[str, Dict]]` | `{}` | 282（Phase 1） |
| `module_rename_map` | `Dict[Tuple[str,str], Dict[str,str]]` | `{}` | 274（Phase 1） |
| `callee_signatures` | `Dict[str, Any]` | `{}` | 286 |
| `entry_names` | `Set[str]` | `set()` | 287 |

> `PassContext` docstring 声称「All fields are explicitly declared — no dynamic
> `ctx.xxx = ...`」（`src/passes/infrastructure.py:168`）。但 `NamelistResolvePass`
> 只改 HIR、不写任何 ctx 字段（见 §3.11），这是符合该声明的。

### 0.5 本文反复引用的公共底层

**(a) `ScopedSymbolTable`**（`src/symbol_table.py:23`）
——「name→attribute」的唯一语义权威（`AGENTS.md` 规则 #8）。Phase 2 用到的 API：

| 方法 | 行 | 语义 |
|---|---|---|
| `set_current_unit(name, host_name=None, file_id="")` | 127 | 切换当前 unit 作用域；`name` 为 `None` 时清空。`file_id` 用于区分**同名不同文件**的 unit |
| `lookup(name)` | 289 | 当前 unit scope 优先，再 fallback；**会**解析到 unit-local 声明 |
| `lookup_current(name)` | 337 | 只看当前 unit scope |
| `lookup_global(name)` | 346 | 只看全局 scope |
| `get(name, default=None)` | 383 | 当前作用域取值（dict 风格） |
| `items()` | 431 | 合并去重视图（每个拼写只有一份） |
| `items_each_scope()` | 438 | 逐 scope 产出 `(unit_name, name, sym)`；同名在不同 unit 各出现一次 |
| `enter_scope(unit_name, file_id)` | 94 | 注册 scope，key=`(file_id, unit_name.lower())` |

`enter_scope` docstring（`src/symbol_table.py:100-110`）说明：**同名不同文件**
的 unit 各持有独立声明表；**同名同文件**的 unit 共享一个 dict（为 `CONTAINS`
同名子程序而设计）。

**(b) `DefSite`**（`src/passes/infrastructure.py:42-65`）：

| 字段 | 类型 | 默认 |
|---|---|---|
| `file_id` | `str` | — |
| `module_child` | `bool` | `False` |
| `owner_module` | `str` | `""` |

`frozen=True` dataclass，因此可放进 `Set`。

**(c) `CONSTRUCT_BODY_ATTRS`**（`src/hir/nodes.py:719-720`）：

```python
CONSTRUCT_BODY_ATTRS = ('body', 'then_body', 'else_body', 'else_if_blocks',
                        'cases', 'default_body', 'elsewhere')
```

这是「哪些语句字段是嵌套 body」的唯一权威（`src/passes/hir_utils.py:18-31`
re-export）。`FormatCollectorPass` / `NamelistResolvePass` /
`CalleeSignaturePass` 都用它做递归下降。

**(d) 关键 CppIR 类型**（`src/cpp_ir/cpp_types.py`）：

| 类 | 行 | 字段 |
|---|---|---|
| `CppType` | 16-19 | 基类，无字段 |
| `CppFundamentalType` | 165-181 | `name: str`、`size: int = 4`；`__post_init__` 把 `{w}` 替换成 `size` |
| `CppArrayType` | 192-239 | `element_type`、`extents: List[str]`、`lower_bounds: List[str]`、`is_c_array`、`is_assumed_size`、`is_assumed_shape`、`view_base`、`zero_init`、`local_inline_storage` |
| `CppStringType` | 244-249 | `length: int = 1`、`deferred: bool = False` |
| `CppPointerType` | 269-278 | `pointee_type`、`is_function`、`signature` |
| `CppReferenceType` | 283-292 | `pointee_type` |
| `CppTemplateType` | 307-328 | `kind: str`、`name: str`；`__post_init__` 要求两者同时非空 |
| `CppNamedType` | 333-340 | `name: str`、`size: int = 0` |

KIND 常量（`src/cpp_ir/cpp_types.py:301-304`）：
`KIND_COMMON_REF="common_ref"`、`KIND_PTR_ARRAY="ptr_array"`、
`KIND_SCALAR_PTR="scalar_ptr"`、`KIND_DESC_ARRAY="desc_array"`。

谓词（同文件）：`is_void_cpp_type`（22-32）、`is_i8_cpp_type`（56-64，
`isinstance(t, CppFundamentalType) and t.name == "f2c_i8"`）。

**(e) CppIR 节点**（`src/cpp_ir/nodes.py`）：

| 类 | 行 | 字段 |
|---|---|---|
| `CppStructDef` | 22-27 | `name`、`members: List[CppStructMember]`、`comment` |
| `CppStructMember` | 30-36 | `name`、`type: CppType`、`array_extents: List[str]`、`init: Optional[str]` |
| `CppCommonBlock` | 305-325 | `name`、`cpp_name`、`size: int`、`members: List[CppCommonMember]`、`declaring_files: List[str]` |
| `CppCommonMember` | 328-336 | `name`、`type: CppType`、`offset: int`、`is_array: bool`、`array_extents: List[str]`、`lower_bounds: List[str]` |

`CppCommonBlock` docstring（`src/cpp_ir/nodes.py:309-313`）称存储形如
`__attribute__((common)) char NAME_[SIZE];` ——**注释云云，代码未证实**（emit
在 Phase 6 的 `EmitPass`，不在 Phase 2 范围）。

**(f) `type_mapping` 权威**（`src/type_mapping.py`）：

| 函数 | 行 | 作用 |
|---|---|---|
| `TypeMappingFlags` | 29-42 | `int_width=4`、`real_width=4`、`name_suffix="_"`、`compiler="gfortran"`、`mixed_build=False` |
| `_resolve_width(base, flags)` | 122-135 | 裸 `INTEGER`/`LOGICAL`→`int_width`；`REAL`/`DOUBLE PRECISION`/`COMPLEX`→`real_width`；其余 4 |
| `_fundamental_size(base, w, flags)` | 167-186 | 字节大小；`COMPLEX`→`w*2`；`DOUBLE PRECISION`→`double_precision_size` |
| `double_precision_size(flags)` | 188-199 | **恒返回 8** |
| `fortran_scalar_size(ftype, flags)` | 202-260 | Fortran 类型字符串→字节数**唯一权威**；`COMPLEX*16`→16，`CHARACTER*N`→N；无法识别**抛 `PipelineError`** |
| `fortran_scalar_cpp_name(ftype, flags)` | 263-326 | Fortran 类型字符串→C++ 类型名唯一权威；无法识别抛错 |
| `cpp_name_to_fortran_base(cpp_name)` | 459-468 | 反向映射；未知返回 `None` |
| `fortran_to_cpp_type(ft, flags)` | 751-763 | 委托 `_map_type` |
| `_map_type` | 771-809 | `TYPE(x)`→`CppNamedType`（**保留原大小写**；小写化是 decl/HIR 层的事）；`CHARACTER`→`CppStringType`；数组→`_map_array_type`；标量→`_map_scalar_type` |
| `_map_character_type` | 812-830 | `CHARACTER*N`→`length=N`；`deferred`→`length=0,deferred=True`；`CHARACTER*(*)`（`ft.length<0`）→`length=0`；裸→`length=max(length,1)` |
| `_map_scalar_type` | 832-852 | 带 kind 时查 `_BASE_MAP`/`_SIZE_MAP`；`COMPLEX` 的 kind 是**分量**宽度（`kind*2` 才是总量） |
| `ptr_array_type_name(elem)` | 723-725 | `f2c::ptr_array<elem>` |
| `scalar_ptr_type_name(elem)` | 728-730 | `f2c::scalar_ptr<elem>` |
| `_array_shape_is_compile_time(ct)` | 686-716 | 每个 extent 是正整数、每个 lower bound 是整数（可负）；`"0"` 不算 size |
| `derived_type_member_to_cpp_member(member, flags, resolve_bound, diagnose)` | 951-1130 | 派生类型成员→`CppStructMember`；bound 折不出且 `diagnose` 存在时上报并**丢弃该成员**（返回 `None`） |

**(g) `FortranType.from_decl`**（`src/ast_nodes.py:212-239`）：
`from_decl(var_type, kind, length, dimension=None, deferred=False)`，
按 `var_type` 分派 `CharacterType` / `DerivedType` / `ArrayType` / `ScalarType`。

**(h) `emit_abi_func_name(name)`**（`src/cpp_ir/emitter.py:1934-1940`）：
委托 `AbiTarget.mangle()`；用于 COMMON 名的 C++ 拼写。

**(i) ABI 类型名常量**（`src/abi/names.py`）：

| 常量 | 行 | 值 |
|---|---|---|
| `F2C_INTEGER_CTOR` | 18 | `"f2c_i{w}"`（模板，由 `CppFundamentalType` 用 `size` 替换） |
| `F2C_REAL_CTOR` | 22 | `"f2c_r{w}"` |
| `F2C_DOUBLE_CTOR` | 23 | `"f2c_r8"` |
| `F2C_LOGICAL_CTOR` | 24 | `"f2c_l{w}"` |
| `complex_ctor_name(is_double)` | 51-59 | `True`→`"f2c_c16"`，`False`→`"f2c_c8"` |

**(j) `module_type_snapshots`**（`src/passes/module_type_snapshots.py`）：

| 函数 | 行 | 作用 |
|---|---|---|
| `apply_array_shape(existing, elem)` | 26-38 | `existing` 是 `CppArrayType` 时保留其 shape 换 element；否则直接返回 `elem` |
| `sync_module_type_snapshots(ctx, module_name, var_name, new_scalar)` | 41-69 | 刷新 `ctx.module_vars[module_name]` 中 `name==var_name` 的 `entry["cpp_type"]`，以及 `ctx.external_module_use` 中 `module==module_name and name==var_name` 的 `info["cpp_type"]` |

**(k) 隐式类型权威**（供 §3.3 / §3.6 / §3.9 使用）：
`default_implicit_base(vname)`（`src/hir/implicit.py`，`REAL`/`INTEGER` 分类）与
`default_implicit_cpp_type(vname, int_width, real_width)`（同文件，产出 `CppType`）。
`src/passes/common_layout.py:19`、`src/passes/blockdata_pass.py:23`、
`src/passes/param_resolution.py:18` 分别 import 了它们。

**(l) `array_layout(dims, gs)`**（`src/hir/dim_expr.py:341-407`）：
`HirDim` 列表→`(extents, lower_bounds, is_assumed, is_assumed_shape)` 的**唯一权威**
（返回的 `extents` 已过 `fold_const_extent` 折叠）。`fold_const_extent`
（`src/hir/dim_expr.py:272-300`）只折 `+ - * ()` 和整数字面量；`/` 与 `**` 不折。

**(m) `names_used_whole(hir_units, rank_of)`**（`src/hir/array_use.py:62-86`）：
返回 `{unit_name_lower: {name_lower}}`——某 name 在该 unit 内**有任一非「秩匹配的元素下标」引用**就入选。

---

## 1. Phase 2 的总体数据流

```
Phase 1 产出                          Phase 2 消费/产出
────────────────────────────────────────────────────────────────
ctx.hir_units ──────────┬──────────────────────────────────────┐
ctx.global_symbols ──────┤  (被 §3.1/§3.2/§3.3/§3.6/§3.7/§3.8   │
ctx.implicit_types ──────┤   §3.9/§3.13/§3.14 反复读/写)         │
ctx.module_vars ─────────┤                                       │
ctx.external_module_use ─┤                                       │
ctx.module_rename_map ───┘                                       │
                                                                 ▼
 8  KindResolutionPass     → 改 HIR 的 kind/kind_name/cpp_type；刷新 module_vars/external_module_use
 9  CharLenResolutionPass  → 改 HIR 的 length/length_name/cpp_type；刷新 module_vars/external_module_use
10  CommonLayoutPass       → ctx.common_layouts        （COMMON 字节布局，纯数字）
11  EquivAnalyzerPass      → ctx.equiv_groups          （EQUIVALENCE 组，纯数据）
12  CommonLoweringPass     → ctx.common_blocks_ir, ctx.file_common_blocks  （CppIR，读 10+11+implicit_types）
13  BlockDataPass          → ctx.blockdata_inits       （读 hir_units + global_symbols + equiv_groups）
14  TypeDeclPass           → ctx.type_decls, ctx.struct_defs, ctx.interface_map,
                             ctx.bind_c_interface_names, ctx.bind_c_interface_params
15  DeclResolutionPass     → 改 ctx.global_symbols[*].cpp_type/cpp_name；刷新 module_vars/external_module_use
16  ParamTypeResolutionPass→ 改 ctx.hir_units[*].params[i].cpp_type（含 entries）
17  FormatCollectorPass    → ctx.format_labels
18  NamelistResolvePass    → 只改 HIR（HirIoStmt.namelist_vars），不写 ctx
19  CrossFileMapPass       → ctx.func_def_file, ctx.file_id_to_header
20  CharLenPass            → ctx.assumed_char_params, ctx.assumed_char_returns；改 global_symbols/HirParam 标志
21  ArrayResultPass        → ctx.array_result_functions, ctx.array_result_shapes
22  CalleeSignaturePass    → ctx.callee_signatures, ctx.entry_names
```

**顺序约束（代码可证）**：

- `12 CommonLoweringPass.requires` 显式含 `equiv_groups`
  （`src/passes/common_lowering.py:48`），故必须在 `11 EquivAnalyzerPass` 之后。
- `15 DeclResolutionPass.requires` 含 `type_decls`（`src/passes/decl_resolution.py:54`），
  故必须在 `14 TypeDeclPass` 之后。
- `13 BlockDataPass.requires` 含 `equiv_groups`（`src/passes/blockdata_pass.py:36`），
  故必须在 `11` 之后。
- `src/passes/pipeline_def.py:139-143` 的注释解释 `CallABIClassifierPass`（Phase 3）
  必须在 `ExprTypeResolutionPass` 之后；这是 Phase 3 约束，但说明「隐式 CHARACTER
  长度槽来自实参的语义类型」——Phase 2 的 `9 CharLenResolutionPass` 正是把该类型
  落到 HIR 的 pass。

---

## 2. 逐 pass 设计

以下每节结构统一：**概览表 → `run()` 逐步算法（带分支与行号）→ 输出 ctx 字段的精确形态 → 边界/错误/顺序/消费方**。

---

### 2.1 `KindResolutionPass`

**文件**：`src/passes/kind_resolution.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `KindResolutionPass` | 43 |
| `name` | `"kind-resolution"` | 46 |
| `description` | `"Resolve kind-selector named constants to integer kind values"` | 47 |
| `requires` | `{"hir_units", "global_symbols", "module_vars", "external_module_use"}` | 50-51 |
| `produces` | `{"hir_units", "global_symbols", "module_vars", "external_module_use"}` | 52-53 |
| `optional` | `False`（默认，未覆写） | — |

**问题域**：`REAL(DOUBLE) :: X` 里的 `DOUBLE` 可能是另一个模块的 PARAMETER。
parser 只能折叠**本 unit 局部** PARAMETER，于是把符号名留在
`Declaration.kind_name` / `HirStructureMember.kind_name` 上，由本 pass 解析
（`src/passes/kind_resolution.py:1-24`）。

#### 2.1.1 `run()` 逐步（`src/passes/kind_resolution.py:55-76`）

1. `gs = ctx.global_symbols`（56）。
2. 建 `flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
   compiler=ctx.fortran_compiler)`（57-59）——**注意：不带 `mixed_build`**。
3. `self._module_params = self._build_module_param_table(ctx.hir_units)`（70）。
   这是**本 pass 的实例态**（非 ctx 字段），用于按「定义模块」查 PARAMETER。
4. `for hu in ctx.hir_units: self._resolve_tree(hu, gs, flags, ctx, host_name=None)`（72-73）。
5. `gs.set_current_unit(None)`（75），返回 `PassResult.success(input_data)`（76）。

#### 2.1.2 `_build_module_param_table` + `_collect_params`（78-109）

- `_collect_params(hu)`（78-97）：遍历 `hu.body`，只收
  `isinstance(stmt, HirDeclaration)` 且 `"PARAMETER" in {str(a).upper() for a in stmt.attributes}`
  （92-93）；把 `stmt.variables` 按 `sym.name.lower()` `setdefault` 进 dict（95-96）。
  - **代码注释明确**（`src/passes/kind_resolution.py:81-87`）：**不能**用
    `HirSymbol.is_parameter` —— ast_to_hir 产出的声明副本上该 flag 为 `False`
    （只有符号表副本带 True）。这是「注释云云」，但代码确实用 attributes 判断
    （92-93），**可用代码证实**。
- `_build_module_param_table(h_units)`（99-109）：只处理
  `hu.kind == HirUnitKind.MODULE and hu.name`（104）；表为
  `{module_name.lower(): {param_name_lower: HirSymbol}}`。

#### 2.1.3 `_imported_params(hu)`（111-141）

遍历 `hu.body` 的 `HirUseStmt`（126-127）：
- `mod = (stmt.module_name or "").lower()`（129），`mod_params = self._module_params.get(mod)`（130）。
- 对 `stmt.rename_pairs` 中每个 `(_local, _orig)`（133）：
  `local = _local.lower()`；`sym = mod_params.get((_orig or _local or "").lower())`（135）；
  若 `sym is not None and local not in imported`，记 `imported[local] = (mod, sym)`（139-140）。
- 返回 `{local_name: (module_name, HirSymbol)}`。
- **只登记能被 `rename_pairs` 拼出的名字**（含 `USE m, ONLY: a, b` —— 其
  `rename_pairs` 里 `_orig == _local`）；裸 `USE m`（无名字列表）走不到，退回
  旧的名字键全局表（注释 `src/passes/kind_resolution.py:116-119` 说明）。

#### 2.1.4 `_eval_param(sym, params, gs, seen=None)`（143-160）

- `expr = getattr(sym, "init_value", None)`（154）。
- 若 `expr` 是 `HirVariable`（155）：`low = expr.name.lower()`；
  `target = params.get(low)`；若 `target is not None and low not in seen`
  则**递归** `_eval_param(target, params, gs, seen | {low})`（157-159）。
  —— 这是 `integer, parameter :: dp = sp` 的链式解析，**每跳都在它自己的模块表里走**。
- 否则 `return _eval_kind_constant(expr, gs)`（160）。

#### 2.1.5 `_resolve_tree`（162-188）——递归

- `gs.set_current_unit(hu.name.lower(), host_name=host_name, file_id=hu.file_id or "")`（183-184）。
- `self._resolve_unit(hu, gs, flags, ctx)`（185）。
- `for child in getattr(hu, 'contains', []): self._resolve_tree(child, ..., host_name=hu.name.lower())`（186-188）。
  —— **递归是必需的**：代码注释（`src/passes/kind_resolution.py:165-181`）记录
  `LA_XISNAN` 内嵌 `SISNAN`→`SLAISNAN` 两层，只用一层会漏。
  host_name 显式传参是为了「同名不同 host 的 child 不互相污染」。

#### 2.1.6 `_resolve_unit`（190-286）

1. `unit_name = hu.name.lower()`（191）。
2. `rkey = (hu.file_id, unit_name)`；`renames = (ctx.module_rename_map or {}).get(rkey, {})`（207-208）。
   —— `module_rename_map` 是**别名解析的既有权威**（注释 `src/passes/kind_resolution.py:203-207`）。
3. `own_params = self._collect_params(hu)`；`imported_params = self._imported_params(hu)`（238-239）。
4. 定义闭包 `_resolve_kind(kind_name)`（241-259），优先级（Fortran 名字解析顺序）：
   1. `own_params[kind_name.lower()]` → `_eval_param(own, own_params, gs)`（249-251）；
   2. `imported_params[kind_name.lower()]` → `(mod, sym)` → 用**该模块的** `_module_params[mod]`
      调 `_eval_param`（252-257）；
   3. 兜底 `_eval_kind_constant(HirVariable(name=renames.get(low, kind_name)), gs)`（258-259）。
5. 遍历 `hu.body`（261）：
   - **`HirStructureDef`**（262）→ 对 `stmt.members` 中每个 `member.kind_name` 非空者
     （271-272）解析并把 `member.kind = kind`（276）。**不改 member 的其它字段**。
     —— 保证 `TypeDeclPass` 之后映射出的 struct 成员宽度正确（注释 263-269）。
   - **`HirDeclaration`**（278）→ 跳过 `not stmt.kind_name`（280-281）；
     `kind = _resolve_kind(stmt.kind_name)`；`kind is None` 则 `continue`（282-284）；
     否则 `stmt.kind = kind`（285）并调 `_retype_declaration(...)`（286）。

#### 2.1.7 `_retype_declaration`（288-331）

1. `result_names`：若 `hu.kind == HirUnitKind.FUNCTION`，加入 `hu.name.lower()`
   与 `hu.result_name.lower()`（292-296）。
2. 对 `stmt.variables` 每个 `sym`（297）：
   - 跳过无 `sym.fortran_type` 者（298-300）。
   - `new_scalar = fortran_to_cpp_type(FortranType.from_decl(ft, kind, stmt.length), flags)`（301-302）。
   - 跳过 `None` 或 void（303-304）。
   - `new_type = apply_array_shape(sym.cpp_type, new_scalar)`（305）——**保留原数组 shape**；
     `None` 则跳过（306-307）。
   - `sym.cpp_type = new_type`（308）。
   - `gsym = gs.get(sym.name.lower())`，非空则 `gsym.cpp_type = new_type`（311-313）
     —— 保持符号表一致（表达式 lowering 走 `global_symbols`）。
   - 若 `sym.name.lower() in result_names` → `hu.return_type = new_scalar`（320-321）。
   - `sync_module_type_snapshots(ctx, unit_name, sym.name.lower(), new_scalar)`（330-331）
     —— 刷新 Phase 1 快照（见 §0.5(j)）。

#### 2.1.8 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.hir_units` | 原列表 | 就地改：`HirDeclaration.kind`、`HirStructureMember.kind`、`HirSymbol.cpp_type`、`HirUnit.return_type` |
| `ctx.global_symbols` | 原对象 | 就地改：匹配 `sym.name.lower()` 的 `HirSymbol.cpp_type` |
| `ctx.module_vars` | 原对象 | 就地改 `entry["cpp_type"]`（shape 保留） |
| `ctx.external_module_use` | 原对象 | 就地改 `info["cpp_type"]`（shape 保留） |

#### 2.1.9 边界 / 消费方

- `kind_name` 解析失败（`kind is None`）时**静默保留**原声明（不报诊断）。
- 消费方：`14 TypeDeclPass`（派生类型 struct 布局）、`15 DeclResolutionPass`
  （读 HIR 的 cpp_type）、表达式 lowering（读 `global_symbols`）。
- **`flags` 不含 `mixed_build`**（57-59）——这是本 pass 与 `TypeDeclPass` 的差别，
  `待确认`是否有意。

---

### 2.2 `CharLenResolutionPass`

**文件**：`src/passes/char_len_resolution.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `CharLenResolutionPass` | 53 |
| `name` | `"char-len-resolution"` | 56 |
| `requires` | `{"hir_units", "global_symbols", "module_vars", "external_module_use"}` | 60-61 |
| `produces` | 同上四字段 | 62-63 |
| `optional` | `False` | — |

**问题域**：与 §2.1 平行，但解析 **CHARACTER 长度说明符**：`CHARACTER(LEN=LEN(BLNK))`、
`CHARACTER(10*JCARD_LEN)`、`member.length_name`/`length_inquiry`/`length_expr`
（`src/passes/char_len_resolution.py:1-36`）。

#### 2.2.1 `run()` 逐步：**迭代到不动点**（65-113）

1. `units, host_map = self._flatten_units(ctx.hir_units)`（77）——见 §2.2.2。
2. `self._decl_index = self._build_decl_index(units)`（78-79）——见 §2.2.3。
3. `for _round in range(len(units) + 1):`（81）
   - `progress = False`；`deferred = False`（82-83）。
   - `for hu in units:`（84）
     - `gs.set_current_unit(hu.name.lower(), host_name=host_map.get(hu.name.lower()))`（92-94）
       —— **不带 file_id**。
     - `p, d = self._resolve_unit(hu, ctx)`（95）；`progress |= p`；`deferred |= d`（96-97）。
   - `if not deferred: break`（98-99）—— 全部收敛，正常退出。
   - `if not progress:` → `self._finalize_deferred(units, ctx, host_map)`；`break`（100-105）
     —— 存在永远无法定案的 LEN() 目标（如循环依赖），把残留 marker 降级。
   - `for...else:`（106-109）—— 轮次耗尽仍有人 deferred，同样降级。
4. `finally: self._decl_index = None`（110-111）。
5. `gs.set_current_unit(None)`；返回 success（112-113）。

**为什么迭代**：consumer unit 可能先于 provider unit 被访问；此时 provider 的
CHARACTER 长度还是占位 1（注释 `src/passes/char_len_resolution.py:28-35, 65-76`）。

#### 2.2.2 `_flatten_units`（115-131）

- 对每个顶级 `hu`：`units.append(hu)`；对 `hu.contains` 的**直接** child：
  `units.append(child)`；`host_map[child.name.lower()] = hu.name.lower()`。
- **只展开一层 `contains`**（126-131），不是递归。`待确认`：更深的
  module→subprogram→internal 三层链是否会被漏掉。

#### 2.2.3 `_build_decl_index(units)`（133-152）

- `{var_name_lower: [HirDeclaration, ...]}`：只收 `var_type.upper().startswith("CHARACTER")`
  的 `HirDeclaration`（148），对每个 `stmt.variables` 的 `sym.name.lower()` 追加。
- 用途：`_provider_pending(name)` 判断某 LEN(sym) 目标的自身长度是否已定案——
  「是否已定案」由**声明上的 marker**（`length_name` / `length_expr`）回答，而非符号表的
  `cpp_type`（注释 `src/passes/char_len_resolution.py:135-142`）。

#### 2.2.4 `_provider_pending(name)`（154-165）

`any(d.length_name or d.length_expr is not None for d in self._decl_index.get(name.lower(), []))`。
名字无声明（未转换的 native 模块）→ `False`（权威即 ModuleUsePass 快照）。

#### 2.2.5 `_resolve_unit(hu, ctx, force_degrade=False)`（176-255）

输入：`key = (hu.file_id, hu.name.lower())`（188）；
`result_names = self._result_var_names(hu)`（189）；
`dummy_names = {p.name.lower() for p in hu.params if p.name and not p.is_alternate_return}`（190-191）。

遍历 `hu.body`：

- **`HirStructureDef`**（195-211）：对每个 `member` 调
  `_resolve_member_length(member, key, ctx)`，累加 `progress`/`deferred`。
- **非 `HirDeclaration`**：跳过（212-213）。
- 取长度来源（214-220），三者互斥且优先级固定：
  1. `stmt.length_expr is not None` → `_resolve_expr_length(stmt.length_expr, key, ctx)`（214-215）；
  2. `elif stmt.length_name` → `_resolve_length(stmt.length_name, stmt.length_inquiry, key, ctx)`（216-218）；
  3. 否则 `continue`（219-220）。
- `declares_result = any(sym.name.lower() in result_names for sym in stmt.variables)`（221-222）。
- **分支 A：`length is None or length < 1`**（223）
  - A1（224-232）：`length is None and stmt.length_inquiry and _provider_pending(stmt.length_name)
    and not force_degrade` → `deferred = True; continue`
    —— **保留 marker**，下轮重试。
  - A2（233-246）：否则 `self._degrade_assumed(stmt, ctx, dummy_names)`（239）；
    若 `declares_result` → `hu.return_type = CppStringType(length=-1)`（244）；
    `progress = True`（245）；`continue`。
- **分支 B：成功**（247-254）：
  `stmt.length = length`（247）；`stmt.length_name = ""`（248）；
  `stmt.length_expr = None`（249）；对每个 `sym` 调 `_retype_symbol(sym, length, ctx, hu.name.lower())`（250-251）；
  若 `declares_result` → `hu.return_type = CppStringType(length=length)`（253）；`progress = True`（254）。

返回 `(progress, deferred)`。

#### 2.2.6 `_resolve_member_length(member, key, ctx)`（257-294）

镜像声明路径：
- `member.length_expr is not None` → `_resolve_expr_length`（277-278）；
- `elif member.length_name`：若 `member.length_inquiry and _provider_pending(member.length_name)`
  → `return (False, True)`（延期，280-284）；否则 `_resolve_length(...)`（285-286）；
- 否则 `return (False, False)`（287-288）。
- `length is None or length < 1` → `return (False, False)`（289-290，**丢弃 marker**）。
- 成功：`member.char_len = length`；清 `length_name` / `length_expr`；`return (True, False)`（291-294）。

#### 2.2.7 `_resolve_expr_length` / `_substitute_external_names`（296-355）

- `_resolve_expr_length`（296-310）：取 `ext_imports = (ctx.external_module_use or {}).get(key, {})`；
  `substituted = self._substitute_external_names(expr, ext_imports)`；返回
  `_eval_kind_constant(substituted, ctx.global_symbols)`。
- `_substitute_external_names`（312-355）：对 `HirLiteral` 原样；`HirUnaryOp`/`HirBinaryOp`
  递归重建；`HirVariable` 若在 `ext_imports` 中且其 `init_value` 可 `int()` → 换成
  `HirLiteral(value, lit_type="INTEGER")`（341-354）；否则原样。
  —— 因为 `_eval_kind_constant` 只认 `global_symbols`，而 native 模块的常量在
  `external_module_use`（注释 319-325）。

#### 2.2.8 `_resolve_length(name, inquiry, key, ctx)`（443-495）

1. `name = (name or "").lower()`；空→`None`（452-454）。
2. `inquiry and _provider_pending(name)` → `None`（456-464，延期信号）。
3. `ext_imports = ctx.external_module_use.get(key, {})`；`info = ext_imports.get(name)`；
   有 → `_length_from_info(info, inquiry, ctx)`（466-469）。
4. `sym = gs.lookup(name)`（476）——**用 `lookup` 而非 `lookup_global`**，
   以便命中 unit-local（注释 471-475）；`None` → `None`（477-478）。
5. `inquiry` 分支（479-488）：`CppStringType` → `.length`；
   `CppArrayType` 且 element 是 `CppStringType` → `element_type.length`；否则 `None`。
6. 非 inquiry 分支（489-495）：`not sym.is_parameter` → `None`；否则
   `_eval_kind_constant(sym.init_value, gs)`。

`_length_from_info(info, inquiry, ctx)`（497-516）：inquiry 时读 `info["cpp_type"]`
（`CppStringType.length` 或数组元素 `length`）；否则 `int(info["init_value"])`，
失败返回 `None`。

#### 2.2.9 `_degrade_assumed(stmt, ctx, dummy_names)`（367-441）

`stmt.length = -1`（392）。对 `stmt.variables` 每个 `sym`：
- **dummy**（`sym.name.lower() in dummy_names`，395）：
  `sym.cpp_type = CppStringType(length=-1)`（403），并同步 `gs.get(name).cpp_type`（404-406）。
  —— marker **保留**，因为 lowering 需要运行时长度表达式（注释 410-414）。
- **非 dummy（局部 automatic-length）**（408-441）：
  - 取有 `deferred` 保护的 `scalar_type`（418-419）；
  - 若 `isinstance(scalar_type, CppStringType) and not scalar_type.deferred`（422-423）：
    `new_scalar = CppStringType(length=0, deferred=True)`；若是数组则用 `CppArrayType`
    包 element 并保留 extents/lower_bounds/is_c_array/is_assumed_*/view_base（424-437）；
    `sym.cpp_type = new_type` 并同步符号表（438-441）。
  - 否则（已是 `deferred` 或非 `CppStringType`）什么都不做。

#### 2.2.10 `_retype_symbol`（518-551）

`new_scalar = CppStringType(length=length)`；若原 `sym.cpp_type` 是 `CppArrayType`
则重建（保留 extents/lower_bounds/is_c_array/is_assumed_*/view_base，524-533），
否则 `new_scalar`；写回 `sym.cpp_type`（536）；同步 `gs.get(sym.name.lower()).cpp_type`（539-542）；
`sync_module_type_snapshots(ctx, module_name, sym.name.lower(), new_scalar)`（550-551）。

#### 2.2.11 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.hir_units` | 原列表 | `HirDeclaration.length/length_name/length_expr`、`HirStructureMember.char_len/length_name/length_expr`、`HirSymbol.cpp_type`、`HirUnit.return_type` |
| `ctx.global_symbols` | 原对象 | 同步 `cpp_type` |
| `ctx.module_vars` / `ctx.external_module_use` | 原对象 | 经 `sync_module_type_snapshots` 刷新 element type |

#### 2.2.12 边界 / 消费方

- 三类终局：**解析成功**、**延期**（下轮）、**降级**（`-1` 或 `deferred=True`）。
- 降级的两条路：正常人不可解析（A2）与轮次耗尽（`_finalize_deferred`，
  167-174：对每个 `hu` 以 `force_degrade=True` 再跑一遍 `_resolve_unit`）。
- 消费方：`14 TypeDeclPass`（struct 成员宽度）、`20 CharLenPass`（读 `stmt.length == -1`
  判 assumed-length）、调用点 lowering（隐藏长度槽）。

---

### 2.3 `CommonLayoutPass`

**文件**：`src/passes/common_layout.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `CommonLayoutPass` | 24 |
| `name` | `"common-layout"` | 27 |
| `requires` | `{"global_symbols", "hir_units"}` | 31 |
| `produces` | `{"common_layouts"}` | 32 |
| `optional` | `False` | — |

**职责**：算 COMMON 块的**字节偏移**与**成员类型**，产出 `ctx.common_layouts`。

#### 2.3.1 `run()`（34-47）

1. `layouts: Dict[str, dict] = {}`；`dc = DiagnosticCollector()`（35-36）。
2. `flags = TypeMappingFlags(int_width, real_width, compiler)`（37-38，**不带 mixed_build**）。
3. `symbols = ctx.global_symbols`（39）。
4. `for hu in ctx.hir_units: self._scan_hir_unit(hu, layouts, flags, symbols, dc)`（41-42）。
5. `if symbols is not None: symbols.set_current_unit(None)`（43-44）。
6. `ctx.common_layouts = layouts`（46）；返回 success，携带 `dc`（47）。

#### 2.3.2 `_scan_hir_unit`（49-91）

1. `symbols.set_current_unit(hu.name.lower(), file_id=hu.file_id or "")`（56-58）。
2. 遍历 `hu.body`，只处理 `HirDeclaration and stmt.var_type == "COMMON"`（60-63）。
3. `common_name = stmt.common_name`（64）；
   `cpp_name = "__BLNK__" if not common_name else emit_abi_func_name(common_name)`（65-66）；
   `key = common_name.lower() if common_name else "_blank_"`（67）。
   —— 无名 COMMON 统一落在 `_blank_`。
4. `members = []`；`offset = 0`（69-70）。
5. 对 `stmt.variables` 每个 `sym`（71）：
   - `vname = sym.name.lower()`；空则跳过（72-74）。
   - `gs_sym = symbols.get(vname)`（75）。
   - `vtype, mdims, _, total_size = self._common_member_entry(sym, gs_sym, flags)`（76-77）。
   - `members.append({"name": vname, "fortran_type": vtype, "offset": offset,
     "size": total_size, "dimensions": mdims})`（78-84）。
   - `offset += total_size`（85）。
6. `self._merge_common_layout(layouts, key, cpp_name, offset, members, hu, dc)`（87-88）。
7. 对 `hu.contains` **递归**调用 `_scan_hir_unit`（90-91）。

#### 2.3.3 `_common_member_entry`（93-135）——**偏移与大小的算法核心**

返回 `(vtype, mdims, elem_size, total_size)`：

1. `vtype, mdims = self._resolve_common_member(vname, sym, gs_sym, flags)`（97）。
2. `elem_size` 的计算（109-122）：
   - 若 `gs_sym` 非空：取 `gs_sym.cpp_type`；若是 `CppArrayType` 解包到 `element_type`；
     若该类型有真值 `.size` → `elem_size = _ct.size`（110-117）。
     —— **注释明确：C++ 类型的 `.size` 是元素大小的唯一权威**，不是手工 Fortran 串→字节表
     （注释 98-108）。
   - 若仍 `None` → `elem_size = fortran_scalar_size(vtype, flags)`（118-122）。
3. `total_size = elem_size`（123），再按 `mdims` 每维相乘（124-134）：
   - `[lo, hi]`（`len>=2`）且两端都是数 → `*= (int(hi) - int(lo) + 1)`；
   - `[x]`（`len==1`）且是数 → `*= int(x)`；
   - 裸数是数 → `*= int(x)`。
   - **注意**：`[lower]` 形式（只有下界）也走 `len==1` 分支，把它当 extent（`待确认`
     是否为有意——参见 §2.3.6 的 dims 形态说明）。
4. 返回 `(vtype, mdims, elem_size, total_size)`。

> **重点结论（对齐/填充）**：`offset` 是**纯顺序累加**（85 行 `offset += total_size`），
> **代码中没有任何对齐（alignment）或填充（padding）计算**。
> 即本 pass 计算的是**紧密打包（packed）字节偏移**。
> 注释（`src/passes/common_layout.py:1-9`）只说「byte offsets and member types」，
> 未提对齐——**注释亦未证实**有对齐步骤。
> 编译器差异（gfortran vs ifort）在本 pass 中**只通过 `flags`（int_width/real_width）
> 与 `fortran_scalar_size` 影响成员大小**，并不改变偏移计算方式；
> `flags.compiler` 本身在 `_resolve_width`/`_fundamental_size`/`double_precision_size`
> 里也不改变字节数（`src/type_mapping.py:122-199`）。
> 是否「GCC/ifort 的 COMMON 布局差异」需要对齐，**代码未处理**，`待确认`。

#### 2.3.4 `_resolve_common_member` 链（174-276）

- `_common_member_vtype(gs_sym, vname)`（187-234）：
  1. `gs_sym.fortran_type` 非空 → 用它；若是 `"CHARACTER"` 且 `cpp_type` 是
     `CppStringType.length>1`（或数组元素如此）→ `f"CHARACTER*{length}"`（200-210）。
  2. 否则 `gs_sym.cpp_type` 非空：解包数组；`CppStringType` → `CHARACTER*N`/`CHARACTER`（215-217）；
     有 `name` 属性的类型（`CppFundamentalType`/`CppNamedType`/`CppTemplateType`）
     → `cpp_name_to_fortran_base(name)`，命中则返回（228-232）；
     否则 `default_implicit_base(vname)`（233）。
  3. 无 gs_sym → `default_implicit_base(vname)` 或 `'REAL'`（234）。
- `_common_member_kind_encoded(gs_sym, vtype, flags)`（236-250）：`cpp_type`（解包数组后）
  同时有 `.size` 和 `.name` 时，`vtype=="INTEGER"` 且 `size != int_width` → `INTEGER*N`；
  `vtype=="REAL"` 且 `size != real_width` → `REAL*N`。
- `_common_member_dims(gs_sym, sym)`（252-276）：**unit 自己的声明优先**——
  `gs_sym.is_array and gs_sym.dimensions` 非空则用它，否则用 `sym.dimensions`（261-265）。
  每维产出（266-275）：
  | 条件 | 元素 |
  |---|---|
  | `d.lower` 与 `d.upper` 都非空 | `[lower, upper]` |
  | 只有 `d.upper` | `[upper]` |
  | 只有 `d.lower` | `[lower]` |
  | `d.dim_expr` 非空 | `[dim_expr]` |
  | 其余 | `[]` |

#### 2.3.5 `_merge_common_layout`（137-172）——跨 unit 合并

1. `key not in layouts` → 新建
   `{"cpp_name": cpp_name, "size": 0, "members": [], "declaring_files": []}`（141-143）。
2. `layouts[key]["size"] = max(layouts[key]["size"], offset)`（144）。
3. `declaring_files`：`fid = hu.file_id or ''`；非空且未记录则 append（148-151）。
4. `existing_names` 集合（152）；对每个 `m`：
   - 名字未出现 → append（153-155）。
   - 已出现 → 若 `dc is not None`，比较 `fortran_type` 与 `size`，任一不同则
     `dc.warning("W005", ...)`（156-172）。**首个声明胜出**，不覆盖。

#### 2.3.6 输出形态：`ctx.common_layouts`

```python
Dict[str, dict]   # key = common_name.lower()，无名块为 "_blank_"
{
  "cpp_name": str,            # emit_abi_func_name(common_name) 或 "__BLNK__"
  "size": int,                # = max over (每个声明该块的 COMMON 语句的 offset 终值)
  "members": List[{
      "name": str,            # 成员名 lower
      "fortran_type": str,    # 如 "REAL" / "INTEGER*8" / "CHARACTER*16" / "COMPLEX"
      "offset": int,          # 该成员在块内的起始字节偏移（顺序累加）
      "size": int,            # 该成员总字节数（element_size × 各维 extent 积）
      "dimensions": List[List[Any]]  # 见 §2.3.4 的五种形态
  }],
  "declaring_files": List[str]  # 声明过该块的 file_id，去重、保持首次出现顺序
}
```

> **矛盾点 M2**：`src/passes/common_layout.py:1-9` 的模块 docstring 写
> 「Populates `ctx.common_layouts` with `{common_name_lower: {"cpp_name": str,
> "size": int, "members": [...]}}`」——**漏了 `declaring_files`**，且 member 的键
> 也只写了部分。代码事实以 §2.3.6 为准。

#### 2.3.7 边界 / 消费方

- 无名 COMMON：`cpp_name="__BLNK__"`、`key="_blank_"`（66-67）。
- 同一成员在不同 unit 类型/大小不一致 → W005 warning（165-172），保留首个。
- 成员顺序 = **首次声明该成员的顺序**（跨 unit 合并时 `members` 只追加新名）。
  `AGENTS.md` 记录的 `F2C_COMMON` 成员顺序 bug 曾在此层附近发生过（worked example a42a8）。
- 消费方：`12 CommonLoweringPass`（`requires` 含 `common_layouts`）、
  `BlockDataGenPass`（Phase 4，`src/passes/blockdata_gen_pass.py:30`）。

---

### 2.4 `EquivAnalyzerPass`

**文件**：`src/passes/equiv_analyzer.py`（全文 57 行）

| 项 | 值 | 行 |
|---|---|---|
| 类 | `EquivAnalyzerPass` | 15 |
| `name` | `"equiv-analyzer"` | 19 |
| `requires` | `{"hir_units"}` | 22 |
| `produces` | `{"equiv_groups"}` | 23 |
| `optional` | `False` | — |

#### 2.4.1 `run()`（25-32）

`equiv_groups: Dict[tuple, List[list]] = {}`（26）；对每个 `hu` 调
`_scan_hir_unit(hu, equiv_groups)`（28-29）；`ctx.equiv_groups = equiv_groups`（31）。

#### 2.4.2 `_scan_hir_unit`（34-57）

1. `key = (hu.file_id, hu.name)`（35）——**注意：只含顶层 unit 自身**；
   `contains` child 被递归处理但用**child 自己的 key**（56-57）。
2. 遍历 `hu.body` 中 `HirEquivStmt`（38-39）：
   - 对 `stmt.groups` 每个 `group`（40）：把每个 `HirEquivMember` 转成 dict（41-49）：
     `{"name", "indices", "offset", "substr_start", "substr_end"}`；
     **仅当 `len(members) >= 2`** 才 `groups.append(members)`（50-51）。
   - 非空则 `result[key] = groups`（53-54）。
3. 递归 `hu.contains`（56-57）。

#### 2.4.3 输出形态：`ctx.equiv_groups`

```python
Dict[Tuple[str, str], List[List[dict]]]
# key = (file_id, unit_name)   ← unit_name 是 hu.name 原样（未 lower）
# value = 该 unit 的所有 EQUIVALENCE 组；每组是 ≥2 个成员的 list
#   成员 dict = {
#     "name": str,            # HirEquivMember.name（已 lower，见 nodes.py:844）
#     "indices": list,        # 数组下标（原始形式）
#     "offset": int,          # 组内字节偏移
#     "substr_start": Any,    # substring 起点或 None
#     "substr_end": Any,      # substring 终点或 None
#   }
```

`HirEquivMember` 定义：`src/hir/nodes.py:841-848`；`HirEquivStmt.groups:
List[List[HirEquivMember]]`：`src/hir/nodes.py:851-854`。

#### 2.4.4 边界 / 锚点数学

- **本 pass 不做任何锚点/字节数学**——它只做「收集」。EQUIVALENCE 的锚点（anchor）
  计算发生在消费方：`12 CommonLoweringPass._equiv_adjusted_size`（`src/passes/common_lowering.py:121-171`）
  与 `13 BlockDataPass._equiv_alias_map`（`src/passes/blockdata_pass.py:119-176`），
  以及 lowering 的 `equiv_hir.py`。
- 单成员组被丢弃（50-51）。
- 消费方：`12`（`requires` 含 `equiv_groups`）、`13`（同）、EQUIVALENCE lowering。

---

### 2.5 `CommonLoweringPass`

**文件**：`src/passes/common_lowering.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `CommonLoweringPass` | 37 |
| `name` | `"common-lowering"` | 44 |
| `requires` | `{"common_layouts", "implicit_types", "global_symbols", "equiv_groups"}` | 48 |
| `produces` | `{"common_blocks_ir", "file_common_blocks"}` | 49 |
| `optional` | `False` | — |

**性质**：注释（`src/passes/common_lowering.py:12-16`）称它是「**analysis pass**，
输出恰好表达为 CppIR `CppCommonBlock` 节点（per-file COMMON 视图）」，不做语句/表达式构造。
**注释云云**：代码确实只构造 `CppCommonBlock`/`CppCommonMember` 数据节点
（69-76、111-118），未构造任何 stmt/expr——**代码可证实**。

#### 2.5.1 `run()`（51-89）

1. 读 `flags`（52-53）、`layouts = ctx.common_layouts or {}`（54）、
   `implicit_types = ctx.implicit_types or {}`（55）、`global_symbols`（56）、
   `equiv_groups_all = ctx.equiv_groups or {}`（57）。
2. `common_blocks: List[CppCommonBlock] = []`（59）。
3. 对 `layouts.items()` 每个 `(block_key, layout)`（61）：
   - `cpp_name = layout.get("cpp_name", emit_abi_func_name(block_key))`（62-63）。
   - `members = self._build_common_members(layout, global_symbols, implicit_types, flags)`（64-65）。
   - `cb_size = self._equiv_adjusted_size(layout, equiv_groups_all, global_symbols, flags, block_key)`（66-68）。
   - 构造 `CppCommonBlock(name=block_key, cpp_name=cpp_name, size=cb_size, members=members,
     declaring_files=list(layout.get("declaring_files", [])))`（69-75）。
4. `ctx.common_blocks_ir = common_blocks`（78）。
5. 建 per-file 反向索引（84-88）：`for cb in common_blocks: for fid in cb.declaring_files:
   file_common_blocks.setdefault(fid, []).append(cb)`；`ctx.file_common_blocks = file_common_blocks`（88）。
   —— 保持 `common_blocks_ir` 的声明顺序。

#### 2.5.2 `_build_common_members`（91-119）

对 `layout["members"]` 每个 `m`：
- `mname = m["name"]`（96）。
- `gs_sym = global_symbols.get(mname.lower())`（99）。
- **Cray pointer 特例**（100-105）：`gs_sym is not None and gs_sym.cpp_type is not None and
  is_i8_cpp_type(gs_sym.cpp_type)` → `cpp_type = gs_sym.cpp_type`
  （`f2c_i8` 优先于 `fortran_type`）。
- 否则 `cpp_type = self._resolve_type(mname, m.get("fortran_type", "REAL"), implicit_types, flags)`（106-109）。
- `dims = m.get("dimensions", [])`（110）。
- 构造 `CppCommonMember(name=mname, type=cpp_type, offset=m.get("offset", 0),
  is_array=bool(dims), array_extents=[str(_dim_size(d)) for d in dims],
  lower_bounds=[str(_dim_lower(d)) for d in dims])`（111-118）。

#### 2.5.3 `_equiv_adjusted_size`（121-171）——**EQUIVALENCE 锚点数学**

1. `base_size = layout.get("size", 0)`；`max_extent = base_size`（132-133）。
2. 遍历 `equiv_groups_all.items()` 的 `(unit_key, _groups)`（134）：
   - `unit_name = unit_key[1]`（tuple 且 len>1）（135-136）；
     `global_symbols.set_current_unit(unit_name)`（137-138）。
   - `try:` 对每组 `group`（139-140）：
     - `_common_idx = self._group_common_member(group, global_symbols, block_key)`（143-144）；
       `< 0` 跳过（145-146）。
     - `comm_member = group[_common_idx]`（dict 才行）（147-148）；
       `comm_name`、`comm_indices`、`comm_gs`、`comm_elem_size`、`comm_first_idx`（149-153）。
     - 对组内其它成员 `member`（154-156）：
       `m_elem_size`、`m_first_idx`（158-161）；
       `byte_off = (1 - m_first_idx) * m_elem_size`（162）；
       `comm_base_off = (comm_first_idx - 1) * comm_elem_size`（163）；
       `total_off = max(0, comm_base_off + byte_off)`（164）；
       `alias_byte_size = self._alias_byte_extent(mgs, flags)`（165）；
       若 `> 0`：`max_extent = max(max_extent, total_off + alias_byte_size)`（166-168）。
   - `finally: global_symbols.set_current_unit(None)`（169-170）。
3. `return max_extent`（171）。

> **锚点模型（代码可读出的式子）**：以 **1-based 元素下标** 为锚，
> 「COMMON 成员第 `comm_first_idx` 个元素」对准「别名第 `m_first_idx` 个元素」。
> 对齐后别名起点相对块起点的字节偏移 =
> `(comm_first_idx - 1)*comm_elem_size + (1 - m_first_idx)*m_elem_size`（162-164，截断到 ≥0）。
> 别名总字节 = 其元素大小 × 各维 extent 积（`_alias_byte_extent`）。
> 块大小取 `max(原 size, 所有别名终点)`。

`_group_common_member(group, global_symbols, block_key)`（173-187）：
遍历组成员，取名为 `mname` 的符号（`lookup_current` 优先，再 `lookup_global`，180-182）；
若该符号 `is_common and common_name.lower() == block_key` → 返回其索引，否则 `-1`。

`_get_elem_size(gs_sym, flags)`（189-206）：`gs_sym.cpp_type`（解包数组）的 `.size`；
无则 `flags.int_width`。

`_parse_int_index(indices, default, default2)`（208-217）：`indices[0]` 是数→`int`；
是 dict→`int(v.get("value", default2))`；否则 `default2`。**注意 `default` 形参在函数体内
从未被使用**（只用了 `default2`）——`待确认`/死形参。

`_alias_byte_extent(gs_sym, flags)`（219-239）：`elem_size = _get_elem_size`；
若 `is_array and dimensions`：逐维 `d.upper-d.lower+1` / `d.upper` / `1`，累乘，
返回 `total_elems * elem_size`；否则返回 `elem_size`。
（`not gs_sym` → `0`。）

#### 2.5.4 `_resolve_type` / `_kind_suffixed_type`（243-307）

`_resolve_type(vname, fort_type, implicit_types, flags)` 优先级（注释 243-253）：
1. `_kind_suffixed_type(fort_type)`（257-259）：`re.match(r'(INTEGER|REAL|LOGICAL|COMPLEX)\*\d+$', fort_type)`
   命中 → `CppFundamentalType(fortran_scalar_cpp_name(fort_type), fortran_scalar_size(fort_type))`；
   否则 `None`（`src/passes/common_lowering.py:302-307`）。
2. 精确串匹配（260-279）：
   | `fort_type` | 结果 |
   |---|---|
   | `"INTEGER"` | `CppFundamentalType(F2C_INTEGER_CTOR, flags.int_width)` |
   | `"REAL"` | `CppFundamentalType(F2C_REAL_CTOR, flags.real_width)` |
   | `"DOUBLE PRECISION"` / `"DOUBLE"` | `CppFundamentalType(F2C_DOUBLE_CTOR, double_precision_size(flags))` |
   | `"COMPLEX"` | `real_width>=8`→`CppFundamentalType(complex_ctor_name(True),16)`；否则 `(complex_ctor_name(False),8)` |
   | `"LOGICAL"` | `CppFundamentalType(F2C_LOGICAL_CTOR, flags.int_width)` |
   | `startswith("CHARACTER")` | 有 `*N`→`CppStringType(length=N)`；否则 `CppFundamentalType("char",1)` |
3. **兜底**（281-286）：遍历**所有** unit 的 `implicit_types`，命中 `vname` 就用它；
   都没有 → `CppFundamentalType(F2C_REAL_CTOR, flags.real_width)`。

#### 2.5.5 `_dim_size` / `_dim_lower`（309-336）

`_dim_size(d)`：`[lo,hi]`（`len>=2`）两端是数→`hi-lo+1`；`len>=1` 且末元素是数→`int`；
末元素是 str→`fold_const_extent`；裸数→`int`；裸 str→`fold_const_extent`；否则 `1`。
`_dim_lower(d)`：`[lo, ...]` 且 `lo` 是数→`int(lo)`；否则 `1`。

#### 2.5.6 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.common_blocks_ir` | `List[CppCommonBlock]` | 每个 `common_layouts` 项一个；`declaring_files` 从 layout 拷入 |
| `ctx.file_common_blocks` | `Dict[str, List[CppCommonBlock]]` | key=`file_id`；value=该文件**声明过**的块（顺序 = `common_blocks_ir` 顺序）；O(1) per-file 查询 |

#### 2.5.7 边界 / 消费方

- `_equiv_adjusted_size` 中每个 unit 用 `set_current_unit(unit_name)`（**不带 file_id**，
  137-138）——同名不同文件的 `equiv_groups` key 在这里会被按名字解析，
  `待确认`是否有跨文件同名 unit 的偏移误算。
- 消费方：`common_data_init.py`（Phase 4，`requires` 含 `common_blocks_ir`，
  `src/passes/common_data_init.py:33`）、per-file lowering（读 `file_common_blocks`）。

---

### 2.6 `BlockDataPass`

**文件**：`src/passes/blockdata_pass.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `BlockDataPass` | 29 |
| `name` | `"blockdata"` | 32 |
| `requires` | `{"hir_units", "global_symbols", "equiv_groups"}` | 36 |
| `produces` | `{"blockdata_inits"}` | 37 |
| `optional` | `False` | — |

**职责**：抽取 BLOCK DATA 的 DATA 初始化信息（`ctx.blockdata_inits`）。
一个 BLOCK DATA 单元可以声明多个 COMMON，每个 COMMON 是独立存储单元、各得一个 entry；
DATA 初始化按目标所属 COMMON 分组（`src/passes/blockdata_pass.py:6-16`）。

#### 2.6.1 `run()`（39-111）

1. `blockdata_inits = []`（40）。
2. 对每个 `hu`，只处理 `hu.kind == HirUnitKind.BLOCK_DATA`（42-44）。
3. `unit_types = self._unit_type_map(hu)`（53）——**单个 query 字段名**：BLOCK DATA
   必须自声明每个 DATA 对象类型（注释 45-52）。
4. 第一趟（64-74）建 COMMON 分组：
   `groups: List[dict] = []`；`var_to_group: Dict[str,int]`；`group_data_maps`；`group_type_maps`（59-62）。
   - 对每个 `COMMON` 声明（65）：`gidx = len(groups)`；
     对每个成员 `_member_info(sym, unit_types, ctx)` → `(vname, vtype, vdims)`；
     `common_vars.append((vname, vtype, vdims))`；`var_to_group[vname] = gidx`（66-71）；
     `groups.append({"common_name": stmt.common_name, "vars": common_vars})`，
     并给两个 map list 各 append 空 dict（72-74）。
5. `equiv_groups = ctx.equiv_groups.get((hu.file_id, hu.name), [])`（85）。
   `dims_of = self._make_dims_resolver(hu, ctx)`（86）。
   `alias_map = self._equiv_alias_map(equiv_groups, set(var_to_group.keys()), dims_of)`（87-88）。
6. 第二趟（90-95）：对每个 `HirDataStmt` 调 `_collect_hir_data(stmt, group_data_maps,
   var_to_group, alias_map, group_type_maps, self._make_target_type_resolver(unit_types, ctx))`。
7. 组装（97-108）：对每个 `gidx, group`，若 `data_inits and group["common_name"]`，
   append `{"common_name", "unit_name": hu.name or "", "file_id", "vars": group["vars"],
   "inits": data_inits, "target_types": group_type_maps[gidx], "source_file": hu.source_file or ""}`。
8. `ctx.blockdata_inits = blockdata_inits`（110）。

#### 2.6.2 EQUIVALENCE 别名路由（119-216）

`_equiv_alias_map(groups, member_names, dims_of)`（119-176）：
- 对每组 `len(group) >= 2`（147-148）；
- 对组内每个 `m`：若 `m_name in alias_map or m_name in member_names` 跳过（151-152）；
  `m_idx = _parse_indices(m)`（非数字/null 则不可路由，153-155）；
  `m_dims = dims_of(m_name)`（无则跳过，156-158）；
- 对组内其它 `cm`：`cm_name in member_names` 且非自身（159-162）；
  `cm_idx = _parse_indices(cm)`；`cm_dims = dims_of(cm_name)`（163-168）；
- `m_flat = _flat_indices(m_idx, m_dims)`；`cm_flat = _flat_indices(cm_idx, cm_dims)`；
  `base = cm_flat - m_flat + 1`；`base >= 1` → `alias_map[m_name] = (cm_name, base, m_dims)`（170-174）。

`_flat_indices(indices, dims)`（196-216）：1-based 列主序扁平下标。
从 `flat=1, stride=1` 起，对第 k 个下标：`extent = hi-lo+1`（缺维退化为 1）；
`flat += (indices[k]-lo)*stride`；`stride *= extent`。与 §2.5.3 的锚点模型同构。

`_route_target(tname, var_to_group, alias_map)`（252-271）：
`base = _target_base(tname)`（剥掉 `(…)`）；直接命中 `var_to_group` → `(gidx, tname)`；
否则查 `alias_map` → 重写为 `_alias_target(...)`；都无 → `(None, tname)`。

`_alias_target(tname, cm_name, cm_base, m_dims)`（273-294）：把 `e1`→`e(5)`、
`e1(3)`→`e(7)`（当 `e1(1) ≡ e(5)`）；数值下标经 `_flat_indices` 线性化；
非数值返回原样。

#### 2.6.3 `_member_info`（296-338）

`vtype = sym.fortran_type or default_implicit_base(vname)`（308）；
若 `vname in unit_types` 用 `unit_types[vname]`，否则查 `ctx.global_symbols.get(vname)` 的
`fortran_type`（310-317）；`CHARACTER` 时按 `cpp_type`（或 global 的）补 `*N`（319-330）；
`vdims` 由 `sym.dimensions` 逐维 `[lo, ub]`（ub 缺省 0；`dim_expr` 时 ub=0）（331-337）。

`_unit_type_map(hu)`（340-373）：遍历 `hu.body`，跳过 `is_meta` 声明（347-352）；
`vt = stmt.var_type.upper()`；`CHARACTER` → `CHARACTER*N`/`CHARACTER`（359-368）；
`INTEGER/REAL/COMPLEX/LOGICAL` 且有 `stmt.kind` → `f"{vt}*{stmt.kind}"`（369-370）；
否则 `vt`（371-372）。

#### 2.6.4 `_make_dims_resolver`（218-250）

先扫 `hu.body` 非 meta `HirDeclaration` 的 `sym.dimensions` → `dims_map`（234-242）；
`dims_of(name)` 先查 `dims_map`，再 fallback `ctx.global_symbols.get(name)`（244-249）。

#### 2.6.5 `_make_target_type_resolver`（375-397）

`type_of_target(tname)`：`base = _target_base(tname)`；`base in unit_types` → 用它；
否则 `ctx.global_symbols.get(base).fortran_type`；否则 `None`。
—— DATA 对象的**自身 Fortran 类型**是存储位模式的权威（F77 8.4），
因为 EQUIVALENCE 别名与 COMMON 成员共用存储但**不做类型转换**（注释 375-388）。

#### 2.6.6 `_collect_hir_data`（399-464）

`pairs = stmt.pairs`；空则 return（427-429）。
- **单目标多值**（`len(pairs)==1 and pairs[0].array_values`，431-438）：
  `tname`、路由、`group_data_maps[gidx][rtname] = list(p.array_values)`、`record(...)`。
- **多 pair 同目标**（`len(pairs)>1 and all(p.target == pairs[0].target)`，440-452）：
  合并所有 `array_values` 与 `value`，路由后写入。
- **否则逐个 pair**（453-464）：路由；`array_values` → 值列表；`value` → 单值。
- `record(gidx, rtname, tname)`（420-425）：`gidx is None` 则 return；
  `ftype = type_of_target(tname)`，非空则 `group_type_maps[gidx][rtname] = ftype`。

#### 2.6.7 输出形态：`ctx.blockdata_inits`

```python
List[dict]
[{
  "common_name": str,                 # HirDeclaration.common_name
  "unit_name": str,                   # hu.name or ""
  "file_id": str,                     # hu.file_id
  "vars": List[Tuple[str, str, List[List[int]]]],   # (vname, vtype, vdims)
  "inits": Dict[str, Any],            # 目标名（可能已重写为 "e(5)" 形式）→ 单值(HirExpr) 或 值列表(List[HirExpr])
  "target_types": Dict[str, str],     # 目标名 → Fortran 类型串
  "source_file": str,                 # hu.source_file or ""
}]
```

> **重点**：`inits` 的 value 保持 **HIR 表达式节点**（含 `lit_type`），以便下游区分
> HOLLERITH 与数值字面量（注释 409-414）。数组初值以「值列表」形式存储，
> 由 `BlockDataGenPass`（Phase 4）逐元素展开。

#### 2.6.8 边界 / 消费方

- 只有同时满足「有 DATA 初始化」且「有 common_name」的分组才进输出（99-100）；
  无名 COMMON 的 BLOCK DATA 初始化**不产生 entry**（`group["common_name"]` 为空会被滤掉）。
- 单成员 EQUIVALENCE 组、非数值下标、无法解析维度的别名：不可路由，保持旧行为
  （即不重写，落到 `(None, tname)`，静默丢弃）。
- 消费方：`BlockDataGenPass`（Phase 4，`src/passes/blockdata_gen_pass.py:30,105`）。

---

### 2.7 `TypeDeclPass`

**文件**：`src/passes/type_decl_pass.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `TypeDeclPass` | 30 |
| `name` | `"type-decl"` | 33 |
| `requires` | `{"hir_units", "mixed_build", "module_vars"}` | 37 |
| `produces` | `{"type_decls", "struct_defs", "interface_map", "bind_c_interface_names", "bind_c_interface_params"}` | 38-39 |
| `optional` | `False` | — |
| `__init__` | 建 `self._dc = DiagnosticCollector()`（供独立调用的「派生入口」也用同一诊断器） | 45-47 |

#### 2.7.1 `run()`（49-108）

1. `self._dc = DiagnosticCollector()`（50）。
2. 初始化四个累计容器：`type_decls`、`all_struct_defs`、`interface_map`、`bind_c_names`、`bind_c_params`（51-55）。
3. **ABI struct 布局权威**（57-68）：
   - `abi_struct_names = self._module_var_struct_names(ctx)`（67，见 §2.7.5）。
   - `abi_struct_names = self._struct_nested_closure(ctx, abi_struct_names)`（68，见 §2.7.6）。
   - 语义（注释 57-66）：被**模块级变量**（直接或经嵌套成员）使用的 struct 是跨单元共享的，
     其字段偏移必须镜像 Fortran ABI（`mixed_build=True` 映射），**与 session 模式无关**；
     仅被 unit-local 变量引用的 struct 保持 session 布局（`ctx.mixed_build`）。
4. 逐个顶级 `hu`（76）：
   - `self._iface_return_types = {}`（77）→ `self._collect_iface_return_types(hu)`（78）
     —— **per-unit 重建**（注释 73-75：interface 结果类型是 UNIT-scoped）。
   - `file_flags = flags_for_file(ctx, hu.file_id)`（79）；
     `flags = TypeMappingFlags(int_width, real_width, compiler, mixed_build=ctx.mixed_build)`（80-83）。
   - `key = (hu.file_id, hu.name)`（84）；`declared = self._scan_hir_unit_decls(hu, flags)`（85）。
   - `if declared: type_decls[key] = declared`（87-88）。
   - `file_structs = self._collect_hir_structs(hu, flags, abi_struct_names, ctx)`（91-92）；
     非空则 `all_struct_defs.setdefault(hu.file_id, []).extend(file_structs)`（93-97）。
   - `self._collect_hir_interfaces(hu, interface_map, bind_c_names, bind_c_params)`（100-101）。
5. 写 ctx：`type_decls`（103）、`struct_defs = all_struct_defs`（104）、`interface_map`（105）、
   `bind_c_interface_names = bind_c_names`（106）、`bind_c_interface_params = bind_c_params`（107）；
   返回 success + `self._dc`（108）。

> **`key` 的大小写**：`key = (hu.file_id, hu.name)`（84）用的是 **`hu.name` 原样**，
> 而 `DeclResolutionPass` 消费时 `gs.set_current_unit(uname, file_id=...)`（`decl_resolution.py:63`）
> 内部会 lower —— 故不破裂，但两处拼写不同，`待确认`是否应统一。

#### 2.7.2 `_scan_hir_unit_decls` / `_scan_hir_body`（110-183）

`_scan_hir_unit_decls(hu, flags)`（110-129）：
- `declared: Dict[str, Optional[CppType]] = {}`；`self._scan_hir_body(hu.body, declared, flags)`（122-123）。
- 对 `hu.contains` **递归**取 child 的 `declared`，**只补父级缺失的键**
  （`if k not in declared`，124-128）。
- 值可为 `None`（裸 DIMENSION/meta 声明），该 `None` 有意义：它抑制 child merge（注释 113-121）。

`_scan_hir_body(body, declared, flags)`（131-183）：
- 非 `HirDeclaration` 跳过（134-136）。
- **`var_type.upper() == "PROCEDURE"`**（152-163）：从 `stmt.attributes` 找
  `"PROCEDURE(iface)"`（154-157），对每个 `sym` 写
  `declared[vname] = self._procedure_decl_type(iface_name, flags)`（158-162）；`continue`。
  - `_procedure_decl_type`（185-201）：`self._iface_return_types.get(iface_name)` → `None` 或
    `_decl_type_for_alias(ft, flags)`（203-208：`FortranType.from_decl(ft, 0, 0)` → `fortran_to_cpp_type`）。
- `stmt.is_meta and var_type != "DIMENSION"` → 跳过（165-166）。
- `effective_vt = "" if var_type == "DIMENSION" else var_type`；
  `has_explicit_type = effective_vt not in ("",)`（168-169）。
- 对每个 `sym`（171）：
  - `ft = sym.fortran_type if (has_explicit_type and sym.fortran_type) else effective_vt`（175-176）。
  - `new_type = self._decl_type_for(sym, ft, stmt.kind, stmt.length, flags)`（178-179）。
  - `dims = sym.dimensions`；`if dims and new_type is not None: new_type = self._wrap_decl_dims(new_type, dims)`（180-181）。
  - `self._merge_declared_type(declared, vname, new_type, dims, has_explicit_type)`（182-183）。

#### 2.7.3 `_decl_type_for`（210-227）——**声明→CppType 的规则**

| 输入 | 输出 | 行 |
|---|---|---|
| `not ft` | `None` | 214-215 |
| `ft.startswith("CHARACTER")` | `char_len = sym.cpp_type.length if hasattr else (0 if cl else 1)`；`isinstance(int) and >0` → `CppStringType(length=char_len)`；否则 `CppStringType(length=0)` | 216-221 |
| `ft.upper().startswith("TYPE(") and endswith(")")` | `CppNamedType(name=ft[5:-1].strip().lower())` | 222-225 |
| 其它 | `FortranType.from_decl(ft, kind, length if not cl else -1)` → `fortran_to_cpp_type(ft_obj, flags)` | 226-227 |

其中 `cl = sym.is_assumed_char`（213）。**DERIVED TYPE 名被小写化**（225），
以匹配 `HirStructureDef` 名（注释 222-224）。

`_wrap_decl_dims(new_type, dims)`（229-256）：每维
`ub = str(d.upper) 或 d.dim_expr 或 "0"`；`lb = str(d.lower) 或 "1"`；
**符号上界且下界≠1 时 extent 写成 `"(ub)-(lb)+1"`**（246-249，F2018 8.5.8.3）；
`is_assumed = d.upper is None and (not d.dim_expr or d.dim_expr == "*")`（253-254）；
返回 `CppArrayType(element_type=new_type, extents, lower_bounds, is_assumed_size)`。

`_merge_declared_type`（258-292）：
- `existing is None` → 直接写（264-266）；`new_type is None` → 不动（267-268）。
- **无显式类型 + 新类型是数组 + 已有非数组且有 dims** → 用 `existing` 作 element 重包数组（269-287）。
- **有显式类型 + 已有是数组 + 无 dims** → 不动（288-290）。
- **有显式类型** → 覆盖（291-292）。

#### 2.7.4 `_collect_hir_structs`（294-364）——**struct 布局**

- 遍历 `hu.body` 中 `HirStructureDef`（307-309）。
- `sflags = flags`；若 `not flags.mixed_build and stmt.name.lower() in abi_struct_names`
  → `sflags = TypeMappingFlags(..., mixed_build=True)`（310-316）。
- `resolve_bound = self._bound_resolver(ctx, hu)`（322，见 §2.7.7）。
- 定义 `_diagnose(mname, bound, detail)`（324-345）：`self._dc.error(E_CODEGEN_TYPE, ...,
  SourceLocation(file=hu.source_file or ''))` —— 无法折叠的 header-scope bound 是
  **ERROR**，不是 warning（注释 326-338，Compiler Invariant 8）。
- `members = [cpp_member for cpp_member in (derived_type_member_to_cpp_member(
  m, sflags, resolve_bound, diagnose=_diagnose) for m in stmt.members) if cpp_member is not None]`（351-358）
  —— **返回 `None` 的成员被丢弃**（注释 347-350）。
- `result.append(CppStructDef(name=stmt.name, members=members))`（359）。
- 递归 `hu.contains`（361-363）。

#### 2.7.5 `_module_var_struct_names`（441-462）

遍历 `ctx.module_vars.values()` 里每个 `info_list` 的 `info.get("cpp_type")`，
`_walk` 递归收集 `CppNamedType.name.lower()`（`CppArrayType` 则下钻 element）。
—— 读的是 `ctx.module_vars` 权威，**不重新从 HIR 推导**（注释 443-448）。

#### 2.7.6 `_struct_nested_closure`（464-502）

`_collect_struct_nesting`（489-502）建 `{struct_name_lower: [嵌套的 TYPE(x) 成员名 lower]}`
（`vt.startswith("TYPE(")`，496-499）；`_struct_nested_closure` 对 seed 做传递闭包（477-487）。

#### 2.7.7 `_bound_resolver`（383-439）

两个权威，按序：
1. `ctx.global_symbols`（module-scope PARAMETER，`get` 无需 current unit）；
2. unit 自身的 PARAMETER 声明 —— `collect_unit_param_decls([hu])`（`src/hir/params.py`，
   注释 383-402 说明 TypeDeclPass 是 pass 14，而 param-collect 是 pass 33，
   所以 unit-local PARAMETER 此时还不在符号表）。
`resolve(name)`：先 gs（要求 `is_parameter`，`_fold_int` 可折）；再 unit_params
逐 `decl.variables` 找同名，`_fold_int`。只折**整型 PARAMETER**，其它返回 `None`（419-437）。
`_fold_int(value, gs)`（366-381）：int 直接返回；否则 `eval_kind_constant`。

#### 2.7.8 `_collect_iface_return_types`（504-517）

遍历 `hu.body` 中 `HirInterfaceBlock` 的 `stmt.proc_return_types`，
`self._iface_return_types[proc.lower()] = ft`；递归 contains。

#### 2.7.9 `_collect_hir_interfaces`（519-549）——**interface_map / bind_c_* 的形态**

对每个 `HirInterfaceBlock`（524-525）：
- `stmt.bind_c_names` 的 `proc → cname` → `bind_c_names[proc] = cname`（527-528）。
- `stmt.bind_c_params` 的 `proc → params` → `bind_c_params[proc] = params`（529-530）。
- 若 `stmt.name and stmt.procedures` → `result[stmt.name] = stmt.procedures`（531-532）。
- `elif stmt.procedures`（无名 interface，533-546）：**只登记 BIND(C) 过程**
  （`p.lower() in stmt.bind_c_names`）→ `result.setdefault(p, []).append(p)`（544-546）。
  普通显式 interface 不进程 `interface_map`（保持 Fortran ABI，注释 534-544）。
- 递归 contains（547-549）。

#### 2.7.10 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.type_decls` | `Dict[Tuple[str,str], Dict[str, Optional[CppType]]]` | key=`(file_id, hu.name)`（顶级 unit，含其 contains 子程序的声明合并）；value=`{var_name_lower: CppType 或 None}`（None = meta/裸 DIMENSION） |
| `ctx.struct_defs` | `Dict[str, List[CppStructDef]]` | key=`file_id`；value=该文件所有 `CppStructDef`（含 contains 递归） |
| `ctx.interface_map` | `Dict[str, List[str]]` | key=generic interface 名（或 BIND(C) proc 名）；value=具体过程名列表 |
| `ctx.bind_c_interface_names` | `Dict[str, str]` | `proc → C 符号名` |
| `ctx.bind_c_interface_params` | `Dict[str, list]` | `proc → [(param, cpp_type_str, is_value), ...]`（见 `src/passes/infrastructure.py:224`） |

#### 2.7.11 边界 / 消费者

- struct 成员 bound 不可折 → `E_CODEGEN_TYPE` 错误 + 丢弃该成员（339-358）。
- 消费方：`15 DeclResolutionPass`（`type_decls`）、`CrossFileIncludePass`（Phase 3，
  `struct_defs`/`type_decls`/`interface_map`，`src/passes/cross_file.py:106-107`）、
  `GenericInterfaceResolvePass`（Phase 3，`interface_map`）、`call_hir.py:451,582`
  （`interface_map` + `bind_c_interface_names`）。

---

### 2.8 `DeclResolutionPass`

**文件**：`src/passes/decl_resolution.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `DeclResolutionPass` | 42 |
| `name` | `"decl-resolution"` | 50 |
| `requires` | `{"global_symbols", "type_decls", "implicit_types", "module_vars", "external_module_use"}` | 54-55 |
| `produces` | `{"global_symbols", "module_vars", "external_module_use"}` | 56-57 |
| `optional` | `False` | — |

**职责**：把 `type_decls` / `implicit_types` 合并进每个 scoped `HirSymbol`，
写出最终 `cpp_type`、`cpp_name`、`init_value_str`。之后 `_lower_hir_decl` 只需做
「琐碎的 CppVarDecl 发射」（模块 docstring `src/passes/decl_resolution.py:1-9`）。

#### 2.8.1 `run()`（545-574）——**顺序即依赖**

```
gs = ctx.global_symbols
if not gs: return success              # 547-548
_merge_type_decls(gs, ctx.type_decls)  # 554
_merge_implicit_types(gs, implicit_types)  # 555
_set_cpp_names(gs)                     # 558
_fix_array_extent_names(gs)            # 559
_wrap_array_types(gs, ctx)             # 560
_recompute_expr_extents(ctx)           # 561
_wrap_untyped_arrays(gs, ctx)          # 562
_wrap_cray_pointee_types(gs, ctx)      # 563
_wrap_f90_pointer_types(gs)            # 564
_sync_module_var_types(gs, ctx)        # 569
_fold_module_array_extents(gs, ctx)    # 570
_mark_local_inline_arrays(gs, ctx)     # 571
_mark_param_array_globals(gs)          # 572
```

顺序是硬约束（注释 565-570 说明 `_sync_module_var_types` 必须在 `_wrap_array_types`
之后；`_wrap_f90_pointer_types` 注释 354-360 说必须在 array wrapping 之后）。

#### 2.8.2 各步算法

**`_merge_type_decls`（59-72）**：对 `type_decls.items()` 的 `(file_id, uname)`：
`gs.set_current_unit(uname, file_id=file_id or "")`；
对每个 `(vname, cpp_type)`：`sym = gs.get(vname)`；若 `cpp_type is not None and sym.cpp_type is None`
→ 赋；`if not sym.cpp_name: sym.cpp_name = safe_ident(vname)`。

**`_merge_implicit_types`（74-87）**：同上，但 `sym.cpp_type is None` 就赋（67 vs 83 的差别：
type_decls 只在 sym 无类型时补，implicit 同）。

**`_set_cpp_names`（89-103）**：逐 `gs.items_each_scope()` 遍历——
`sym.cpp_name = safe_ident(sym.cpp_name or vname)`；
若 `vname.upper() in FORTRAN_INTRINSIC_TO_C or in INTRINSIC_NAMES` 且 `cpp_name` 不以 `_` 结尾
→ 追加 `_`（100-103）。**逐 scope 遍历**的理由（注释 91-96）：合并视图会让被同名遮蔽的符号
拿不到转义。

**`_fix_array_extent_names`（105-134）**：逐 scope，`gs.set_current_unit(_unit or None)`；
对 `CppArrayType.extents` 每项 `_resolve_dim_expr(_ext, gs)`（28-38：`gs.get(dim_expr.lower()).cpp_name`
或原样），不同则**就地改**（126-133）。就地改的理由：`SymbolCollectorPass` 把 gs 符号和
HirDeclaration 的 `HirSymbol.cpp_type` 指向**同一对象**，拷贝会让声明侧孤立（注释 120-125）。

**`_wrap_array_types`（136-196）**：逐 scope，`sym.is_array and sym.dimensions and sym.cpp_type`：
- 非 `CppArrayType` → `array_layout(sym.dimensions, gs)` 后包一层（147-154）。
- 已是 `CppArrayType`：算 `is_assumed_shape`（`dim_expr == ":"`）、`is_assumed_size`（`"*"`）、
  `lbs`（159-161）；若 `has_expr_bounds`（任一维 `upper is None and upper_expr is not None`
  或 `lower is None and lower_expr is not None`）→ 重算 extents 并**就地**写回共享对象（171-184）；
  否则若形状 flag 或 `lbs` 变了 → **新建** `CppArrayType`（185-194）；否则只更新 `lower_bounds`（195-196）。

**`_recompute_expr_extents`（198-250）**：**不走 `items_each_scope`，而是走 HIR 树**
（`_iter_decl_symbols`，252-268，递归 `hu.contains`、跳过 `is_meta`），
以便到达「被 name-keyed scope 表丢失的孤儿符号」（注释 198-224 记录
`schkee.F` 与 `schkee_64.F` 同名 `PROGRAM SCHKEE` 的实测）。对 expression-bound 数组
用 `array_layout` 重算，收尾 `ctx.global_symbols.set_current_unit(None)`（250）。

**`_wrap_untyped_arrays`（270-298）**：`is_array and dimensions and cpp_type is None and fortran_type`
→ `fortran_to_cpp_type(FortranType.from_decl(sym.fortran_type, 0, 0), flags)`；非 void 才包数组。
（kind 传 0 是「default kind」哨兵，注释 283-288。）

**`_wrap_cray_pointee_types`（300-352）**：遍历 `gs.items()`（注意：**这里用 `items()` 合并视图**，
非 `items_each_scope`）；`is_cray_pointee and cray_pointer_name` 且**有真实维度**
（任一 `d.upper is not None and d.upper > 0`）才包成 `CppArrayType`；extent 逐维按
`d.upper-lo+1` / `dim_bound_to_str(upper_expr)` / `dim_expr` 计算；标量 pointee 保持原类型。

**`_wrap_f90_pointer_types`（354-378）**：`gs.items()`；`is_f90_pointer and cpp_type is not None
and not is_cray_pointee`：数组 pointer → `CppTemplateType(kind=KIND_PTR_ARRAY,
name=ptr_array_type_name(elem_str))` 并 `is_array=False; dimensions=[]`（370-374）；
标量 pointer → `CppTemplateType(kind=KIND_SCALAR_PTR, name=scalar_ptr_type_name(elem_str))`（376-378）。

**`_sync_module_var_types`（380-409）**：对 `ctx.module_vars` 每个 `mname, entries`：
`gs.set_current_unit(mname)`；`sym = gs.get(vname)`；`sym.cpp_type is not None` →
`entry["cpp_type"] = sym.cpp_type`。

**`_fold_module_array_extents`（411-543）**：见 §2.8.3。

**`_mark_param_array_globals`（576-614）**：`items_each_scope()`；
`sym.is_parameter and sym.is_array` 且 `CppArrayType` 有 extents 且
`not _array_shape_is_compile_time(ct)` → `ct.is_c_array = True`。
—— 让「PARAMETER 数组是裸 C 数组」这一事实记录在它所属的类型上，读者不必再推导
（注释 576-596，实测 bug `gap_param_array_subscript`）。

**`_mark_local_inline_arrays`（616-681）**：见 §2.8.4。

#### 2.8.3 `_fold_module_array_extents`（411-543）——**单一声明、两份快照**

背景（注释 411-453）：模块数组的 bound 可能引用 USE-imported PARAMETER
（`CHARACTER(8) :: ELMTYP(METYPE)`、`WRT_BUG(0:MBUG-1)`）。必须做两件事：
1. **替换** PARAMETER 为其值；
2. **折叠**结果为常量表达式（`(10 - 1)-(0)+1` → `10`），因为
   `_array_shape_is_compile_time`（唯一 shape 权威）只接受纯整数。

`_substitute(text, scope)`（458-486）：`gs.set_current_unit(scope)`；对 text 里每个标识符
（`re.findall(r'[A-Za-z_]\w*', text)`），`gs.get(name)`，要求 `is_parameter` 且
`init_value` 是 `HirLiteral` 且其 `value` 是纯数字 → `re.sub` 成该值。
（注释 463-468：值在 `init_value`，**不在** `init_value_str`。）

`_folded(ct, scope)`（488-520）：非 `CppArrayType` 或无 extents → `None`；
对每个 extent：`"0"` 与 `"(0)-(0)+1"` 是**未知 extent 标记**，原样保留（497-503）；
否则替换 + `fold_const_extent`；无变化 → `None`；有变化 → 新 `CppArrayType`
（保留 `element_type/lower_bounds/is_c_array/is_assumed_*/view_base`）。

两份快照的刷新（522-542）：
- `ctx.module_vars`：`new = _folded(entry.get("cpp_type"), mname)`，非空则写回（522-526）。
- `ctx.external_module_use`：先按 `info["module"]`（owner）从符号表**重读**声明的 `cpp_type`
  （531-539），再 `_folded(info.get("cpp_type"), owner)`（540-542）。
  —— 只折第一份会造成 defining header 与 using header 对同一符号不一致（注释 431-449）。

#### 2.8.4 `_mark_local_inline_arrays`（616-681）

1. 建 `rank_map`：`((unit or "").lower(), sym.name.lower()) -> len(sym.dimensions)`
   （keyed by `(unit, name)`，因为名字不能单独标识作用域，注释 638-642）。
2. `_rank_of(ulow, name_lower)`（644-645）。
3. `whole = names_used_whole(ctx.hir_units or [], _rank_of)`（647）；空则 return（648-649）。
4. 对 `items_each_scope()` 每个 `sym`（650）：
   - 要求 `sym.is_array and isinstance(sym.cpp_type, CppArrayType)`（651-652）。
   - **排除**：`is_dummy / is_common / is_parameter / is_cray_pointee / is_equivalence`
     或 `init_value is not None` 或 `storage_class not in ("", "LOCAL")`（653-657）。
   - **元素类型必须是 `CppFundamentalType`**（数值/逻辑）（676-677）。
     注释 658-675 说明 CHARACTER 元素（需要动态长度 `resize_each`，只有 `arr` 有）
     与派生类型元素（`-finit-derived` 是另一个开关）都必须排除。
   - `sym.name.lower() in whole.get((unit or "").lower(), ())` → 跳过（678-679）。
   - 全通过 → `sym.cpp_type.local_inline_storage = True`（680）。
   —— 这是「编译期形状且从不整数组使用」的 body-local 数组可用
   inline storage `f2c::farrs` 的标记（§0.5(d) 的 `local_inline_storage` 字段）。

#### 2.8.5 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.global_symbols` | 原对象 | 每个 `HirSymbol` 的 `cpp_type` / `cpp_name` 定案；就地改 `CppArrayType`（extents/lower_bounds/is_*）与 `local_inline_storage`/`is_c_array` |
| `ctx.module_vars` | 原对象 | `entry["cpp_type"]` 刷新（元素类型 + 形状折叠） |
| `ctx.external_module_use` | 原对象 | `info["cpp_type"]` 刷新（同上） |

> 注：`produces` 未声明 `type_decls`/`implicit_types`，符合实际——它只读这两者。

#### 2.8.6 边界 / 消费方

- `gs` 为假（空）时直接 return（547-548）。
- 消费方：表达式 lowering（读 `global_symbols` 的 `cpp_type`/`cpp_name`）、
  声明 lowering（`stmt_hir._decl_emit_var`）、Phase 4 的模块全局发射（读 `module_vars`）。

---

### 2.9 `ParamTypeResolutionPass`

**文件**：`src/passes/param_resolution.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `ParamTypeResolutionPass` | 24 |
| `name` | `"param-type-resolution"` | 31 |
| `requires` | `{"hir_units", "global_symbols", "implicit_types"}` | 35 |
| `produces` | `{"hir_units"}` | 36 |
| `optional` | `False` | — |

**职责**：lowering 之前把每个 `HirParam.cpp_type` 解析好，避免
`LowerToCppIRPass` 做多级类型回退（模块 docstring）。

#### 2.9.1 `run()`（38-51）

1. `h_units = ctx.hir_units or []`；`gs = ctx.global_symbols`；`impl_types = ctx.implicit_types or {}`（39-41）。
2. 对每个 `hu`：`self._resolve_unit_tree(hu, hu.file_id, gs, impl_types, ctx)`（46-48）。
3. `gs.set_current_unit(None)`（50）。

#### 2.9.2 `_resolve_unit_tree`（53-73）——递归

`gs.set_current_unit(hu.name.lower(), host_name=host_name, file_id=hu.file_id or "")`（68-69）；
`_resolve_unit_params(hu, file_id, gs, impl_types, ctx)`（70）；
对 `hu.contains` 递归，`host_name=hu.name.lower()`（71-73）。理由（注释 53-67）：
module→subprogram→internal 三层嵌套的最内层 dummy 若漏解，其 lambda 的 void* 解引用块为空。

#### 2.9.3 `_collect_declared_param_types`（105-133）

遍历 `hu.body` 中 `HirDeclaration`（117-119）：
- `stmt.var_type == 'EXTERNAL'` → 跳过（123-124，EXTERNAL 是过程指针，由步骤 3 解析成 void*）。
- 对每个 `sym`：若非 void `cpp_type` → `_collect_cpp_type_decl(...)`（127-128）；
  `elif sym.fortran_type` → `_resolve_fortran_type_decl(...)`（129-131）。
返回 `{var_name_lower: CppType}`。

`_collect_cpp_type_decl`（135-194）：`dt = sym.cpp_type`（None 直接 return，145-146）；
若 `sym` 自身无数组属性，从 `gs.get(vname)` 补（152-156）；
- 需要包数组且 dt 非数组 → `array_layout(dims, gs)` 后包（158-167）；
- dt 已是数组 → 设 `is_assumed_shape`/`is_assumed_size`（170-173）、`lower_bounds`（174-179）；
  extent 名字替换为 `cpp_name`（180-193，变了才新建）。
最后 `declared_types[vname] = dt`（194）。

`_resolve_fortran_type_decl`（75-103）：`FortranType.from_decl(sym.fortran_type, stmt.kind, stmt.length)`
→ `fortran_to_cpp_type`；void → `None`；有维度 → `array_layout` 包 `CppArrayType`。

#### 2.9.4 `_resolve_one_param`（231-273）——**7 级优先链**

按序（`hp` 是 `HirParam`，`pname = hp.name.lower()`，`gs_sym = gs.get(pname)`）：

| 级 | 条件 | 赋值 | 行 |
|:--:|---|---|---|
| 1 | `declared_types.get(pname)` 非空 | `hp.cpp_type = dt`；若 `gs_sym.is_f90_pointer and cpp_type is not None` 则用 `gs_sym.cpp_type`（覆盖） | 240-247 |
| 2 | `gs_sym.is_array and gs_sym.dimensions` | `_resolve_array_param(...)` | 250-252 |
| 3 | `_is_void_ptr_param(...)` | `CppFundamentalType("void", 0)` | 254-257 |
| 4 | `gs_sym` 且 `cpp_type` 非 void | `gs_sym.cpp_type` | 261-263 |
| 5 | `unit_implicit.get(pname)` 非空 | `hp.cpp_type = imp_type` | 266-269 |
| 6 | 兜底 | `default_implicit_cpp_type(pname, int_width, real_width)` | 272-273 |

`_is_void_ptr_param(pname, gs_sym, gs)`（196-207）：`gs_sym.is_external` 为真，
或 `gs.lookup_current(pname).used_as_function` 为真。

`_resolve_array_param`（209-229）：element 取 `gs_sym.cpp_type`（解包数组）或
`default_implicit_cpp_type`；`array_layout(gs_sym.dimensions, gs)` 包 `CppArrayType`。

#### 2.9.5 `_resolve_unit_params`（275-298）

1. `declared_types = self._collect_declared_param_types(hu, gs, ctx)`（280）。
2. `unit_implicit = impl_types.get((file_id, hu.name.lower()), {})`（283）。
3. 对 `hu.params` 每个 `hp` 调 `_resolve_one_param`（286-287）。
4. **对 `hu.entries` 的每个 `entry.params` 也调 `_resolve_one_param`**（295-298）——
   ENTRY 的 dummy（如 `ENTRY A42K8(A,B,KC)` 的 `CHARACTER*8 KC`）必须一并解析，
   否则调用方不知道要传隐藏长度槽（注释 289-294）。

#### 2.9.6 输出 / 消费方

`produces = {"hir_units"}`：就地把 `hu.params[i].cpp_type` 与
`hu.entries[].params[j].cpp_type` 写好。消费方：`LowerToCppIRPass`（Phase 4）。
注意 `run` 里**用 `hu.file_id`**（47）而 `_resolve_unit_tree` 内部又用 `hu.file_id`（69）
—— 二者一致，无 `file_id` 缺失问题。

---

### 2.10 `FormatCollectorPass`

**文件**：`src/passes/format_collector.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `FormatCollectorPass` | 70 |
| `name` | `"format-collector"` | 80 |
| `requires` | `{"hir_units"}` | 84 |
| `produces` | `{"format_labels"}` | 85 |
| `optional` | `False` | — |

#### 2.10.1 `_labels_key(file_id, unit_name)`（24-38）

`return ((file_id or ""), (unit_name or "").lower())`。
注释（`src/passes/format_collector.py:31-37`）解释：语句标签属于**可执行程序单元**
（F2018 6.2.5），两个文件各定义一个 `SCHK1` 是两个不同作用域；
只按 unit name 键会让后者的 `9999` 覆盖前者（实测：`sblat2.f` 的 `A10` 被 `sblat3.f` 的 `A11` 取代）。

#### 2.10.2 `run()`（87-101）

对每个 `hu`：
- `unit_labels: Dict[int, str] = {}`（91）；`self._scan_hir_body(hu.body, unit_labels)`（92）；
- `for child in hu.contains: self._scan_hir_body(child.body, unit_labels)`（93-94）
  —— **只扫一层 contains**（非递归）。`待确认`更深的嵌套 FORMAT 是否漏。
- 非空则 `format_labels[_labels_key(hu.file_id, hu.name)] = unit_labels`（95-98）。
`ctx.format_labels = format_labels`（100）。

#### 2.10.3 `_scan_hir_body`（103-120）

- 遍历 `body` 中 `HirStmt`（105-106）。
- `HirFormat`（108-115）：`label = stmt.label`；非空则取 `stmt.format_string`；
  若 `stmt.string_lits` 是 list 且 `len >= 2` → `_merge_adjacent_strings(fmt_str, str_lits)`；
  `result[label] = fmt_str`。
- 对 `_STMT_BODY_ATTRS`（= `CONSTRUCT_BODY_ATTRS`，行 21）每个 attr，
  值是 list 则递归（116-120）。

`_merge_adjacent_strings`（41-67）：把 `'abc' 'def'` 合并为 `'abcdef'`
（相邻两字面量之间只有空白时），避免 C++ 宏 token 问题（模块 docstring 1-9）。

#### 2.10.4 输出形态：`ctx.format_labels`

```python
Dict[Tuple[str, str], Dict[int, str]]
# key = (file_id or "", unit_name.lower())
# value = {int label: format string}    ← 注意内层 key 是 int（基础设施注释 226-233）
```

#### 2.10.5 边界 / 消费方

- 只有 `label` 非空的 `HirFormat` 才登记（111）。
- 消费方：I/O lowering（通过 `LowerContext.format_labels`，
  见 `src/passes/infrastructure.py:225-234` 注释）。

---

### 2.11 `NamelistResolvePass`

**文件**：`src/passes/namelist_resolve_pass.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `NamelistResolvePass` | 20 |
| `name` | `"namelist-resolve"` | 30 |
| `requires` | `{"hir_units"}` | 32 |
| `produces` | `set()`（空集） | 33 |
| `optional` | `False` | — |

> **重要**：`produces` 是**空集**，因为它**不写任何 ctx 字段**——
> 只**就地修改 HIR**（给 `HirIoStmt.namelist_vars` 赋值），这是符合
> `PassContext` 「no dynamic ctx.xxx」声明的（§0.4）。`docs/reference/passes.md:32`
> 也把它记为 `prod = —`。

#### 2.11.1 `run()`（35-46）

对每个 `hu`：
- `nml_groups: Dict[str, List[str]] = {}`（37）；
- `self._collect_groups(hu.body, nml_groups)`（38）；
- `for child in hu.contains: self._collect_groups(child.body, nml_groups)`（39-40）；
- `self._resolve_groups(hu.body, nml_groups)`（42）；
- `for child in hu.contains: self._resolve_groups(child.body, nml_groups)`（43-44）。
返回 success。

#### 2.11.2 `_collect_groups`（48-57）

遍历 body：`HirDeclaration and stmt.var_type == "NAMELIST"`（50-53）：
`group_name = stmt.common_name.lower()`；
`var_names = [v.name for v in stmt.variables if isinstance(v, HirSymbol)]`；
`result[group_name] = var_names`。
再对 `_STMT_BODY_ATTRS` 每个 attr 的 list 递归（54-57）。
—— **组名借用 `stmt.common_name` 字段**（NAMELIST 声明复用了 `common_name`）。

#### 2.11.3 `_resolve_groups`（59-68）

遍历 body：`HirIoStmt and stmt.nml_group`（61）：
`group_key = stmt.nml_group.lower()`；在 `nml_groups` 中则
`stmt.namelist_vars = list(nml_groups[group_key])`（62-64）。
再对 `_STMT_BODY_ATTRS` 递归（65-68）。

#### 2.11.4 输出 / 消费方

`HirIoStmt.nml_group: str` 与 `HirIoStmt.namelist_vars: List[str]`
（`src/hir/nodes.py:797-798`）。消费方：I/O lowering。

#### 2.11.5 边界

- 只扫一层 `contains`（39-44）。
- `nml_group` 查不到的组静默保留空 `namelist_vars`。

---

### 2.12 `CrossFileMapPass`

**文件**：`src/passes/cross_file_map.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `CrossFileMapPass` | 26 |
| `name` | `"cross-file-map"` | 30 |
| `requires` | `{"hir_units"}` | 33 |
| `produces` | `{"func_def_file", "file_id_to_header"}` | 34 |
| `optional` | `False` | — |

#### 2.12.1 `run()`（36-112）

1. `func_def_file: Dict[str, Set[DefSite]] = {}`、`file_id_to_header`、`seen_files`（62-64）。
2. **头文件路径权威**（74-78）：
   `from src.output_layout import assign_dirs`；
   `units = [hu for hu in ctx.hir_units if hu.source_file]`；
   `subdirs = assign_dirs([Path(hu.source_file) for hu in units], ctx.tree_roots or None)`。
   —— 注释（66-73）说明：include 拼写必须与 emitter 写文件位置**同规则**
   （各源文件在自己 tree root 下的相对路径）；从「共同父目录取最后一段」会
   在多级 tree 下拼错（`EMG/EMG1/x.h` vs 构建里的 `EMG1/x.h`）。
3. 对每个 `hu`（80）：
   - `fid = hu.file_id`；首次见（`fid and fid not in seen_files`）(81-83)：
     `seen_files[fid] = hu.source_file`；
     `parent = subdirs.get(Path(hu.source_file).resolve(), '')`（85-87）；
     `base = os.path.splitext(os.path.basename(hu.source_file))[0]`（88）；
     `header = f"{parent}/{base}.h" if parent else f"{base}.h"`；`file_id_to_header[fid] = header`（89-90）。
   - **注册 unit 名**（92-99）：`hu.kind in (PROGRAM, SUBROUTINE, FUNCTION, MODULE)` 且
     `hu.name` → `func_def_file.setdefault(hu.name.lower(), set()).add(DefSite(fid, module_child=False))`。
   - **注册 ENTRY 名**（101-105）：`module_child=False`。
   - `self._scan_contains(hu, fid, func_def_file)`（108）。
4. 写 ctx（110-111）。

#### 2.12.2 `_scan_contains(hu, fid, func_def_file, owner_module="")`（114-134）

- `owner = owner_module or (hu.name or "").lower()`（125）。
- 对 `hu.contains` 每个 `child`：`child.name` 非空 →
  `DefSite(fid, module_child=True, owner_module=owner)`（127-129）；
  `child.entries` 同样（130-133）；
  递归 `_scan_contains(child, fid, func_def_file, owner)`（134，**owner 不换**）。
  —— 嵌套 CONTAINS 继承**所属模块**名，而非直接父名（注释 117-123）。

#### 2.12.3 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.func_def_file` | `Dict[str, Set[DefSite]]` | key=名字 lower；value=**所有**定义它的 `DefSite`（不再是单个 file_id——注释 40-61 记录旧「最后写入胜」导致 4 类错误） |
| `ctx.file_id_to_header` | `Dict[str, str]` | key=file_id；value=`"<dir>/stem.h"`（`<dir>` 是该文件在其 tree root 下的相对目录；root 处为裸 `stem.h`） |

#### 2.12.4 边界 / 消费方

- 消费方：`CrossFileIncludePass`（Phase 3，`src/passes/cross_file.py:106`）、
  `ForwardDeclPass`（Phase 3，见 `passes.md:44`）。
- `hu.source_file` 为空时不参与 `assign_dirs`（76）。

---

### 2.13 `CharLenPass`

**文件**：`src/passes/char_len.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `CharLenPass` | 23 |
| `name` | `"char-len"` | 26 |
| `requires` | `{"global_symbols", "hir_units"}` | 30 |
| `produces` | `{"assumed_char_params", "assumed_char_returns", "global_symbols", "hir_units"}` | 31 |
| `optional` | `False` | — |

#### 2.13.1 `run()`（33-49）

1. `result: Dict[str, List[int]] = {}`；`char_returns: Set[str] = set()`；`gs = ctx.global_symbols`（34-36）。
2. `for hu in ctx.hir_units: self._scan_units(hu, result, char_returns, gs)`（38-39）。
3. `ctx.assumed_char_params = result`；`ctx.assumed_char_returns = char_returns`（41-42）。
4. 对每个 `char_returns` 的名字：`if func_name in gs: gs[func_name].is_assumed_char = True`（45-47）。

#### 2.13.2 `_scan_units`（79-87）——递归

`if hu.kind in (SUBROUTINE, FUNCTION)`：`_scan_unit`、`_scan_entries`、`_scan_return`（82-85）；
再对 `hu.contains` 递归（86-87）。

#### 2.13.3 判定规则

- **参数**：`_scan_unit`（96-106）：
  `param_index = _build_param_index(hu.params)`（= `{param_name_lower: index}`，123-130）；
  `assumed = _find_assumed_char_params(hu.body, param_index)`（103）；
  非空 → `result[uname] = sorted(set(assumed))`；`_mark_params(hu.params, assumed, gs)`（104-106）。
- `_find_assumed_char_params(body, param_index)`（132-152）：语句满足
  `isinstance(HirDeclaration)`、`var_type.upper() == "CHARACTER"`、**`stmt.length == -1`**
  （144-146）时，其 `stmt.variables` 里名字在 `param_index` 中的，收集其 index。
  —— **`CHARACTER*(*)` 由 `HirDeclaration.length == -1` 标识**（AST→HIR 归一化，注释 137-139）。
- **ENTRY**：`_scan_entries`（108-121）：对每个 `entry`，用 `entry.params` 建索引，
  但用**父 unit 的 body**（`hu.body`）找 assumed（118）；命中 → `result[ename] = ...`；
  `_mark_params(entry.params, eassumed, gs)`。
- **返回**：`_scan_return(hu, char_returns)`（89-94）：`hu.kind == FUNCTION` 且
  `isinstance(hu.return_type, CppStringType)` 且 `hu.return_type.length == -1`
  → `char_returns.add(hu.name.lower())`。

#### 2.13.4 `_mark_params`（51-77）——**就地标注，不走名字回查**

对 `indexes` 每个 `idx`：`idx < len(params)` 时
`params[idx].is_assumed_char = True`；`pname = params[idx].name.lower()`；
`if pname in gs: gs[pname].is_assumed_char = True`（72-77）。
—— 注释（51-70）明确：标注**写在刚扫过的那个 unit 的 params 上**，绝不通过名字回查；
`result` 是按裸名 lower 键的，`ALAERH_64` 十份拷贝会塌成一项，旧代码的 `break` 只标了第一份，
其余九份报 144 个 `'_f2c_len_subnam_safe' was not declared`。

#### 2.13.5 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.assumed_char_params` | `Dict[str, List[int]]` | key=函数/子程序名 lower（含 ENTRY 名）；value=**升序去重**的参数下标列表 |
| `ctx.assumed_char_returns` | `Set[str]` | 返回 `CHARACTER*(*)` 的函数名 lower |
| `ctx.global_symbols` | 原对象 | 对应 `HirSymbol.is_assumed_char = True` |
| `ctx.hir_units` | 原列表 | `HirParam.is_assumed_char = True`（含 entries） |

#### 2.13.6 边界 / 消费方

- 消费方：`ForwardDeclPass`（Phase 3）、`call_hir`/`entry_hir`（隐藏长度槽）。
- `_scan_return` 只看 `hu.return_type`——它可能已被 §2.2 的 `CharLenResolutionPass`
  设为 `CppStringType(length=-1)`（降级）或正值。

---

### 2.14 `ArrayResultPass`

**文件**：`src/passes/array_result_pass.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `ArrayResultPass` | 27 |
| `name` | `"array-result"` | 30 |
| `requires` | `{"global_symbols", "hir_units"}` | 34 |
| `produces` | `{"array_result_functions", "array_result_shapes"}` | 35 |
| `optional` | `False` | — |

#### 2.14.1 `run()`（37-58）

1. `array_results: Set[str] = set()`；`array_shapes: Dict[str, CppArrayType] = {}`（38-39）。
2. `gs = ctx.global_symbols if ctx.global_symbols is not None else {}`（43）
   —— **保留 scoped 表对象**（注释 40-42：它下面要调 `set_current_unit`/`lookup_current`，
   纯 dict 不支持）。
3. 对每个顶级 `hu`（45）：
   - `gs.set_current_unit(hu.name.lower(), file_id=hu.file_id or "")`（46-47）。
   - `self._scan(hu, array_results, array_shapes, gs)`（48）。
   - 对每个 `child in hu.contains`（49）：`gs.set_current_unit(child.name.lower(),
     host_name=hu.name.lower(), file_id=hu.file_id or "")`（50-52）；
     `self._scan(child, ...)`（53）。
4. `gs.set_current_unit(None)`（54）；写 ctx（56-57）。

#### 2.14.2 `_scan(hu, result, shapes, gs)`（60-76）

- `hu.kind != FUNCTION` → return（63-64）；`not hu.name` → return（65-66）。
- `result_name = (hu.result_name or '').lower()`；为空 → `result_name = hu.name.lower()`
  （无 RESULT 子句时函数名即结果变量，Fortran 标准，67-71）。
- `rsym = gs.get(result_name)`；`rsym and rsym.is_array` →
  `result.add(hu.name.lower())`（73-74）；
  且 `isinstance(rsym.cpp_type, CppArrayType)` → `shapes[hu.name.lower()] = rsym.cpp_type`（75-76）。

#### 2.14.3 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.array_result_functions` | `Set[str]` | 结果变量为数组的函数名 lower |
| `ctx.array_result_shapes` | `Dict[str, CppArrayType]` | key=函数名 lower；value=**定义侧**结果变量的 `CppArrayType`（element + extents + lower bounds） |

#### 2.14.4 边界 / 消费方

- 数组值函数需要隐藏结果参数（C++ 不能按值返回数组），隐藏参数的形状是
  `f2c::array_result`/`f2c::result_data` 的 ABI 槽（模块 docstring 6-11）。
- `is_array` 但 `cpp_type` 不是 `CppArrayType` → 进 `array_result_functions`
  但不进 `array_result_shapes`（74-76）。
- 消费方：`ForwardDeclPass`（Phase 3）、`call_hir`。

---

### 2.15 `CalleeSignaturePass`

**文件**：`src/passes/callee_signature_pass.py`

| 项 | 值 | 行 |
|---|---|---|
| 类 | `CalleeSignaturePass` | 29 |
| `name` | `"callee-signature"` | 32 |
| `requires` | `{"hir_units"}` | 36 |
| `produces` | `{"callee_signatures", "entry_names"}` | 37 |
| `optional` | `False` | — |

**职责**：预计算可调用目标的元数据，供 lowering 与 Phase 3 的 ABI 分类消费
（模块 docstring 1-12）。

#### 2.15.1 `_visible_params(params)`（39-55）

`[hp for hp in params if not hp.is_alternate_return]`。
—— 剥离 alternate-return 占位参数（`SUBROUTINE FOO (*,A,B)` 里的 `*`），
使 `params` 与调用点实参**逐位对齐**（注释 40-54）。

#### 2.15.2 `run()`（57-114）

1. `callee_signatures: Dict[str, dict] = {}`；`entry_names: Set[str] = set()`；`dc`（58-60）。
2. 对每个 `hu`（62）：
   - **注册 unit 自身**（63-72）：
     `callee_signatures[hu.name.lower()] = {"params": _visible_params(hu.params),
     "is_entry": False, "is_contained": False, "kind": hu.kind, "file_id": hu.file_id,
     "return_type": hu.return_type}`。
   - **注册 ENTRY**（74-89）：`ename = entry.name.lower()`；
     dict 含 `"is_entry": True, "is_contained": False, "kind": (SUBROUTINE if hu.kind==SUBROUTINE
     else FUNCTION), "file_id": hu.file_id, "return_type": hu.return_type`；
     `if hu.kind == HirUnitKind.SUBROUTINE: entry_names.add(ename)`（88-89）。
   - **注册直接 contains 子程序**（91-101）：`"is_contained": True`，含 `"return_type": child.return_type`。
   - `self._scan_contains(hu, callee_signatures, entry_names)`（104）。
   - `self._check_unit_calls(hu, callee_signatures, dc)`；对每个直接 child 也调（108-110）。
3. 写 ctx（112-113）；返回 success + `dc`（114）。

#### 2.15.3 `_scan_contains(hu, callee_signatures, entry_names)`（156-181）

对 `hu.contains` 每个 `child`：
- `child.name` 非空 → `callee_signatures[child.name.lower()] = {"params": _visible_params(child.params),
  "is_entry": False, "is_contained": True, "kind": child.kind,
  "file_id": getattr(hu, 'file_id', '')}`（161-168）。**注意：没有 `"return_type"` 键**。
- `child.entries` 每个 `entry` → `{"params", "is_entry": True, "is_contained": False,
  "kind": SUBROUTINE, "file_id": ...}`，**同样没有 `"return_type"`**；
  `entry_names.add(ename)`（169-179）。
- 递归 `_scan_contains(child, ...)`（180）。

> **矛盾点 M3（重要）**：`run` 在 91-101 行为**直接** CONTAINS 子程序注册了**带
> `"return_type"`** 的条目，紧接着第 104 行调用 `_scan_contains(hu, ...)`，
> 而后者在 160-168 行**又**遍历 `hu.contains` 的同一批 child 并**重新赋值**——
> 新 dict **不含 `"return_type"`**。因此**直接 contained 子程序的 `return_type` 会被抹掉**。
> 这与 `src/passes/expr_type_resolution.py:15`「calls → `callee_signatures[].return_type`」
> 的消费契约直接冲突。`待确认`：这是一个真实缺陷，还是 `return_type` 只对
> **顶级 unit** 有意义（contained 子程序的返回类型由别处解析）。本文只陈述代码事实。

#### 2.15.4 `_check_unit_calls` / `_scan_calls`（116-154）——arity 诊断

- `_scan_calls`（121-154）：遍历 body，`isinstance(stmt, HirStmt)`；`HirCall` 时
  `callee = stmt.name.lower()`；`info = callee_signatures.get(callee)`；有则：
  `declared = len(info["params"])`；`nargs = len(stmt.args)`；
  - `nargs > declared` → `dc.warning("C001", ...)`（133-140）。
  - `required = count(p for p in info["params"] if not p.is_optional and not p.is_alternate_return)`；
    `nargs < required` → `dc.warning("C002", ...)`（141-150）。
  - 对 `_STMT_BODY_ATTRS`（= `CONSTRUCT_BODY_ATTRS`）递归（151-154）。
- **`_visible_params` 已剥离 alternate-return**，故 `required` 里的
  `not p.is_alternate_return` 实际上是冗余的（`params` 里已无此类）。

#### 2.15.5 输出形态

| 字段 | 形态 | 说明 |
|---|---|---|
| `ctx.callee_signatures` | `Dict[str, dict]` | key=可调用名 lower；value=`{"params": List[HirParam]（已去 alternate-return）, "is_entry": bool, "is_contained": bool, "kind": HirUnitKind, "file_id": str, "return_type": CppType}`。**`_scan_contains` 覆写的条目缺 `"return_type"`**（M3） |
| `ctx.entry_names` | `Set[str]` | 所有 **SUBROUTINE** 的 ENTRY 点名字 lower（FUNCTION 的 ENTRY 不入集，88-89） |

#### 2.15.6 边界 / 消费方

- 消费方：`CallABIClassifierPass`（Phase 3，`requires` 含 `callee_signatures`，
  `src/passes/call_abi_classifier.py:44,60`）、`ExprTypeResolutionPass`
  （Phase 3，`src/passes/expr_type_resolution.py:383,570`）、`call_hir.py:603,628`、
  `ForwardDeclPass`（Phase 3）。

---

## 3. 消费方总表（谁读 Phase 2 的产出）

| ctx 字段 | 生产者 | 主要消费者（文件:行 / Phase） |
|---|---|---|
| `common_layouts` | §2.3 | `common_lowering`(48)、`blockdata_gen_pass`(30) |
| `equiv_groups` | §2.4 | `common_lowering`(48)、`blockdata_pass`(36)、EQUIVALENCE lowering |
| `common_blocks_ir` | §2.5 | `common_data_init`(33,45) |
| `file_common_blocks` | §2.5 | per-file lowering |
| `blockdata_inits` | §2.6 | `blockdata_gen_pass`(30,105) |
| `type_decls` | §2.7 | `decl_resolution`(54)、`cross_file`(106) |
| `struct_defs` | §2.7 | `cross_file`(106)、emitter |
| `interface_map` | §2.7 | `cross_file`(106,116)、`generic_interface_resolve`(73,83)、`expr_type_resolution`(579)、`call_hir`(451,582) |
| `bind_c_interface_names` | §2.7 | `call_hir`(452,583)、`forward_decls` |
| `bind_c_interface_params` | §2.7 | `forward_decls` |
| `format_labels` | §2.10 | I/O lowering（`LowerContext.format_labels`） |
| `func_def_file` | §2.12 | `cross_file`(106,511)、`forward_decls` |
| `file_id_to_header` | §2.12 | `cross_file`(106)、`forward_decls` |
| `assumed_char_params` | §2.13 | `call_abi_classifier`(9)、`entry_hir`(522,950) |
| `assumed_char_returns` | §2.13 | `forward_decls`、调用点 lowering |
| `array_result_functions` | §2.14 | `forward_decls`(44)、`call_hir` |
| `array_result_shapes` | §2.14 | `forward_decls`、`call_hir` |
| `callee_signatures` | §2.15 | `call_abi_classifier`(44,60)、`expr_type_resolution`(383,570)、`call_hir`(603,628)、`forward_decls` |
| `entry_names` | §2.15 | `forward_decls`(44) |
| `HirIoStmt.namelist_vars` | §2.11 | I/O lowering |
| `HirParam.cpp_type`（含 entries） | §2.9 | `LowerToCppIRPass`（Phase 4） |
| `HirSymbol.cpp_type` / `cpp_name` | §2.8 | 全 lowering |
| `module_vars["..."]["cpp_type"]` | §2.1/§2.2/§2.8 | 模块全局发射（Phase 4） |
| `external_module_use[...]["cpp_type"]` | §2.1/§2.2/§2.8 | 跨文件 `extern` 声明 |

---

## 4. 不一致 / 矛盾 / 待确认清单

| 编号 | 类型 | 位置 | 说明 |
|---|---|---|---|
| M1 | stale 注释 | `src/passes/pipeline_def.py:76-77,114,134` | 注释写 Phase 2 = 16 passes / index 8-23；**代码事实是 15 个 / index 8-22**。`docs/reference/passes.md:37` 的 Phase 3 起始编号又是 23。 |
| M2 | stale docstring | `src/passes/common_layout.py:1-9` | 声称 `common_layouts` 只有 `cpp_name/size/members`，**漏 `declaring_files`**，成员键也未列全。 |
| M3 | 可能的真实缺陷 | `src/passes/callee_signature_pass.py:91-104,156-168` | `_scan_contains` 重注册直接 contained 子程序时**丢弃 `"return_type"` 键**，覆盖 `run` 91-101 行写入的完整条目。与 `expr_type_resolution.py:15` 的消费契约冲突。`待确认`。 |
| U1 | 待确认 | `src/passes/kind_resolution.py:57-59` | `flags` 不含 `mixed_build`，而 §2.7 `TypeDeclPass` 按 struct 决定 `mixed_build`。是否有意未知。 |
| U2 | 待确认 | `src/passes/char_len_resolution.py:126-131` | `_flatten_units` 只展开一层 `contains`（非递归）；更深的 internal subprogram 中的 CHARACTER 长度说明符是否会被漏解未验证。 |
| U3 | 待确认 | `src/passes/common_layout.py:130-132` | `_common_member_entry` 对 `[lower]` 单元素 dims 把它当 extent 乘进大小；与 §2.3.4 的五种 dims 形态搭配时是否有意未知。 |
| U4 | 死形参 | `src/passes/common_lowering.py:209-217` | `_parse_int_index(indices, default, default2)` 的 `default` 形参在函数体内从未使用。 |
| U5 | 待确认 | `src/passes/common_lowering.py:137-138,170` | `_equiv_adjusted_size` 用 `set_current_unit(unit_name)`（不带 file_id），同名不同文件的 unit 组可能互相按名字解析。 |
| U6 | 待确认 | `src/passes/format_collector.py:93-94`、`namelist_resolve_pass.py:39-44` | 二者只扫一层 `hu.contains`；更深的 FORMAT / NAMELIST 是否漏未验证。 |
| U7 | 大小写 | `src/passes/type_decl_pass.py:84` vs 其它 pass | `type_decls` 的 key 用 `hu.name` 原样，而 `kind_resolution`/`char_len_resolution`/`format_collector` 用 lower。`set_current_unit` 内部 lower，故不破裂；但拼写不统一。 |
| U8 | 注释声称 | `src/passes/char_len_resolution.py:410-414` | 注释称 marker 对 dummy 与 local 都保留（供 lowering 写 `resize(...)`）；dummy 分支（395-407）确实保留 marker，local 分支（418-441）也保留——**代码可证实**，非仅注释。 |
