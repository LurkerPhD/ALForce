# ALForce 管线 Phase 4 / 5 / 6 — 逐行开发设计文档

> 覆盖范围：`src/passes/pipeline_def.py` 中 `_PHASE4_PASSES`（6 个）、
> `_PHASE5_PASSES`（3 个）、`_PHASE6_PASSES`（1 个）共 10 个 Pass 文件，
> 以及它们委派到的 `src/cpp_ir/transform.py`、`src/cpp_ir/blockdata.py` 中的被调函数。
>
> **纪律声明**：本文结论只来自代码本身（类定义、`requires`/`produces` 声明、函数体分支、
> 常量表、字段赋值）。docstring / 注释仅用于定位，不作为事实依据；只能由注释支撑的结论
> 显式标注「注释云云，代码未证实」。每条论断附 `相对路径:行号`，代码与注释矛盾时以代码为准。
> 无法从代码确定处写 `待确认`。
>
> 阅读对象：**完全不了解本项目的 agent**。读完应能说清每个 pass 的输入、输出、逐步流程、
> 写出的 ctx 字段精确形态与消费方。
>
> 本文件只写 `LowerToCppIRPass` **这个 pass 本身**的骨架；每个 lowering 域
> （`src/lowering/*.py` 的语法细节）由另一名作者在 `kernel/lowering.md` 展开，本文不重复。

---

## 0. Phase 4/5/6 在管线中的位置

### 0.1 六阶段划分

`src/passes/pipeline_def.py:164-183` 定义：

```python
_PHASE4_PASSES = [                       # 存储 & lowering（6）
    SaveParamPass(),               # 33 SAVE/PARAMETER symtab registration
    ParamCollectPass(),            # 34 PARAMETER constant collection
    BlockDataGenPass(),            # 35 BlockData constructor generation
    CharToHollerithPass(),         # 36 CHARACTER→INTEGER → Hollerith
    HollerithResolvePass(),        # 37 HOLLERITH→CHARACTER for CHARACTER targets
    LowerToCppIRPass(),            # 38 Fortran → CppIR lowering
]
_PHASE5_PASSES = [                       # post-lowering 修补（3）
    CrayPointerFixupPass(),        # 39 Cray pointer fixup (post-lowering)
    CommonDataInitPass(),          # 40 COMMON data initialization
    WriteFuncHoistPass(),          # 41 hoist func calls from single-item WRITE
]
_PHASE6_PASSES = [                       # 发射（1）
    EmitPass(),                    # 42 CppIR → .cpp/.h source text
]
```

`src/passes/pipeline_def.py:185-186` 把六段串成 `_PIPELINE_PASSES`，Phase 3 结束于
`HIRPreLoweringValidationPass`（`src/passes/pipeline_def.py:160`，编号 32）。Phase 4 因此是
**HIR → CppIR** 的分水岭：前 32 个 pass 只分析 / 标注 HIR，Phase 4 开始产生 CppIR 节点，
Phase 5 就地改写 CppIR 树，Phase 6 把 CppIR 渲染成文本。

### 0.2 三个 IR 层的职责（本文涉及的边界）

| 层 | 目录 | 本文出现的角色 |
|---|---|---|
| HIR | `src/hir/` | Phase 4 前半段（Save/Param/BlockData/两个 Hollerith）读写的对象 |
| CppIR | `src/cpp_ir/` | `LowerToCppIRPass` 产出、Phase 5 改写、Phase 6 渲染的对象；CppIR 节点构造集中在 `src/cpp_ir/transform.py` / `blockdata.py` / `emitter.py` |
| lowered 域函数 | `src/lowering/` | `LowerToCppIRPass` 通过 `stmt_hir.lower_stmt` / `expr_hir.lower_expr` / `call_hir` / `entry_hir` 等委派语法细节 |

纪律要点（`AGENTS.md` 第 0 节）：Pass 只做编排，CppIR 节点构造必须在 `src/cpp_ir/`。
本文的 10 个 Pass 都遵守该分工——**只有 `LowerToCppIRPass` 是最重的编排者**，
Phase 5 的三个 Pass 只建映射并调度 `src/cpp_ir/transform.py` 里的纯变换函数
（三个文件的 docstring 都以「audit B2」自述这一点；代码事实是：`cray_fixup.py:52`、
`common_data_init.py:51`、`write_hoist.py:40` 三处都只调用一个 transform 函数）。

### 0.3 `optional` 属性

`Pass` 基类在 `src/passes/infrastructure.py:416-418` 声明
`optional: bool = False`，含义是「依赖未满足时是否跳过」（`infrastructure.py:605`）。

对这 10 个文件逐一 grep 后确认：**没有任何一个 Pass 给类属性 `optional` 赋值**
（`char_to_hollerith.py` 与 `lower_to_cppir.py` 中出现的 "optional" 全是 `typing.Optional`
类型标注）。因此 10 个 Pass **全部 optional=False**，即依赖未满足时是致命错误
（`PassDependencyError`，`infrastructure.py:147-153`），不会静默跳过。

### 0.4 管线 run 循环对失败的处置（影响 Phase 5/6 是否仍运行）

`PassPipeline.run`（`src/passes/infrastructure.py:504-572`）：

- `infrastructure.py:560-561`：`if not result.ok and fail_fast: return result` ——
  **失败与否决于 `fail_fast`**。
- `infrastructure.py:563`：无论成败，`self._produced.update(p.produces)` 都执行。
- 生产路径 `src/steps/step6_transpile.py:206` 调用 `pipeline.run(ctx, parse_result, fail_fast=False)`，
  注释（`step6_transpile.py:203-205`「注释云云」）说「单个文件 lowering 失败不应中止整批」。
  代码事实是：`fail_fast=False` 时循环继续，Phase 5/6 会在**部分** CppIR 上照常运行。

这决定了两个后果：
1. `LowerToCppIRPass` 失败返回 `PassResult.failure` **但仍先写好** `ctx._cpp_units` /
   `ctx._shared_headers` / `ctx._lower_errors`（`lower_to_cppir.py:1007-1011`）。
2. Phase 5/6 拿到的是「成功文件 + 失败文件缺失」的混合 IR，失败文件由 step6 的
   `_write_fallback_headers` 兜底（`step6_transpile.py:127-145`）。

---

## 1. Phase 4 — 存储 & lowering

### 1.1 `SaveParamPass`（`src/passes/save_param_pass.py`，共 249 行）

#### 声明

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `SaveParamPass(Pass)` | `save_param_pass.py:42` |
| `name` | `"save-param"` | `:48` |
| `requires` | `{"global_symbols", "hir_units", "module_use_map", "external_module_use", "equiv_groups"}` | `:52-53` |
| `produces` | `{"global_symbols"}` | `:54` |
| `optional` | 未赋值 → `False` | — |
| `input_type` / `output_type` | `dict` / `dict` | `:50-51` |

注意 `produces` 只声明 `global_symbols`，而它读的 `module_use_map` / `external_module_use` /
`equiv_groups` 都由更早的 pass（Phase 2 的 ModuleUsePass / EquivAnalyzerPass）产出；
`requires` 中列出它们是依赖闸门的合法用法。

#### 算法（`run`，`:56-63`）

```
for hu in ctx.hir_units:                       # :57
    gs.set_current_unit(hu.name.lower(), file_id=hu.file_id or "")   # :58-59
    self._scan_hir(hu, ctx)                    # :60
gs.set_current_unit(None)                      # :61
return PassResult.success(input_data)          # :63  —— 永不返回 failure
```

`_scan_hir`（`:65-86`）对**每个 HIR 单元**做四件事，然后递归 `contains`：

1. `bare_save = self._scan_save_declarations(body, ctx)`（`:67`）——扫描 `SAVE` / `PARAMETER`
   声明；若发现**不带变量名**的裸 `SAVE`，返回 `True`。
2. `if bare_save: self._mark_bare_save_locals(hu, ctx)`（`:68-69`）。
3. `self._mark_initialized_save(body, ctx)`（`:70`）。
4. `self._mark_data_save(body, ctx, (ctx.equiv_groups or {}).get((hu.file_id, hu.name), []))`（`:71-73`）。
5. `self._mark_fno_automatic_save(hu, ctx)`（`:74`）。

递归 `contains`（`:76-86`）：对每个带 `name` 的子单元先
`set_current_unit(child.name.lower(), host_name=hu.name.lower(), file_id=...)` 再递归，递归后把
当前单元恢复为 `hu.name`（`:78-84`）；**不带 name 的子单元直接递归、不切作用域**（`:85-86`）。

#### 四个标记分支的精确判据

**`_scan_save_declarations`（`:88-110`）** — 只认 `HirDeclaration`：

- `vt = stmt.var_type`，`attributes = [a.upper() for a in stmt.attributes]`（`:95-96`）。
- `vt == "SAVE"` 且 `stmt.variables` 为空 → `bare_save = True`（`:97-99`）。
- `vt == "SAVE"` 且有变量 → 每个变量名小写，若 `vname in ctx.global_symbols`
  则 `ctx.global_symbols[vname].is_save = True`（`:100-104`）。
- `vt == "PARAMETER" or "PARAMETER" in attributes` → 每个变量
  `is_parameter = True`（`:105-109`）。

**`_mark_bare_save_locals`（`:112-144`）** — 裸 `SAVE` 把**整个 unit 的局部**标 SAVE，读取
的是**符号表当前作用域**（`:132` `current_scope_keys()` + 逐名 `lookup_current`），
不是 HIR 声明遍历。跳过集合（`:122-143`）：
- `param_names`（`hu.params` 的哑元名）；
- `entry_param_names`（`hu.entries[*].params` 的 ENTRY 哑元名）；
- `use_imported`（`module_use_map[(file_id, unit)]` ∪ `external_module_use[(file_id, unit)]` 的键）；
- `unit_name` 与 `result_name`；
- `sym.is_parameter or sym.is_common or sym.is_external`。
其余 `sym.is_save = True`（`:144`）。**注意 `is_save` 是该 Pass 唯一的输出**，它并不搬移存储，
只提供事实；搬移由 `LowerToCppIRPass` 读取 `is_save` 完成。

