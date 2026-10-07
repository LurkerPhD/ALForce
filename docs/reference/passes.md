# 参考 — 42 个 Pass

> **这是速查表**（一屏看完名字与 req/prod）。要**逐行级**理解每个 pass 的算法、
> 写出的 ctx 字段精确形态与顺序约束，读 [`../kernel/passes-phase1.md`](../kernel/passes-phase1.md)、
> [`../kernel/passes-phase2.md`](../kernel/passes-phase2.md)、
> [`../kernel/passes-phase3.md`](../kernel/passes-phase3.md)、
> [`../kernel/passes-phase4-6.md`](../kernel/passes-phase4-6.md)；
> pass 基础设施契约见 [`../kernel/pass-infrastructure.md`](../kernel/pass-infrastructure.md)。

> 权威定义：`src/passes/pipeline_def.py`。
> `requires`/`produces` 由脚本从源码 AST 抽取（`tests/unit/test_pass_dependencies.py`
> 也用同样的方式校验）。
> `req` = 读的 ctx 字段；`prod` = 写的 ctx 字段（含就地修改）。

---

## 表

| Phase | # | 类 | `name` | `req` | `prod` |
|---|:--:|---|---|---|---|
| 1 | 0 | `FortranASTToHIRPass` | `ast-to-hir` | `parse_result` | `hir_units` |
| 1 | 1 | `HIRValidationPass` | `hir-validate` | `hir_units` | — |
| 1 | 2 | `SymbolCollectorPass` | `symbol-collect` | `hir_units` | `global_symbols`, `_cray_pointer_map` |
| 1 | 3 | `ModuleUsePass` | `module-use` | `global_symbols`, `hir_units` | `external_module_use`, `external_struct_defs`, `global_symbols`, `mixed_build`, `module_proc_map`, `module_rename_map`, `module_rename_owner`, `module_use_map`, `module_vars`, `module_visibility` |
| 1 | 4 | `CrayPointerResolverPass` | `cray-pointer-resolver` | `_cray_pointer_map`, `global_symbols` | `cray_pointee_names`, `cray_pointer_names`, `cray_ptr_to_pointees`, `global_symbols` |
| 1 | 5 | `StatementFunctionPass` | `stmt-func-detect` | `global_symbols`, `hir_units` | `global_symbols`, `hir_units` |
| 1 | 6 | `ImplicitResolverPass` | `implicit-resolver` | `_cray_pointer_map`, `global_symbols`, `hir_units`, `module_use_map` | `global_symbols`, `implicit_types` |
| 1 | 7 | `EntryExpanderPass` | `entry-expander` | `hir_units` | `entry_info` |
| 2 | 8 | `KindResolutionPass` | `kind-resolution` | `external_module_use`, `global_symbols`, `hir_units`, `module_vars` | `external_module_use`, `global_symbols`, `hir_units`, `module_vars` |
| 2 | 9 | `CharLenResolutionPass` | `char-len-resolution` | `external_module_use`, `global_symbols`, `hir_units`, `module_vars` | `external_module_use`, `global_symbols`, `hir_units`, `module_vars` |
| 2 | 10 | `CommonLayoutPass` | `common-layout` | `global_symbols`, `hir_units` | `common_layouts` |
| 2 | 11 | `EquivAnalyzerPass` | `equiv-analyzer` | `hir_units` | `equiv_groups` |
| 2 | 12 | `CommonLoweringPass` | `common-lowering` | `common_layouts`, `equiv_groups`, `global_symbols`, `implicit_types` | `common_blocks_ir`, `file_common_blocks` |
| 2 | 13 | `BlockDataPass` | `blockdata` | `equiv_groups`, `global_symbols`, `hir_units` | `blockdata_inits` |
| 2 | 14 | `TypeDeclPass` | `type-decl` | `hir_units`, `mixed_build`, `module_vars` | `bind_c_interface_names`, `bind_c_interface_params`, `interface_map`, `struct_defs`, `type_decls` |
| 2 | 15 | `DeclResolutionPass` | `decl-resolution` | `external_module_use`, `global_symbols`, `implicit_types`, `module_vars`, `type_decls` | `external_module_use`, `global_symbols`, `module_vars` |
| 2 | 16 | `ParamTypeResolutionPass` | `param-type-resolution` | `global_symbols`, `hir_units`, `implicit_types` | `hir_units` |
| 2 | 17 | `FormatCollectorPass` | `format-collector` | `hir_units` | `format_labels` |
| 2 | 18 | `NamelistResolvePass` | `namelist-resolve` | `hir_units` | — |
| 2 | 19 | `CrossFileMapPass` | `cross-file-map` | `hir_units` | `file_id_to_header`, `func_def_file` |
| 2 | 20 | `CharLenPass` | `char-len` | `global_symbols`, `hir_units` | `assumed_char_params`, `assumed_char_returns`, `global_symbols`, `hir_units` |
| 2 | 21 | `ArrayResultPass` | `array-result` | `global_symbols`, `hir_units` | `array_result_functions`, `array_result_shapes` |
| 2 | 22 | `CalleeSignaturePass` | `callee-signature` | `hir_units` | `callee_signatures`, `entry_names` |
| 3 | 23 | `OperatorOverloadResolvePass` | `operator-overload-resolve` | `global_symbols`, `hir_units`, `interface_map` | `hir_units` |
| 3 | 24 | `FlowAnalysisPass` | `flow-analysis` | `hir_units` | `flow_info` |
| 3 | 25 | `GenericInterfaceResolvePass` | `generic-interface-resolve` | `global_symbols`, `hir_units`, `interface_map`, `module_proc_map` | `hir_units` |
| 3 | 26 | `CrossFileIncludePass` | `cross-file-include` | `entry_info`, `file_id_to_header`, `func_def_file`, `global_symbols`, `hir_units`, `interface_map`, `struct_defs`, `type_decls` | `file_includes` |
| 3 | 27 | `ExprTypeResolutionPass` | `expr-type-resolution` | `callee_signatures`, `external_module_use`, `external_struct_defs`, `global_symbols`, `hir_units`, `interface_map`, `module_rename_map`, `struct_defs` | `hir_units` |
| 3 | 28 | `CallABIClassifierPass` | `call-abi-classifier` | `callee_signatures`, `global_symbols`, `hir_units` | `hir_units` |
| 3 | 29 | `CallArgCountPass` | `call-arg-count` | `hir_units` | `call_arg_counts`, `call_arg_hidden_counts`, `call_arg_visible_counts` |
| 3 | 30 | `ForwardDeclPass` | `forward-decls` | `array_result_functions`, `bind_c_interface_names`, `bind_c_interface_params`, `callee_signatures`, `entry_names`, `func_def_file`, `global_symbols`, `hir_units`, `implicit_types`, `interface_map`, `module_proc_map`, `module_rename_map`, `module_rename_owner`, `struct_defs` | `_external_fwd_decls` |
| 3 | 31 | `HIRPreLoweringValidationPass` | `hir-pre-lowering-gate` | `external_module_use`, `global_symbols`, `hir_units`, `module_rename_map` | — |
| 4 | 32 | `SaveParamPass` | `save-param` | `equiv_groups`, `external_module_use`, `global_symbols`, `hir_units`, `module_use_map` | `global_symbols` |
| 4 | 33 | `ParamCollectPass` | `param-collect` | `external_module_use`, `global_symbols`, `hir_units` | `param_globals`, `param_values_by_unit` |
| 4 | 34 | `BlockDataGenPass` | `blockdata-gen` | `blockdata_inits`, `common_layouts`, `param_globals`, `param_values_by_unit` | `blockdata_constructors` |
| 4 | 35 | `CharToHollerithPass` | `char-to-hollerith` | `global_symbols`, `hir_units` | `hir_units` |
| 4 | 36 | `HollerithResolvePass` | `hollerith-resolve` | `global_symbols`, `hir_units` | `hir_units` |
| 4 | 37 | `LowerToCppIRPass` | `lower-to-cppir` | （30+ 字段，见下） | `_array_data_inits`, `_common_data_init`, `_cpp_units`, `_equiv_data_inits`, `_local_data_inits`, `_lower_errors`, `_shared_headers`, `external_module_use` |
| 5 | 38 | `CrayPointerFixupPass` | `cray-pointer-fixup` | `_cpp_units`, `global_symbols` | `_cpp_units` |
| 5 | 39 | `CommonDataInitPass` | `common-data-init` | `_common_data_init`, `_cpp_units`, `common_blocks_ir` | `_cpp_units` |
| 5 | 40 | `WriteFuncHoistPass` | `write-func-hoist` | `_cpp_units` | `_cpp_units` |
| 6 | 41 | `EmitPass` | `emit` | `_cpp_units`, `mixed_build` | `_emitted` |