**`_mark_initialized_save`（`:146-162`）** — F90 初始化数据隐含 SAVE：
遍历 `HirDeclaration`（跳过 `stmt.is_meta`，`:152-153`），对每个 `sym.init_value is not None`
的变量，若在符号表且 `not gs_sym.is_parameter`，则 `is_save = True`（`:154-161`）。

**`_mark_data_save`（`:163-203`）** — DATA 隐含 SAVE，但**单位是 EQUIVALENCE 组的共享存储**：

- 遍历 `HirDataStmt` 的 `stmt.pairs`（`:192-195`）。
- 对 `pair.target.lower()` 经 `_storage_family(vname, unit_groups)` 求**传递闭包**（`:199`）。
- 对闭包中每个 `target`：`gs.get(target)`，`None` 或 `is_common` 跳过，否则 `is_save = True`（`:200-203`）。

`_storage_family`（`:16-39`）是对 `unit_groups`（即 `ctx.equiv_groups[(file_id, unit)]`）做
图的连通闭包：`frontier` 从 `name` 出发，任一组含当前名就把该组所有成员并入并继续扩张
（`:28-38`）。**闭包而非只看第一组**，因为一个名字可能挂在多个 EQUIVALENCE 组里（`:19-21` 注释云云）。

**`_mark_fno_automatic_save`（`:205-248`）** — `-fno-automatic` 时把**本 unit 自己的局部**
标 SAVE：

- 早退条件：`not flags_for_file(ctx, hu.file_id).fno_automatic`（`:207-208`），
  或 `hu.kind not in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION)`（`:209-210`）。
- 与 `_mark_bare_save_locals` 相同的跳过集合（`:211-247`），逐 `current_scope_keys()` 标 `is_save`。
  区别在于：此分支**只标当前 unit 自己的 scope**（`:236`），因为 `-fno-automatic` 是「本单元局部」。

#### 输出与消费方

| ctx 字段 | 形态 | 写入点 | 消费方 |
|---|---|---|---|
| `global_symbols`（就地改 `HirSymbol` 的 `is_save` / `is_parameter`） | `ScopedSymbolTable` | `:104,109,144,161,203,248` | `LowerToCppIRPass` 的 `_resolve_save_param_collisions`（`lower_to_cppir.py:934` 读 `_s.is_save`）与 SAVE hoist 路径；`_mark_initialized_save` 的 `is_parameter` 读回用以跳过（`:159`） |

#### 边界 / 顺序约束

- 本 Pass 必须在 Phase 4 最前（编号 33），因为 PARAMETER 的 `is_parameter` 与 SAVE 的 `is_save`
  是后续 `ParamCollectPass`（跳过 PARAMETER）与 `LowerToCppIRPass`（决定 hoist）读取的事实。
- `bare_save` 是**单元级**判定（`:67`），只影响本 unit；`DATA` 的 SAVE 是**组级**判定（`:199`）。
- 跳过集合里 `use_imported` 的两张表都以 `(file_id, unit)` 为键，与符号表作用域键一致；
  只有注释说明为何要跳过（`:220-227` 注释云云），代码只体现跳过本身。

---

### 1.2 `ParamCollectPass`（`src/passes/param_collect_pass.py`，共 287 行）

#### 声明

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `ParamCollectPass(Pass)` | `param_collect_pass.py:25` |
| `name` | `"param-collect"` | `:28` |
| `requires` | `{"hir_units", "global_symbols", "external_module_use"}` | `:32` |
| `produces` | `{"param_globals", "param_values_by_unit"}` | `:33` |
| `optional` | 未赋值 → `False` | — |
| 实例态 | `self._param_values: Dict[str,str]`、`self._dc: DiagnosticCollector`（`__init__` `:35-37`） | `:36-37` |

#### 算法（`run`，`:39-82`）

```
self._dc = DiagnosticCollector(); result = []                       # :40-41
flags = TypeMappingFlags(int_width=ctx.int_width,
                         real_width=ctx.real_width,
                         compiler=ctx.fortran_compiler)             # :42-43
self._param_values = {}                                             # :44
seen_by_file: Dict[str, set] = {}                                   # :53
self._unit_param_values: Dict[Tuple[file_id, unit], Dict[name,str]] = {}  # :63-64
for hu in ctx.hir_units:                                            # :65
    gs.set_current_unit(hu.name.lower(), file_id=hu.file_id or "")  # :66-67
    seed_param_values_from_imports(self._param_values, ctx.external_module_use,
                                   hu.file_id, hu.name.lower())     # :74-76
    self._scan_hir_unit(hu, result, flags, ctx, seen_by_file)       # :77
gs.set_current_unit(None)                                           # :78
ctx.param_globals = result                                          # :80
ctx.param_values_by_unit = self._unit_param_values                  # :81
return PassResult.success(input_data, diagnostics=self._dc)         # :82
```

两个去重域是**分离**的（`:46-52` 注释云云，代码体现为两套键）：
- **发射去重** `seen`：`seen_by_file[src_file]`（`:101-102`），
  键由 `_collect_param_symbol` 计算为 `("", vname)`（MODULE 常量，每文件一个实体）
  或 `(unit_low, vname)`（程序单元常量，每单元一个实体）（`:184`）。
- **按单元表** `_unit_param_values`：键是 `(file_id, unit_low)`（`:178-179`），**不做去重**，
  因此同一文件两个 sibling unit 的同名 PARAMETER 各有各的值。

`_scan_hir_unit`（`:84-127`）：

1. 重设当前作用域为 `hu`（带 `host_name`，`:96-99`）。
2. `src_file = hu.source_file or "_unknown_"`（`:100`），取本文件 `seen` 集合（`:101-102`）。
3. `self._collect_simple_int_params(body)`（`:107`）——**第一趟**：把 `HirLiteral` 且
   `lit_type == "INTEGER"` 的简单 PARAMETER 先填进 `self._param_values`（`:129-144`），
   供后续常量表达式求值时引用。
4. **第二趟**：遍历 `HirDeclaration`，只要 `var_type == "PARAMETER"` 或属性含 `PARAMETER`
   （`:111-113`），对每个有 `name` 且 `init_value is not None` 的 `sym` 调
   `_collect_param_symbol(...)`（`:116-122`）。
5. 递归 `contains`，`host_name=hu.name.lower()`（`:124-127`）。

`_collect_param_symbol`（`:146-204`）逐符号：

- `cpp_type = self._param_target_type(sym, stmt, vname, ctx, flags, hu)`（`:168`）。
- `init_str = self._resolve_hir_expr(init_expr, flags, cpp_type)`（`:169`），
  底层调 `src.param_expr.resolve_hir_param_expr`（`:284-286`）。
- `unit_low = (hu.name or "").lower()`；`is_module = hu.kind == HirUnitKind.MODULE`（`:170-171`）。
- 若 `init_str` 非空：`_unit_param_values[(file_id, unit_low)][vname] = init_str`（`:175-180`）。
- 计算发射去重键 `_key`（`:184`），命中 `seen` 就 `return`（`:185-186`）。
- 若 `init_str` 非空：`self._param_values[vname] = init_str`（`:188-189`）。
- 解析 file-scope 定义名：`_gs_sym = ctx.global_symbols.get(vname)`（`:200`），
  `_cpp_name = _gs_sym.cpp_name or vname`（`:201-202`）。
- **追加 7 元组**到 `result`（`:203-204`）：
  `(vname, cpp_type, init_str, src_file, _cpp_name, unit_low, is_module)`。

`_param_target_type`（`:206-268`）：优先 `gs_sym.cpp_type`（`:215-217`）；否则读
`collect_implicit_rules(hu)` 按首字母取 `(type, kind)` 规则（`:229-245`）；`CHARACTER` 走
`fortran_rule_to_cpp_type` 或显式 `CppStringType`（`:246-257`）；隐式规则统一走
`fortran_rule_to_cpp_type`（`:258-265`）；显式声明走 `FortranType.from_decl` +
`fortran_to_cpp_type`（`:266-268`）。**同一个 `(type, kind)` 只经过一个权威转换函数**。

#### 输出与消费方

| ctx 字段 | 精确形态 | 写入点 | 消费方（代码行号） |
|---|---|---|---|
| `param_globals` | `List[tuple]`，每项 7 元：`(name:str, cpp_type:CppType, init_str:str, source_file:Optional[str], cpp_name:str, unit:str, is_module:bool)` | `:80`（元素在 `:203-204`） | `blockdata_gen_pass._param_value_map`（`blockdata_gen_pass.py:99` 仅取 `entry[:4]`）；`lower_to_cppir._fix_common_symbolic_sizes`（`lower_to_cppir.py:1072-1073` 取 `[:4]`）、`_params_by_file`（`:1391`）、`_resolve_save_param_collisions`（`:890` 取 `[:5]`，`:891` 取 `[5]`/`[6]`）、`_build_param_globals`（`:1439` 取 `[:5]`）、`_build_unit_param_decls`（`:1527` 取 `[:5]`）、`_build_module_init_param_values`（`:2095` 取 `[:5]`） |
| `param_values_by_unit` | `Dict[Tuple[file_id, unit_low], Dict[name_lower, init_str]]` | `:81`；元素 `:180` | `blockdata_gen_pass._param_value_map`（`blockdata_gen_pass.py:94-96`）；`lower_to_cppir._param_values_for_unit`（`lower_to_cppir.py:113` 起） |

#### 边界 / 顺序约束

- 必须在 `SaveParamPass` 之后：`_mark_initialized_save` 用 `is_parameter` 区分「命名常量无存储」
  （`save_param_pass.py:159`）。本 Pass 自身不读 `is_parameter`。
- `init_str` 为空字符串时**不进任何表、也不追加发射条目**（`:175` `if init_str:`、`:188`
  同理的 `if init_str:` 在追加前决定，但 `result.append` 在去重**之后无条件执行**——
  即 `init_str == ""` 的条目仍会以空 init 出现在 `param_globals` 中，因为 `:203` 不在
  `if init_str` 内。**这是一个可观察行为：空初始化值的 PARAMETER 会带 `init_str=""` 进入
  `param_globals`，但不会进 `_unit_param_values` / `_param_values`。**
- `_collect_simple_int_params` 与第二趟都会写 `self._param_values`；简单整型先入表是为了
  顺序依赖的常量表达式能解析（`:129-131` 注释云云）。

---

### 1.3 `BlockDataGenPass`（`src/passes/blockdata_gen_pass.py`，共 145 行）

#### 声明

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `BlockDataGenPass(Pass)` | `blockdata_gen_pass.py:23` |
| `name` | `"blockdata-gen"` | `:26` |
| `requires` | `{"blockdata_inits", "common_layouts", "param_globals", "param_values_by_unit"}` | `:30-31` |
| `produces` | `{"blockdata_constructors"}` | `:32` |
| `optional` | 未赋值 → `False` | — |

`blockdata_inits` 由 Phase 2 的 `BlockDataPass`（`pipeline_def.py:120`）产出；
`common_layouts` 由 COMMON 布局分析产出。

#### 算法（`run`，`:104-144`）

```
inits = ctx.blockdata_inits or []
layouts = ctx.common_layouts or {}
constructors_by_file: Dict[str, list] = {}
flags = TypeMappingFlags(...)                                   # :108-109
unit_entries, entry_order = self._group_units(inits)            # :115
param_maps: Dict[tuple, Dict[str,str]] = {}
for key in entry_order:                                          # :120
    bd_list = unit_entries[key]
    init_stmts = []
    for bd in bd_list:                                           # :123
        src_file = bd.get("source_file", "")
        unit_key = (src_file, bd.get("file_id"), bd.get("unit_name",""))
        if unit_key not in param_maps:
            param_maps[unit_key] = self._param_value_map(ctx, src_file,
                                        bd.get("file_id"), bd.get("unit_name",""))
        param_values = param_maps[unit_key]
        init_stmts.extend(_build_blockdata_init_stmts(
            bd, layouts, flags, param_values))                   # :132-133
    if init_stmts:                                               # :135
        bd = bd_list[0]
        file_key = bd.get("source_file","") or "_unknown_"
        bd_constructors = constructors_by_file.setdefault(file_key, [])
        bd_constructors.append(_build_blockdata_constructor(
            self._constructor_name(bd, len(bd_constructors)), init_stmts))  # :139-141
ctx.blockdata_constructors = constructors_by_file                # :143
```

`_group_units`（`:48-62`）：把 `blockdata_inits` 按 key 分组且保序——
`key = ("unit", uname)` 当 `uname` 非空，否则 `("common", common_name)`（`:56-57`）。
一个 BLOCK DATA 单元初始化多个 COMMON 会得到**一个**构造器（`:113-114` 注释云云）。

`_constructor_name`（`:34-46`）：依次试 `bd["unit_name"]`、`bd["common_name"]`，
匹配 `^[a-zA-Z_]\w*$` 就用 `f"_f2c_blockdata_init_{candidate}"`；都不匹配退化到
`f"_f2c_blockdata_init_{index}"`（`:43-46`）。

`_param_value_map`（`:64-102`）：先取 `ctx.param_values_by_unit[(file_id, unit_lower)]`（`:94-96`），
再用 `ctx.param_globals` 中 `normpath(psrc) == normpath(source_file)` 的条目做
`setdefault` 兜底（`:97-101`）。**单元作用域优先，文件级兜底**。

#### 输出与消费方

| ctx 字段 | 精确形态 | 写入点 | 消费方 |
|---|---|---|---|
| `blockdata_constructors` | `Dict[source_file:str, List[CppFunction]]`；每个 `CppFunction` 由 `build_blockdata_constructor` 构造：`return_type=void`、`params=[]`、`body=build_once_guard_body(init_stmts)`、`is_constructor=True`（`src/cpp_ir/blockdata.py:307-321`） | `:143` | `lower_to_cppir._lower_one_file`（`lower_to_cppir.py:1771-1772`，按 `normpath(source_path)` 取本文件构造器）→ `CppTranslationUnit.constructor_functions`（`:1743`） |

#### 边界 / 顺序约束

- 必须在 `LowerToCppIRPass` 之前（`pipeline_def.py:170` 之前），因为 `_lower_one_file`
  在构造 TU 时读 `ctx.blockdata_constructors`。
- **BLOCK DATA 单元本身不被当普通函数 lowering**：`_lower_file_unit` 见
  `hu.kind == HirUnitKind.BLOCK_DATA` 直接 `return None`（`lower_to_cppir.py:1260-1261`）。
- `init_stmts` 为空的分组被整体跳过（`:135`），因此空 BLOCK DATA 不产生构造器。
- 构造器名在同一文件内以 `len(bd_constructors)` 序号兜底（`:140`），保证同文件内唯一。

---

### 1.4 `CharToHollerithPass`（`src/passes/char_to_hollerith.py`，共 334 行）

方向：**CHARACTER 字面量 → HOLLERITH 字面量**，仅当目标是数值（整数/浮点）存储。

#### 声明

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `CharToHollerithPass(Pass)` | `char_to_hollerith.py:241` |
| `name` | `"char-to-hollerith"` | `:258` |
| `requires` | `{"hir_units", "global_symbols"}` | `:265` |
| `produces` | `{"hir_units"}` | `:266` |
| `optional` | 未赋值 → `False` | — |

#### 判定规则（三个候选函数）

**赋值候选 `_is_hollerith_assignment_candidate`（`:55-87`）** 返回 True 当且仅当：
- `assignment.target` 是 `HirVariable`（`:69-70`）；
- `assignment.value` 是 `HirLiteral`（`:71-72`）；
- `value.lit_type.upper() == "CHARACTER"`（`:75-77`）；
- `global_symbols.get(target.name.lower())` 非空（`:80-83`）；
- `sym.cpp_type` 是数值基类型：`_is_numeric_fundamental` = `is_integer_cpp_type or
  is_float_cpp_type`（`:50`，`:84-85`）。**logical / complex 被显式排除**（`:42-44` 注释云云）。

**二元表达式候选 `_is_hollerith_expr_candidate`（`:90-122`）**：`HirBinaryOp` 的**一侧**是
数值型 `HirVariable`、**另一侧**是 `HirLiteral` 且 `lit_type == "CHARACTER"`，
两种左右顺序都接受（`:107-120`）。

**取目标类型 `_get_expr_target_type`（`:125-145`）**：返回变量侧 `sym.cpp_type`
（必须是 `CppFundamentalType` 且数值），否则 `None`。

#### 字面量变换

`_char_value_to_hollerith`（`:150-166`）：剥去两端匹配的引号（`:157-162`），
把连续双引号还原为一个（`:162`），返回 `f"{count}H{s}"`（`:165-166`）。
`_transform_literal`（`:169-177`）就地改三字段：
`lit_type = "HOLLERITH"`（`:175`）、`value = "{n}H{content}"`（`:176`）、
`cpp_type = target_cpp_type`（`:177`）。

#### 算法（`run`，`:268-294`）

```
if not hir_units: return success(input_data, diagnostics=dc)   # :274-275
transformed = 0
for hu in hir_units:                                            # :279
    gs.set_current_unit(hu.name.lower(), file_id=hu.file_id or "")   # :280-281
    transformed += self._walk_body(hu.body, gs)                 # :282
    for contained in getattr(hu, 'contains', []):               # :284
        gs.set_current_unit(contained.name.lower(),
                            host_name=hu.name.lower(), file_id=...) # :285-287
        transformed += self._walk_body(contained.body, gs)      # :288
gs.set_current_unit(None)                                       # :289
if transformed: dc.note("N005", f"Transformed {transformed} ...")  # :291-292
return success(input_data, diagnostics=dc)
```

**`contains` 只递归一层**（`:284-288`），不像 `SaveParamPass` 那样递归整棵 CONTAINS 树。

`_walk_body`（`:296-334`）逐语句：
1. `HirAssignment` 且赋值候选成立 → `_transform_assignment`，`transformed += 1`（`:306-309`）。
2. 对固定属性元组 `('condition','start','end','step','while_condition','computed_expr',
   'expression','low','high','target_substr_lo','target_substr_hi','file_expr')`
   （`:311-315`）取出的 `HirExpr` 调 `_walk_expr`（`:316-318`）。
3. `io_list` 列表逐项 `_walk_expr`（`:320-325`）。
4. 对 `CONSTRUCT_BODY_ATTRS`（`src/passes/hir_utils` 的共享权威）递归 `_walk_body`（`:330-333`），
   覆盖 IF/ELSE、DO/WHERE/FORALL、SELECT CASE、ELSEWHERE 的嵌套体。

`_walk_expr`（`:209-236`）**只在 `HirBinaryOp` 上动作**：命中候选时取变量侧目标类型，
找到 CHARACTER 字面量那一侧 `_transform_literal` 后**立即 `return 1`**（不再递归该算子的两侧，
`:221-230`）；未命中的算子递归左右子式（`:232-235`）；非算子返回 0（`:236`）。

#### 输出与消费方

| ctx 字段 | 形态 | 写入点 | 消费方 |
|---|---|---|---|
| `hir_units`（就地改 `HirLiteral`：`lit_type`/`value`/`cpp_type`） | `List[HirUnit]` | `:229`（`_transform_literal`） | `LowerToCppIRPass` 的 `_lower_literal` 产出 `f2c::hollerith<T>("...")`，T 即被写入的 `literal.cpp_type` |

#### 边界 / 顺序约束