---

## `LowerToCppIRPass` 的完整 `requires`

（本文件上表省略。）

```
_external_fwd_decls, array_result_functions, array_result_shapes,
assumed_char_returns, bind_c_interface_names, blockdata_constructors,
blockdata_inits, call_arg_counts, call_arg_hidden_counts,
call_arg_visible_counts, callee_signatures, common_blocks_ir,
cray_pointee_names, cray_pointer_names, cray_ptr_to_pointees, entry_names,
equiv_groups, external_module_use, external_struct_defs, file_common_blocks,
file_id_to_header, file_includes, flow_info, format_labels, func_def_file,
global_symbols, hir_units, implicit_types, interface_map, module_proc_map,
module_rename_map, module_rename_owner, module_use_map, module_vars,
module_visibility, param_globals, struct_defs
```

它是全库 `requires` 最长的一个 —— lowering 是"把所有分析结果一次性消费掉"的地方。

---

## 按阶段快速索引

| 想在代码里找…… | 看哪个 pass |
|---|---|
| COMMON 布局/偏移 | `common-layout` → `common-lowering` |
| EQUIVALENCE 组 | `equiv-analyzer` |
| 符号表入口 | `symbol-collect` |
| module / USE 映射 | `module-use` |
| 调用 ABI/槽位 | `call-abi-classifier` → `call-arg-count` |
| 表达式类型 | `expr-type-resolution` |
| 前向声明 | `forward-decls` |
| HIR 校验 / H007 / H008 | `hir-validate` / `hir-pre-lowering-gate` |
| HIR → CppIR | `lower-to-cppir` |
| CppIR → 文本 | `emit` |

---

## 顺序约束速查（别搞反）

1. `stmt-func-detect` **在** `implicit-resolver` **之前**（否则 'redefinition of and_'）。
2. `expr-type-resolution` **在** `call-abi-classifier` **之前**（隐藏 CHARACTER 长度取自实参语义类型）。
3. `call-abi-classifier` **在** `call-arg-count` **之前**（槽位数含隐藏长度槽）。
4. `call-abi-classifier` **在** `forward-decls` **之前**（extern 预留槽数）。
5. `hir-pre-lowering-gate` **在 Phase 3 最后**（要求符号表/外模 map/表达式类型都已填充）。

出处：`src/passes/pipeline_def.py:99-161`。