- 必须在 `DeclResolutionPass` 之后（所有 `HirSymbol.cpp_type` 已解析），在
  `LowerToCppIRPass` 之前（`:19-21` 注释云云；代码事实是它读 `sym.cpp_type`）。
- 与 `HollerithResolvePass` 是**反向**关系（见 1.5），故此 Pass 在前、Resolve 在后
  （`pipeline_def.py:168-169`）。
- `transformed` 只作诊断计数（N005），不改变返回状态——永不 failure。

---

### 1.5 `HollerithResolvePass`（`src/passes/hollerith_resolve_pass.py`，共 441 行）

方向：**HOLLERITH 字面量 → 按其目标类型分流**：
- 目标 CHARACTER（标量或数组元素）→ 转成 CHARACTER 字面量；
- 目标数值（整数/浮点）→ 只**标注** `cpp_type`，使其 lowering 用正确模板。

#### 声明

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `HollerithResolvePass(Pass)` | `hollerith_resolve_pass.py:376` |
| `name` | `"hollerith-resolve"` | `:385` |
| `requires` | `{"hir_units", "global_symbols"}` | `:394` |
| `produces` | `{"hir_units"}` | `:395` |
| `optional` | 未赋值 → `False` | — |

#### 判定规则

**HOLLERITH 字面量判定 `_is_hollerith_literal`（`:53-64`）**：`isinstance(expr, HirLiteral)`
且 `expr.lit_type.upper() == "HOLLERITH"`。返回 `TypeGuard[HirLiteral]`（`:53`），调用方可直接读 `.value`。

**目标元素类型解析 `_assignment_element_type`（`:202-222`）**：目标为 `HirVariable` 或
`HirArrayRef` 时取 `sym.cpp_type` 并经 `_unwrap_array_element_type`（`:188-199`）解包
`CppArrayType.element_type`；无法解析返回 `None`。

**赋值候选**：
- `_is_hollerith_char_assignment_candidate`（`:245-259`）：value 是 HOLLERITH 且目标元素类型
  `_is_character_type`（= `is_fortran_character_cpp_type`，`:43-45`）。
- `_is_hollerith_numeric_assignment_candidate`（`:225-242`）：value 是 HOLLERITH 且目标元素类型
  `_is_numeric_fundamental`。

**二元候选 `_is_char_hollerith_binop_candidate`（`:154-185`）**：一侧是 CHARACTER 型变量、
另一侧是 HOLLERITH 字面量（左右顺序都接受）。

**调用实参 `_resolve_call_arg`（`:140-151`）**：`arg.arg_abi == "char_star"` 且实参是 HOLLERITH
→ 转 CHARACTER。

#### 双向转换函数

- HOLLERITH → CHARACTER（新建节点）：`_hollerith_to_character`（`:67-85`）用
  `re.match(r'(\d+)H(.*)', ..., re.IGNORECASE)` 取计数与内容，`content[:count]`
  截断，返回 `HirLiteral(value=chars, lit_type="CHARACTER")`；不匹配则整串当内容（`:78-80`）。
- 就地 HOLLERITH → CHARACTER：`_transform_hollerith_to_character_inplace`（`:262-270`）
  同样正则，改 `value`、`lit_type="CHARACTER"`、`cpp_type=None`（`:270`）。

#### 算法（`run`，`:397-441`）

```
if not hir_units: return success(input_data, diagnostics=dc)           # :403-404
total_converted = 0
for hu in hir_units:                                                     # :408
    gs.set_current_unit(hu.name.lower(), file_id=hu.file_id or "")      # :409-410
    total_converted += _walk_body(hu.body, gs)                          # :411
    for contained in getattr(hu, 'contains', []):                       # :413
        gs.set_current_unit(contained.name.lower(), host_name=hu.name.lower(), file_id=...)  # :414-416
        total_converted += _walk_body(contained.body, gs)               # :417
gs.set_current_unit(None)                                                # :418
# ── 独立第二循环：声明初始化器（不在 _walk_body 路径上）──
for hu in hir_units:                                                     # :425
    for stmt in hu.body:                                                 # :426  ← 不递归 contains
        if isinstance(stmt, HirDeclaration):
            for sym in stmt.variables:
                init_value = sym.init_value
                if _is_hollerith_literal(init_value):                    # :430
                    ct = getattr(sym, 'cpp_type', None)
                    if _is_character_type(ct):
                        sym.init_value = _hollerith_to_character(init_value); total_converted += 1  # :433-434
                    elif _is_numeric_fundamental(ct):
                        init_value.cpp_type = ct; total_converted += 1   # :436-437
if total_converted: dc.note("N004", f"Converted {total_converted} HOLLERITH literal(s) ...")  # :438-439
return success(input_data, diagnostics=dc)
```

**关键不对称**：声明初始化器循环（`:425-437`）用 `for stmt in hu.body`，**只扫顶层 units 的 body，
不进入 `contains`**；而第一循环（`:408-418`）进 `contains` 但**只走语句路径、不读 `sym.init_value`**。
即：`CHARACTER*4 var2 / 4HPOOL /` 这类声明初始化器只在顶层单元被处理（`:420-424` 注释云云）。

`_walk_body`（`:366-371`）→ `_walk_stmt`（`:311-363`）：
1. `HirDataStmt` → 对每 `pair` 调 `_resolve_pair`（`:314-317`）。
2. `HirCall` / `HirFunctionCall` → `_walk_call_args`（`:318-319`）。
3. `HirAssignment`：value 是 `HirLiteral` 时，先试 CHARACTER 候选（就地转 CHARACTER），
   否则试数值候选（`value.cpp_type = elem_type`）（`:320-332`）。
4. 表达式槽位（与 CharToHollerith 同一套属性名）逐字段 `_walk_expr`（`:333-341`）。
5. `io_list` 中**独立的 HOLLERITH 字面量**先就地转 CHARACTER（`:349-351`），再 `_walk_expr`（`:352`）。
6. `CONSTRUCT_BODY_ATTRS` 递归 `_walk_body`（`:353-357`）。
7. 若 `stmt.value` 是 `HirFunctionCall`，再 `_walk_call_args`（`:358-362`）。

`_resolve_pair`（`:88-137`）：`target_base = pair.target.split('(')[0].lower()`（`:97`），
`sym.cpp_type` 解包元素类型（`:102`）；CHARACTER 目标 → 把 `pair.value` 与
`pair.array_values` 里的 HOLLERITH 转 CHARACTER（`:108-124`）；数值目标 → 给
`pair.value.cpp_type` / 各 `av.cpp_type` 标上元素类型（`:125-136`）。

`_walk_expr`（`:273-294`）：只在 `HirBinaryOp` 上命中候选时，把 HOLLERITH 那一侧就地转
CHARACTER 并 `return 1`（`:279-285`）；否则递归左右（跳过 `None` 侧，`:287-293`）。

#### 输出与消费方

| ctx 字段 | 形态 | 写入点 | 消费方 |
|---|---|---|---|
| `hir_units`（就地改 `HirLiteral` / `HirDataPair` / `HirCallArg`；替换 `sym.init_value`） | `List[HirUnit]` | `:111,119,143,149,284,326,331,350,433,436` | `LowerToCppIRPass` 的 literal / DATA / call lowering |

#### 边界 / 顺序约束

- 必须在 `CharToHollerithPass` 之后（`pipeline_def.py:169`），即两趟 Hollerith 处理方向相反：
  Char→Hollerith 造出 HOLLERITH，Resolve 再把「目标其实是 CHARACTER」的那些退回去。
- 三个 DOM 遍历路径各异（语句 / 声明初始化器 / call args），覆盖范围见上；任何新增载体
  （如新的表达式槽位）需同步加入 `:333-338` 的元组与 `:353` 的递归，否则静默漏处理
  （`:329`、`:353` 注释云云提到 round-21 audit H-1 曾漏 SELECT CASE / ELSEWHERE）。

---

### 1.6 `LowerToCppIRPass`（`src/passes/lower_to_cppir.py`，共 4558 行）— Phase 4 主角

本文只写**这个 pass 本身**的骨架；`src/lowering/*` 的逐域语法细节见 `kernel/lowering.md`。

#### 1.6.1 声明

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `LowerToCppIRPass(Pass)` | `lower_to_cppir.py:526` |
| `name` | `"lower-to-cppir"` | `:536` |
| `requires` | 40 个字段（下见表） | `:540-556` |
| `produces` | `{"_cpp_units", "_shared_headers", "_lower_errors", "_common_data_init", "_local_data_inits", "_array_data_inits", "_equiv_data_inits", "external_module_use"}` | `:557` |
| `optional` | 未赋值 → `False` | — |
| 实例态（`__init__`） | `self._dc`；`self._lctx_cache: Optional[LowerContext]`；三个合成临时量计数器 `_temp_do_trip_counter` / `_temp_char_ret_counter` / `_temp_select_counter`；`self._proc_syms_by_file`；`self._param_index` / `_param_index_key`、`self._pv_all` / `_pv_all_key` | `:568-608` |

`requires` 全部 40 项（`:540-556`，按声明顺序）：
`hir_units, global_symbols, common_blocks_ir, file_common_blocks, equiv_groups,
flow_info, param_globals, file_includes, struct_defs, implicit_types, module_vars,
module_use_map, module_proc_map, module_rename_map, module_rename_owner,
module_visibility, external_module_use, external_struct_defs, _external_fwd_decls,
format_labels, call_arg_counts, call_arg_visible_counts, call_arg_hidden_counts,
blockdata_inits, blockdata_constructors, callee_signatures, entry_names,
array_result_functions, array_result_shapes, file_id_to_header, func_def_file,
assumed_char_returns, cray_pointer_names, cray_pointee_names, cray_ptr_to_pointees,
interface_map, bind_c_interface_names`。

**可观察的声明/行为落差（以代码为准，不作为正确性判断）**：
`_fix_common_symbolic_sizes`（`:1068-1109`）**就地改写** `ctx.common_blocks_ir` 的
`cb.size` 与 `member.array_extents`（`:1107-1109`），但 `produces` 未列 `common_blocks_ir`。
按 `AGENTS.md` 第 0 节「in-place mutation IS writing」的口径，这是一处未声明写入；
本文只记录该事实。`待确认`：是否由测试豁免（`tests/unit/test_pass_dependencies.py` 的扫描规则）。

#### 1.6.2 `run()` 逐步流程（`:960-1012`）

```
1. self._dc = DiagnosticCollector(); self._ctx = ctx                     # :961-962
2. self._lctx_cache = None; 三个计数器 = 0; self._proc_syms_by_file = None  # :972-976
3. hir_units = ctx.hir_units or None                                     # :979
   if not hir_units:                                                     # :980
       dc.error("E040", "No HIR units available — cannot lower", ...)    # :981-982
       ctx._cpp_units = []; ctx._shared_headers = {}                     # :983-984
       ctx._lower_errors = [("<pipeline>", "No HIR units")]              # :985
       return PassResult.failure(self._dc, partial_output=input_data)    # :986
4. self._fold_imported_array_extents(ctx)                                # :992
5. cpp_units, errors = self._lower_hir_units(ctx, input_data)            # :994
6. if errors: 对每条 (sp, err) dc.error("E030", f"Lowering failed for {sp}: {err}", ...)  # :996-999
7. self._fix_common_symbolic_sizes(ctx)                                  # :1002
8. shared = self._emit_shared_headers(cpp_units, ctx)                    # :1005
9. ctx._cpp_units = cpp_units; ctx._shared_headers = shared; ctx._lower_errors = errors  # :1007-1009
10. if errors: return PassResult.failure(self._dc, partial_output=input_data)  # :1010-1011
    return PassResult.success(input_data, diagnostics=self._dc)          # :1012
```

要点：
- **`_lower_errors` 是致命的**：只要非空，`run()` 返回 `failure`（`:1010-1011`）。
  但在 `fail_fast=False` 的生产路径下，管线仍继续跑 Phase 5/6（§0.4）。
- 第 3 步的空 HIR 分支也写 `_lower_errors`，保证下游读到的形态统一。
- 第 3 步先清 `_lctx_cache` **再**清计数器，是为了避免 `_invalidate_lctx` 从上一趟运行
  的缓存里把计数 harvest 回来（`:963-971` 注释云云）。

#### 1.6.3 单位 / 语句遍历顺序

**外层：按文件分组**（`_lower_hir_units`，`:1827-1849`）

```
h_units = ctx.hir_units
self._survey_units(ctx, h_units)                 # :1835  名字冲突预解
self._resolve_save_param_collisions(ctx, h_units) # :1840  file-scope 存储改名
file_units = self._group_units_by_file(h_units)  # :1841  key = hu.source_file or "_unknown_"
for source_path, units in file_units.items():    # :1844  按 dict 插入序（= hir_units 首现序）
    tu = self._lower_one_file(ctx, source_path, units, errors)   # :1845
    if tu: cpp_units.append(tu)                  # :1846-1847
return cpp_units, errors                         # :1849
```

`_group_units_by_file`（`:1140-1147`）保序（dict 首现序）。
`_survey_units`（`:820-860`）与 `_resolve_save_param_collisions`（`:862-947`）都只改
`global_symbols` 里的 `cpp_name`，**必须在任何 body lowering 之前**跑完，因为声明与引用都读 `cpp_name`。

**每文件**（`_lower_one_file`，`:1753-1825`）

```
base = stem; file_id = self._file_id_for_source(ctx, source_path)          # :1757-1758
(cpp_includes, forward_decls, file_common_blocks, local_commons_all, struct_defs)
    = self._init_file_lowering_state(ctx, file_id)                          # :1763-1764
file_level_static_vars: List[CppGlobalVar] = []                             # :1765
extern_blocks = self._lower_file_units(ctx, units, file_id, source_path,
                    file_common_blocks, file_level_static_vars, errors)     # :1767-1769
file_constructors = (ctx.blockdata_constructors or {}).get(
                    os.path.normpath(source_path), [])                       # :1771-1772
global_vars = self._build_file_storage(ctx, units, source_path,
                    file_level_static_vars, local_commons_all, common_refs)  # :1779-1781
includes = self._header_struct_includes(ctx, file_id, global_vars)          # :1786
if not extern_blocks and not file_constructors:                             # :1788
    return self._build_translation_unit(...)   # 纯声明文件也产出 TU           # :1794-1797
seen_fwd, seen_fwd_names = self._collect_generated_fwd_decls(extern_blocks, forward_decls)  # :1800-1801
self._merge_external_fwd_decls(ctx, source_path, forward_decls, seen_fwd, seen_fwd_names, cpp_includes)  # :1820-1821
return self._build_translation_unit(...)                                    # :1823-1825
```

`_lower_file_units`（`:1269-1286`）逐 unit **try/except**：异常被收进
`errors.append((source_path, f"HIR lowering: {e}"))` 后 `continue`（`:1283-1285`）——
即单 unit 崩溃不让整个文件消失，但该文件会被记为有错。

`_lower_file_unit`（`:1241-1267`）：取本 unit 的 EQUIVALENCE 组（`:1249-1254`，
键 `(file_id, hu.name.lower())`），`BLOCK_DATA` 直接 `None`（`:1260-1261`），
否则 `funcs = _lower_hir_unit_full(...)`（`:1263-1264`），每个函数包成
`CppExternBlock(functions=[func])`（`:1267`）。

`_build_translation_unit`（`:1723-1751`）构造 `CppTranslationUnit`（`header_name = f"{base}.h"`，
`:1738`）并调 `validate_translation_unit(tu)`；校验诊断**既发到 dc 也追加进 `errors`**
（`:1746-1750`）——所以 IR 校验失败同样是致命的。

**每单元**（`_lower_hir_unit_full`，`:4192-4246`）

```
name = hu.name.lower(); is_func/is_prog/is_mod = kind 判定               # :4205-4208
if is_mod: return self._lower_module_body(hu, ctx, file_static_vars, common_blocks)  # :4209-4211
declared: Dict[str, CppType] = {}
has_alt_return, unit_implicit = self._enter_unit_context(hu, ctx, declared,
                                        file_id, name, is_func, is_prog, is_mod)   # :4214-4215
body, f2c_assign_vars, is_array_ret = self._build_unit_main_body(hu, ctx, declared,
                                        name, is_func, is_mod, common_blocks, unit_implicit)  # :4217-4219
body, early_decls = self._finalize_unit_body(hu, ctx, declared, body, f2c_assign_vars,
                                        is_array_ret, equiv_groups, common_blocks,
                                        file_static_vars, is_prog, is_mod)     # :4220-4222
params, ret_type, func_name, body = self._build_unit_signature(hu, ctx, body, name,
                                        is_func, is_prog, has_alt_return, is_array_ret)  # :4224-4226
unit_params = list(self._build_unit_param_decls(ctx, hu))                # :4236-4237
if unit_params: early_decls = list(early_decls) + unit_params            # :4238-4242
body = self._bind_module_aliases(hu, ctx, body)                          # :4243
return self._unit_functions(hu, ctx, func_name, ret_type, params, early_decls,
                            body, is_prog, declared, common_blocks, equiv_groups,
                            file_static_vars, file_id)                   # :4244-4246
```

`_unit_functions`（`:4068-4096`）产出 `List[CppFunction]`：主函数（`is_program=is_prog`、
`is_bind_c=hu.is_bind_c`，`:4078-4086`）＋ 每个 ENTRY 点由
`src.lowering.entry_hir.lower_entry` 生成的函数（`:4087-4095`）。

模块走另一支：`_lower_module_body`（`:1851-2025`）先发模块级 globals，再对
`hu.contains` 逐个 `_lower_hir_unit_full(child_hu, ..., child_hu.file_id, "")`
（`:1984-2013`），并给子函数补 `cf.module_name = name`（`:2014-2018`），
首/末函数各挂注释 `namespace <n>:` / `end namespace <n>`（`:2022-2024`）。

**每单元体内的语句**（`_lower_unit_main_body` → `_lower_hir_body`）

- `_prepare_main_body`（`:2375-2418`）：无 ENTRY 时返回完整 `hu.body`（`:2385-2386`）；
  有 ENTRY 时以 `min(e.body_index)` 截断主函数体，并按 GOTO 可达性（`_scan_goto_targets`）
  把入口段中被主段跳转到的尾部并入（`:2388-2418`）。即**同一 unit 的语句可能被拆到
  主函数与 ENTRY 函数**。
- `_lower_hir_body`（`:4248-4289`）逐语句 `_lower_hir_stmt`，处理顺序：
  1. `DATA` 语句的 lowering 结果被**暂存**（`data_stmts`，`:4269-4270`）；
  2. 每条语句后 flush `lctx.pending_char_ret` 的 CHARACTER 返回物化（`:4261-4266`）；
  3. 最后把 `data_stmts` 插到**最后一个 prologue 声明之后**（`:4278-4287`），
     插入点只认 `CppVarDecl` 或 `CppF2CCommonBind`，遇到第一条别的语句即 `break`
     （`:4282-4286`）——保证 DATA 初始化在任何可执行语句之前。
- `_lower_hir_stmt`（`:4291-4323`）：先做 label 处理（共享 DO 终止标签去重、
  `HirFormat` → `None`、否则前缀 `CppLabel`，`:4296-4314`）；若语句是 `HirDataStmt`
  先调 `self._collect_data_stmt(stmt, hu, ctx)`（Pass 职责，`:4316-4318`）；
  最后委派 `src.lowering.stmt_hir._lower_stmt(stmt, hu, self._build_lower_ctx(),
  declared, call_lowerer=_lower_call, flow_info=do_flow_by_key)`（`:4320-4323`）。

#### 1.6.4 如何调用 `src/lowering/*` 的域函数

Pass 自身不做语法翻译，全部委派（导入与调用点）：

| 域 | 被调函数 | 调用点 |
|---|---|---|
| 语句 | `src.lowering.stmt_hir._lower_stmt` | `lower_to_cppir.py:4322` |
| 表达式 | `lower_expr`（来自 `src.lowering.expr_hir`） | `:4356`、`:4427`、`:4443` |
| 调用 / ABI | `_lower_call`（`src.lowering.call_hir`） | `:4323`（作为 `call_lowerer` 传入） |
| ENTRY | `src.lowering.entry_hir.lower_entry` | `:4091` |
| EQUIVALENCE 成员判定 | `src.lowering.equiv_hir.is_equiv_group_member` | `:4329`、`:4365-4366`、`:4392` |
| 模块外部数组 extent 折叠 | `src.lowering.expr_hir.mangle_external_module_extents` | `:1040-1041`、`:1060`、`:1063` |

Pass 自身负责的**跨域编排**包括：文件/单元分组、名字冲突预解、file-scope 存储装配
（PARAMETER / USE 导入 extern / 模块 globals / COMMON refs）、forward decl 合并、
共享 COMMON 头生成、DATA 分类收集、IR 校验。

#### 1.6.5 DATA 初始化分类（决定 `_common_data_init` / `_local_data_inits` / `_array_data_inits` / `_equiv_data_inits`）

入口 `_collect_data_stmt`（`:4325-4398`），对每条 `HirDataStmt`：

```
pair_info = []
for pair in stmt.pairs:                                     # :4335
    target_base = target_low.split('(')[0] if '(' in target_low else target_low  # :4337-4338
    tsym = gs.get(target_base)                              # :4339
    is_common = tsym is not None and tsym.is_common         # :4340
    pair_info.append((pair, target_base, tsym, is_common))
stmt_mixed = any(not is_common for _,_,_,is_common in pair_info)   # :4342
for pair, target_base, tsym, is_common in pair_info:        # :4343
```

分支判据（按顺序）：

1. **COMMON 收集**（`:4344-4347`）：`is_common and hu.kind not in (PROGRAM, BLOCK_DATA)`
   → `self._collect_common_data(ctx, pair, target_base, mixed=stmt_mixed)`。
2. **标量局部 DATA**（`:4348-4372`）：`not is_common and hu.kind not in (BLOCK_DATA, MODULE)
   and pair.target_substr_lo is None and pair.target_substr_hi is None` 且
   `pair.target == target_base and pair.value and not pair.array_values`：
   - `val_cpp = lower_expr(pair.value, lctx)`（`:4356`）；
   - 若 `is_equiv_group_member(...)`：`ctx._equiv_data_inits[target_base] = val_cpp.render()`（`:4365-4369`）；
   - `data_key = tsym.cpp_name or target_base`（`:4370-4371`）；
     `ctx._local_data_inits[data_key] = val_cpp.render()`（`:4372`）。
3. **数组局部 DATA**（`:4378-4397`）：`tsym.cpp_type` 是 `CppArrayType` →
   `collected = self._collect_array_data_pair(pair, target_base, tsym.cpp_type)`（`:4380-4381`）；
   非 `None` 则
   `ctx._array_data_inits.setdefault(self._current_unit_name, {}).setdefault(target_base, {}).update(collected)`（`:4383-4385`）；
   若 `pair.array_values` 且是 EQUIVALENCE 成员，则
   `ctx._equiv_data_inits[target_base] = [collected[i] for i in sorted(collected)]`（`:4391-4397`）。

`_collect_array_data_pair`（`:4399-4449`）：任一根数都表示成
`{0-based 平坦位置: 渲染值}`；**必须每个 extent 都是整型常量**否则返回 `None`（`:4414-4418`）；
值列表按列主序从下界起顺序填（`:4421-4433`）；离散元素目标 `arr(k)` / `arr(i,j)` 用
`_data_flat_pos`（`:4451-4493`）算平坦位置（单索引按平坦访问，多索引按列主序
`(i-lb0)+dim0*(j-lb1)+...`）；`CppFunctionCall` 值视为不可静态初始化，返回 `None`（`:4430-4431,4446-4447`）。

`_collect_common_data`（`:4527-4558`）：`ctx._common_data_init` 初值为 `None`，
首次写入时替换为 `collections.defaultdict(list)`（`:4541-4544`）；键 `target_base`，
值 append `(val_str, mixed)` 或数组情形 `("{" + ", ".join(val_strs) + "}", mixed)`（`:4546-4558`）。
COMMON 值的**选取策略留给 Phase 5 的 `CommonDataInitPass`**（见 §2.2）。

#### 1.6.6 `_shared_headers` 何时建立、`_cpp_units` 的形态

`_emit_shared_headers`（`:1111-1136`）：跨越所有 TU 收集带 `cpp_name` 的 COMMON block
（`:1116-1119`），按 `cpp_name` 去重（`:1123-1128`）；`all_cbs` 为空直接返回 `{}`（`:1120-1121`）；
否则用 `CppEmitter` 产出两个键：

```
{ "common_blocks.h": emitter.emit_common_blocks_header(uq),
  "common_blocks.cpp": emitter.emit_common_blocks_source(uq, bd_blocks) }   # :1132-1136
```

`bd_blocks` 是 `ctx.blockdata_inits` 的 `common_name` 集合（`:1130-1131`）。

`_cpp_units` 是 `List[CppTranslationUnit]`（`:1007`），每个 TU 含
`source_path` / `header_name` / `includes` / `cpp_includes` / `extern_c_blocks` /
`global_vars` / `common_blocks` / `forward_decls` / `struct_defs` / `constructor_functions`
（构造点 `:1737-1744`）。

#### 1.6.7 错误如何收集进 `_lower_errors`（及是否致命）

- 唯一来源是 `_lower_hir_units` 返回的 `errors` 列表（`:994`），其内容由三处 append：
  - 单 unit lowering 抛异常：`(source_path, f"HIR lowering: {e}")`（`:1284`）；
  - TU 校验诊断：`(source_path, f"IR validation {d.code}: {d.message}")`（`:1750`）；
  - 记进 dc 的每条同时进 `errors`。
- `run()` 对每条发 `E030` 诊断（`:996-999`），把列表写进 `ctx._lower_errors`（`:1009`），
  并因非空而**返回失败**（`:1010-1011`）。
- 例外路径：空 HIR 时写入 `[("<pipeline>", "No HIR units")]`（`:985`）并失败。
- 下游消费：`src/steps/step6_transpile.py:229-241` 的 `_collect_emitted_and_errors`
  把 `ctx._lower_errors` 并入总错误列表；`step6` 对失败文件写 fallback header（`:127-145`）。

#### 1.6.8 `_fix_common_symbolic_sizes` 的就地改写（`:1068-1109`）

1. 从 `ctx.param_globals` 取整值建 `_cb_param_map`（名小写，**first-wins**，`:1071-1078`）；
   为空直接返回。
2. 对 `ctx.common_blocks_ir` 每个有 `members` 的块：逐成员逐 extent：
   - extent 可转 int → 直接计入 `_count`（`:1093-1096`）；
   - 否则查 `_cb_param_map`，命中则**替换 extent 文本**并计 `_fixed = True`（`:1098-1102`）；
   - 未命中保留原串（`:1104`）。
3. 若本块有过替换且新总字节数更大 → `cb.size = _new_total`（`:1108-1109`）。
   元素默认大小 4 当 `_elem_sz <= 0`（`:1088-1089`）。

#### 1.6.9 `_fold_imported_array_extents`（`:1014-1066`）

在 lowering 之前把 **USE 导入数组**的 extent 折到定义模块的常量值：遍历
`ctx.external_module_use` 的每条记录，若 `cpp_type` 是带 extents 的 `CppArrayType`，
按记录 `module` 找定义文件（`module_file_map`，`:1042-1043`）后调
`mangle_external_module_extents`，**就地写回** `info["cpp_type"] = folded`（`:1065-1066`）。
这解释了 `external_module_use` 为何出现在 `produces`（`:557`）。

#### 1.6.10 输出与消费方汇总

| ctx 字段 | 精确形态 | 写入点 | 消费方 |
|---|---|---|---|
| `_cpp_units` | `List[CppTranslationUnit]` | `:1007`（空 HIR 时 `:983`） | Phase 5 三个 pass；`EmitPass`（`emit_pass.py:36`） |
| `_shared_headers` | `Dict[str, str]`，键 `"common_blocks.h"` / `"common_blocks.cpp"`；无 COMMON 时 `{}` | `:1008`（`:984`） | `step6_transpile._write_shared_headers`（`step6_transpile.py:147-155`） |
| `_lower_errors` | `List[Tuple[source_path:str, message:str]]` | `:1009`（`:985`） | `step6_transpile._collect_emitted_and_errors`（`step6_transpile.py:235-236`） |
| `_common_data_init` | `None` 或 `collections.defaultdict(list)`：`name → List[(val_str:str, mixed:bool)]` | `:4543-4544`、`:4554/4558` | `CommonDataInitPass`（`common_data_init.py:37`） |
| `_local_data_inits` | `Dict[str, str]`：`cpp_name/名 → 渲染值`；**每 unit 重置**（`_prep_unit_declared:3008`） | `:4372`、`:3008` | `lower_to_cppir` 自身：`:3490,3873` |
| `_equiv_data_inits` | `Dict[str, Any]`：成员名 → 渲染值（`str`）或值列表（`List[str]`）；**每 unit 重置**（`:3009`） | `:4368,4395`、`:3009` | `lower_to_cppir:2436`（作为 `equiv_data_inits=` 传给 equiv 别名发射） |
| `_array_data_inits` | `Dict[unit_name, Dict[arr_name, Dict[int, str]]]`；**只由 `default_factory` 初始化，不在 `_prep_unit_declared` 重置** | `:4383-4385` | `lower_to_cppir:3492,3890,3935` |
| `external_module_use`（就地改 `info["cpp_type"]`） | 见 `infrastructure.py:280-282` | `:1066` | 各 lowering 消费者 |
| `common_blocks_ir`（就地改 `size` / `member.array_extents`，**未在 produces 声明**） | 见上 | `:1107-1109` | `CommonDataInitPass`（`common_data_init.py:45`）、`_emit_shared_headers` 的 bd 视图 |

#### 1.6.11 边界 / 顺序约束

- 必须紧跟两个 Hollerith pass（`pipeline_def.py:168-170`），因为 lowering 直接消费其
  就地改写后的 `HirLiteral.lit_type` / `cpp_type`。
- `_survey_units`（`:835-837`）把 `gs.procedure_names()` 与 `is_external` 全局名
  转成 `abi_proc_names`，只重命名「既是函数又被当变量用」的名字（`:852-860`）；
  `_resolve_save_param_collisions`（`:926-945`）只重命名 `is_save` 的非 PARAMETER /
  非 COMMON / 非 EXTERNAL 名字。二者都在 body lowering 前完成。
- 每个 unit 入口会重置 `_local_data_inits` / `_equiv_data_inits`（`:3008-3009`），
  而 `_array_data_inits` 以 unit 名为键累积、不重置；因此同一 unit 内多次 DATA 是覆盖式
  （标量）或 update（数组），跨 unit 靠 unit 键隔离。
- 合成临时量计数器是 Pass 级权威（非 LowerContext），跨 ENTRY / label-copy 边界 harvest
  续号（`:577-620`），避免同一生成函数内重名。

---

## 2. Phase 5 — post-lowering 修补（3 个）

三个 Pass 都不造新 IR 结构，只**就地改写 `ctx._cpp_units`**（`produces` 都声明
`"_cpp_units"`）。CppIR 节点构造全部在 `src/cpp_ir/transform.py`。

### 2.1 `CrayPointerFixupPass`（`src/passes/cray_fixup.py`，共 54 行）

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `CrayPointerFixupPass(Pass)` | `cray_fixup.py:25` |
| `name` | `"cray-pointer-fixup"` | `:32` |
| `requires` | `{"_cpp_units", "global_symbols"}` | `:36` |
| `produces` | `{"_cpp_units"}` | `:37` |
| `optional` | 未赋值 → `False` | — |

#### 算法（`run`，`:39-53`）

```
cpp_units = ctx._cpp_units or []
if not cpp_units: return success(input_data)                    # :41-42
gs = ctx.global_symbols
cray_entries = [(name, sym.cray_pointer_name)                   # :46-48
                for name, sym in gs.items()
                if sym.is_cray_pointee and sym.cray_pointer_name]
if not cray_entries: return success(input_data)                 # :49-50
fixup_cray_pointers(cpp_units, gs, cray_entries)                # :52
return success(input_data)
```

注意：**pointee→pointer 映射由本 Pass 从 `global_symbols` 现算**，而非读
`ctx.cray_pointer_names` / `cray_ptr_to_pointees`（虽然后者在 `requires` 里根本没列）。

#### 委派的改写规则（`src/cpp_ir/transform.py`）

- `fixup_cray_pointers`（`:741-747`）：遍历 `tu.extern_c_blocks[*].functions[*]`，
  对每个函数体调 `fixup_function_body`。
- `fixup_function_body`（`:750-786`）：
  1. Phase 1：扫 body，用 `match_loc_assignment` 收集 `loc_targets: ptr_name → target_name`（`:756-762`）。
  2. Phase 1a：每个 `(pointee, ptr)`，若 `ptr` 在 `loc_targets` → `fixup_loc_pointer`，
     否则 `fixup_malloc_pointer`（`:767-774`）。
  3. Phase 1b：**数组 pointee 且是 LOC 型**再补一次 `fixup_malloc_pointer`，
     在首个 LOC 前插入 `set_ptr`（`:778-783`）。
  4. Phase 2：`add_set_ptr_after_assignments`（`:786`）。
- `add_set_ptr_after_assignments`（`:789-814`）：**倒序**扫描 body，对每个 Cray 指针赋值，
  若 pointee 非标量（`is_scalar_pointee`，`:817-829`）则在其后插入 `set_ptr`；
  若下一条已是同一 pointee 的 `set_ptr` 则跳过（`:806-811`）。
- 标量 pointee 的 deref 表达式由 `build_scalar_deref_expr`（`:846-855`）生成。

#### 边界 / 顺序约束

- 必须在 `LowerToCppIRPass` 之后（构造了 CppIR body 才能扫 LOC 赋值）。
- 无 Cray 指针时直接 no-op（`:49-50`），不产生任何诊断。

### 2.2 `CommonDataInitPass`（`src/passes/common_data_init.py`，共 57 行）

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `CommonDataInitPass(Pass)` | `common_data_init.py:22` |
| `name` | `"common-data-init"` | `:29` |
| `requires` | `{"_common_data_init", "_cpp_units", "common_blocks_ir"}` | `:33` |
| `produces` | `{"_cpp_units"}` | `:34` |
| `optional` | 未赋值 → `False` | — |

#### 算法（`run`，`:36-56`）

```
common_data = ctx._common_data_init
if not common_data: return success(input_data)                 # :38-39
cpp_units = ctx._cpp_units or []; if not cpp_units: return success  # :41-43
common_blocks_ir = ctx.common_blocks_ir or []
fc = ctx.fortran_compiler
for tu in cpp_units:                                          # :47
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.is_program:                               # :50
                inject_common_data_into_main(func, common_data,
                    common_blocks_ir, fc, int_width=ctx.int_width)  # :51-53
                break                                         # :54  ← 每个 TU 只注入第一个 PROGRAM
```

#### 委派的改写规则（`transform.inject_common_data_into_main`，`:583-613`）

1. `prelude, common_data_names = build_common_data_prelude(common_data, fc)`（`:598-599`）；
   `common_data_names` 为空则返回（`:600-601`）。
2. 在 `body + func.early_decls` 上收集已有 `CppVarDecl` 名（`:606-609`）。
3. `emit_common_data_decls(common_blocks_ir, common_data_names, existing_names, _all_stmts, int_width)`
   生成「缺的成员声明 + 缺的 `F2C_COMMON` 绑定」（`:610-612`）。
4. `inject_common_prelude(body, data_common_body, prelude)`（`:613`）。

**编译器相关的取值规则**（`build_common_data_prelude`，`:616-637`）：
每个 COMMON 名有 `val_list: List[(val_str, mixed)]`；
- `fc == "gfortran"`：`pick_idx = 0 if all(not m for _,m in val_list) else -1`（`:626-627`）——
  即**全部纯 COMMON 时取第一条，否则取最后一条**；
- 其他（ifort）：`pick_idx = -1`（`:628-629`）——恒取最后一条。
注意注释（`:592-595`）也这么写，代码一致。

`common_member_decls`（`:661-689`）：数组成员出 `CppVarDecl(CppArrayType)`，
标量出 `CppTemplateType(kind=KIND_COMMON_REF, init="{}")`（`:669-688`）。
`common_binding_stmt`（`:692-712`）：若已有同块 `CppF2CCommonBind` 则不重复发（`:704-710`），
否则发一条，成员按 `cb.members` 原序（`:699-701`）。
`inject_common_prelude`（`:715-730`）：先把 `data_common_body` 前插到 body 头（`:719-720`），
再把 `prelude`（DATA 赋值）插到**最后一个 `CppF2CCommonBind` 之后**（`:722-728`）；
无绑定时插到 body 头（`:730`）。

#### 边界 / 顺序约束

- 必须在 `LowerToCppIRPass` 之后（读它写的 `_common_data_init`），且在 `EmitPass` 之前。
- 只在**每个 TU 的第一个 `is_program` 函数**里注入（`:50-54`）——非 PROGRAM 单元不注入。

### 2.3 `WriteFuncHoistPass`（`src/passes/write_hoist.py`，共 42 行）

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `WriteFuncHoistPass(Pass)` | `write_hoist.py:20` |
| `name` | `"write-func-hoist"` | `:28` |
| `requires` | `{"_cpp_units"}` | `:32` |
| `produces` | `{"_cpp_units"}` | `:33` |
| `optional` | 未赋值 → `False` | — |

#### 算法（`run`，`:35-41`）

```
cpp_units = ctx._cpp_units or []
if not cpp_units: return success(input_data)     # :37-38
hoist_write_func_calls(cpp_units)                # :40
return success(input_data)
```

#### 委派的改写规则（`transform.hoist_write_func_calls`，`:1238-1246`）

遍历 `tu.extern_c_blocks[*].functions[*]`，`func.body = _process_write_hoist_body(func.body, counter)`
（`:1246`）。`_process_write_hoist_body`（`:1303-1318`）：

1. `guard_hoists = _has_goto_or_label(body)`（`:1306`）——body 内（递归）是否含 `CppGoto` / `CppLabel`
   （`:1281-1300`，递归走共享 `cpp_stmt_body_attrs`）。
2. 逐语句先递归处理嵌套体（`_walk_write_hoist_children`，`:1309`、`:1321-1333`）。
3. `CppWriteStmt` 且 `_should_hoist` 成立 → `_hoist_write`：
   - `_should_hoist`（`:1258-1265`）：非 `internal_file`、`len(items) == 1`、
     唯一 item 是非内建用户函数调用（`CppF2CAbiCall` 或 `not is_intrinsic` 的 `CppFunctionCall`，`:1249-1255`）。
   - `_hoist_write`（`:1268-1278`）：建 `_f2c_wtmp_{n}` 临时（`CppVarDecl(type=auto, init_expr=item)`，
     `:1272-1276`），把 `items[0]` 换成 `CppVariableRef(tmp)`（`:1277`），返回 `[temp_decl, stmt]`。
   - 若 `guard_hoists` 为真，把两条包进 `CppCompound`（`:1312-1313`），否则平铺 extend（`:1315`）。

#### 边界 / 顺序约束

- 必须在 `LowerToCppIRPass` 之后、`EmitPass` 之前；只改 `func.body`，不动其它字段。
- 临时量计数器 `itertools.count()` 是**跨 TU 单调**的（`:1242`），保证整批唯一。

---

## 3. Phase 6 — 发射（1 个）

### 3.1 `EmitPass`（`src/passes/emit_pass.py`，共 73 行）

| 项 | 值 | 行号 |
|---|---|---|
| 类名 | `EmitPass(Pass)` | `emit_pass.py:17` |
| `name` | `"emit"` | `:28` |
| `requires` | `{"_cpp_units", "mixed_build"}` | `:32` |
| `produces` | `{"_emitted"}` | `:33` |
| `optional` | 未赋值 → `False` | — |

#### 算法（`run`，`:35-73`）

```
cpp_units = ctx._cpp_units
emitted = {}
file_id_by_source = {hu.source_file: hu.file_id
                     for hu in getattr(ctx, 'hir_units', [])}        # :38-41
session_has_program = not ctx.mixed_build                            # :53
for tu in cpp_units:                                                 # :55
    sp = tu.source_path
    file_flags = flags_for_file(ctx, file_id_by_source.get(sp, ''))   # :57
    cpp_src = emit_translation_unit(tu,
        compiler=file_flags.compiler, int_width=file_flags.int_width,
        real_width=file_flags.real_width, source_map=ctx.source_map,
        session_has_program=session_has_program)                      # :58-65
    emitted[sp] = {"cpp": cpp_src,
                   "h": emit_header(tu),
                   "map": extract_line_map(cpp_src)}                  # :66-70
ctx._emitted = emitted                                                # :72
return success(input_data)
```

要点：
- `session_has_program = not ctx.mixed_build`（`:53`）——把 `mixed_build`（ModuleUsePass
  计算，注释云云 `:43-52`）取反后逐 TU 传给 emitter，驱动 `F2C_MIXED_BUILD`。
  代码事实只有取反与传参，语义解释见注释。
- 每个 TU 单独取 `flags_for_file`（`:57`），所以同名文件不同 `file_id` 可带不同宽度/编译器标志。
- 不产出任何错误/诊断，也不检查 `cpp_units` 为空。

#### 输出 `ctx._emitted` 的精确形态

`ctx._emitted: Dict[source_path:str, Dict[str, Any]]`，内层三键：

| 键 | 值 | 来源 |
|---|---|---|
| `"cpp"` | `.cpp` 源文本 `str` | `emit_translation_unit(tu, ...)` |
| `"h"` | `.h` 源文本 `str` | `emit_header(tu)` |
| `"map"` | 行映射（`extract_line_map(cpp_src)` 的返回） | 用于写出 `<base>.map.json` |

#### 文件粒度与命名（消费方 `src/steps/step6_transpile.py`）

- `_collect_emitted_and_errors`（`:229-241`）：读 `ctx._emitted` / `ctx._shared_headers` /
  `ctx._lower_errors`；`source_paths` 中解析成功却没出现在 `emitted` 的文件补记
  `(sp, "no output from pipeline")`（`:237-240`）。
- `_write_output_files`（`:69-125`）：对每个 `(sp, src)`，`base = stem(sp)`，
  写出 `{base}.cpp` / `{base}.h`；`src["map"]` 非空时再写 `{base}.map.json`（`:114-119`）。
  目录由 `src.output_layout.assign_dirs` / `stem_key` 决定（`:61-66`），**不是扁平输出**
  （`:82-85` 注释云云，LAPACK 有 96 个跨目录同名 basename）。
- `_write_shared_headers`（`:147-155`）：把 `ctx._shared_headers` 的两个键按原文件名
  （`common_blocks.h` / `common_blocks.cpp`）写到输出目录。
- 失败文件不写 `.cpp`，改由 `_write_fallback_headers`（`:127-145`）写一个只含函数名
  声明的 fallback `.h`。

#### 边界 / 顺序约束

- 是管线**最后一个 pass**（`pipeline_def.py:181-183`，编号 42）。
- 若 `LowerToCppIRPass` 在 `fail_fast=False` 下失败，`EmitPass` 仍会对已成功的 TU 发射
  （§0.4）。
- `header_name` 在 lowering 时定为 `f"{base}.h"`（`lower_to_cppir.py:1738`），但真正的文件名
  由 step6 依据 source path 再算一次；`emit_header` 只返回文本，不决定路径。

---

## 4. ctx 字段形态总表（Phase 4/5/6 相关）

| 字段 | 精确类型 / 形态 | 声明处 | 生产者 | 消费者 |
|---|---|---|---|---|
| `_cpp_units` | `List[CppTranslationUnit]` | `infrastructure.py:296` | `LowerToCppIRPass:1007` | Phase5 三者、`EmitPass:36` |
| `_shared_headers` | `Dict[str, str]`（键 `common_blocks.h` / `common_blocks.cpp`） | `:297` | `LowerToCppIRPass:1008` | `step6:147`、`step6:234` |
| `_emitted` | `Dict[source_path, {"cpp":str, "h":str, "map":Any}]` | `:298` | `EmitPass:72` | `step6:233` |
| `_lower_errors` | `List[Tuple[str, str]]` | `:299` | `LowerToCppIRPass:1009,985` | `step6:235` |
| `_common_data_init` | `None` 或 `defaultdict(list)`：`name → List[(val_str, mixed:bool)]` | `:301` | `LowerToCppIRPass:4543` | `CommonDataInitPass:37` |
| `_local_data_inits` | `Dict[str, str]`（每 unit 重置） | `:302` | `LowerToCppIRPass:4372,3008` | `LowerToCppIRPass:3490,3873` |
| `_equiv_data_inits` | `Dict[str, Any]`（`str` 或 `List[str]`；每 unit 重置） | `:307` | `LowerToCppIRPass:4368,4395,3009` | `LowerToCppIRPass:2436` |
| `_array_data_inits` | `Dict[unit, Dict[arr, Dict[int,str]]]`（不每 unit 重置） | `:315` | `LowerToCppIRPass:4383` | `LowerToCppIRPass:3492,3890,3935` |
| `param_globals` | `List[7-tuple]`：`(name, cpp_type, init_str, source_file, cpp_name, unit, is_module)` | 声明于 PassContext（非 `_` 前缀） | `ParamCollectPass:80` | `BlockDataGenPass`、`LowerToCppIRPass`（多处） |
| `param_values_by_unit` | `Dict[(file_id, unit_low), Dict[name, init_str]]` | 同上 | `ParamCollectPass:81` | `BlockDataGenPass:94`、`LowerToCppIRPass:113` |
| `blockdata_constructors` | `Dict[source_file, List[CppFunction]]` | 同上 | `BlockDataGenPass:143` | `LowerToCppIRPass:1771` |
| `global_symbols`（就地改 `is_save` / `is_parameter` / `cpp_name`） | `ScopedSymbolTable` | 同上 | `SaveParamPass`、`LowerToCppIRPass:_survey_units` / `_resolve_save_param_collisions` | 全线 |
| `hir_units`（就地改字面量 / 初始化器 / DATA 对） | `List[HirUnit]` | 同上 | `CharToHollerithPass`、`HollerithResolvePass` | `LowerToCppIRPass` |
| `external_module_use`（就地改 `info["cpp_type"]`） | `Dict[(file_id,unit), Dict[name, dict]]` | `:282` | `LowerToCppIRPass:1066` | 各 lowering 消费者 |
| `common_blocks_ir`（就地改 `size` / `member.array_extents`；**未列入 produces**） | `List[CppCommonBlock]` | 同上 | `LowerToCppIRPass:1107-1109` | `CommonDataInitPass:45`、`_emit_shared_headers` |

---

## 5. 关键顺序约束一览

| 约束 | 依据 |
|---|---|
| `SaveParamPass` → `ParamCollectPass` → `BlockDataGenPass` → `CharToHollerithPass` → `HollerithResolvePass` → `LowerToCppIRPass` | `pipeline_def.py:164-171` |
| 两个 Hollerith pass 方向相反：Char→Hollerith 在前，Hollerith→CHARACTER/标注在后 | `pipeline_def.py:168-169`；`char_to_hollerith.py:169-177` 制造 HOLLERITH；`hollerith_resolve_pass.py:108-136` 分流 |
| `BlockDataGenPass` 必须在 `LowerToCppIRPass` 前，因为后者构造 TU 时读 `blockdata_constructors` | `lower_to_cppir.py:1771-1772` |
| `_survey_units` / `_resolve_save_param_collisions` 必须在任何 body lowering 前，因为二者改 `cpp_name` | `lower_to_cppir.py:1835,1840` |
| Phase 5 三个 pass 顺序 `CrayPointerFixup → CommonDataInit → WriteFuncHoist` | `pipeline_def.py:174-178` |
| `EmitPass` 是最后一个 pass | `pipeline_def.py:181-183` |
| `fail_fast=False` 时失败 pass 之后仍继续，Phase 5/6 在部分 IR 上运行 | `infrastructure.py:560-563`；`step6_transpile.py:206` |

---

## 6. `待确认` 清单

1. `LowerToCppIRPass` 的 `produces`（`:557`）未列 `common_blocks_ir`，而
   `_fix_common_symbolic_sizes` 就地改了它（`:1107-1109`）；是否被
   `tests/unit/test_pass_dependencies.py` 的扫描规则豁免，未在本文件对应源码中确认。
2. `CrayPointerFixupPass` 的 `requires` 未列 `cray_pointer_names` 等字段，pass 改为从
   `global_symbols` 现算（`cray_fixup.py:46-48`）；其与 `ctx.cray_ptr_to_pointees`
   之间是否有其他消费者，本文未追（超出本文件范围）。
3. `ParamCollectPass` 对 `init_str == ""` 的 PARAMETER 仍追加进 `param_globals`
   （`:203` 不在 `if init_str` 内），此路径的实际触发条件与下游影响未逐案验证。
