# Lowering 层：HIR → CppIR 的逐域翻译

> 本文档面向完全不熟悉本项目的读者。所有结论均以代码本身为依据，逐条附
> `相对路径:行号`。仓库中的 docstring / 注释若与代码不一致，本文标注
> **「注释云云，代码未证实」** 并给出代码实际行为。无法从代码确定的写 `待确认`。
>
> 调研基线：`git rev-parse --short HEAD` = `d55c9607`（分支 `corpus-agnostic-onboarding`）。

---

## 0. 定位：lowering 在流水线中的位置

ALForce 是 Fortran → C++ 的转译器，采用 LLVM 风格的 Pass 流水线。三层中间表示
（`AGENTS.md` "IR Layer Separation"）：

```
dict AST ──[analysis]──→ HIR ──[lowering]──→ CppIR ──[emit]──→ C++ 文本
```

**lowering 层负责第二段**：把 Fortran 语义明确的 HIR 节点逐构造翻译成 C++ 语义的
CppIR 节点。它**不做**分析（调用图、类型推断由 Phase 1–3 的分析 pass 完成），
**不做** C++ 语法文本生成（由 `src/cpp_ir/emitter.py` 完成）。

`src/lowering/` 共 10 个文件、19 504 行（`src/lowering/*.py` 与 `src/cpp_ir/{nodes,expressions,cpp_types}.py`
行数实测）。模块与职责对照 `src/lowering/__init__.py:1-10` 的 docstring：

| 文件 | 行数 | 职责 |
|---|---|---|
| `src/lowering/expr_hir.py` | 4680 | HIR 表达式 → `CppExpression` |
| `src/lowering/stmt_hir.py` | 4953 | HIR 语句 → `CppStatement` |
| `src/lowering/call_hir.py` | 863 | HIR 调用 + ABI 实参包装 |
| `src/lowering/decl_hir.py` | 204 | 隐式声明生成 |
| `src/lowering/common_hir.py` | 358 | COMMON 绑定 |
| `src/lowering/io_hir.py` | 1035 | I/O 语句 lowering |
| `src/lowering/equiv_hir.py` | 3270 | EQUIVALENCE 别名 |
| `src/lowering/entry_hir.py` | 1238 | ENTRY 点函数拆分 |
| `src/lowering/unit_hir.py` | 299 | 单元签名 / 形参组装 |
| `src/lowering/__init__.py` | 10 | 仅包 docstring，无代码 |

参照的 CppIR 类型定义（本文只引用类型名，不展开内部）：

| 文件 | 行数 | 内容 |
|---|---|---|
| `src/cpp_ir/nodes.py` | 793 | 语句/声明/单元节点（`CppStatement` 家族） |
| `src/cpp_ir/expressions.py` | 1358 | 表达式节点（`CppExpression` 家族） |
| `src/cpp_ir/cpp_types.py` | 443 | C++ 类型节点（`CppType` 家族） |

### 0.1 层间依赖方向（硬约束）

`AGENTS.md` 规则 6 要求「lowering 只依赖 cpp_ir 与 abi，绝不反向」。代码证实：

- `src/lowering/expr_hir.py:24-56` 只 import `src.cpp_ir.*`、`src.abi.*`、`src.type_mapping`、
  `src.symbol_table`、`src.hir.*`、`src.intrinsics`、`src.pipeline_utils` —— **不 import 任何 `src/passes/*`**。
- `src/lowering/entry_hir.py:32-33` 对 `passes.infrastructure.PassContext` 用 `TYPE_CHECKING` 守卫，
  运行时不 import `passes`。
- `src/lowering/entry_hir.py:144-146` 显式注释：「`lowering` must not import `passes`（layer contract）」，
  因此 `_hir_scan_goto_targets` 从 `src.hir.nodes` 取 `CONSTRUCT_BODY_ATTRS` 而非从 `src.passes.hir_utils`。

反向依赖只有一处且是**有意的、参数化的**：`entry_hir` 的函数接收 `pass_inst`（Pass 实例）为
第一个参数（`src/lowering/entry_hir.py:7-11` docstring 自述这是「transitional pattern」），
以便复用 Pass 的 lowering 方法。`lower_entry` 通过 `pass_inst._lower_hir_stmt(...)` /
`pass_inst._build_lower_ctx()` 回调（`src/lowering/entry_hir.py:331, 1017, 1051`）。
这是**运行期回调**，不是 import 依赖。

---

## 1. 公共入口与调度

lowering 没有单一的总入口；Pass 层（`src/passes/lower_to_cppir.py`）按域调用各模块的
公共函数。Pass 的 import 清单即公共 API 面（`src/passes/lower_to_cppir.py:44-58`）：

```python
from src.lowering.expr_hir import lower_expr, LowerContext, expr_to_str          # :44
from src.lowering.stmt_hir import lower_stmt as _lower_stmt                      # :45
from src.lowering.stmt_hir import _is_deferred_char_object                       # :46
from src.lowering.call_hir import lower_call as _lower_call                       # :47
from src.lowering.decl_hir import build_implicit_decls as _build_implicit_decls   # :48
from src.lowering.common_hir import build_common_bindings as _build_common_bindings  # :49
from src.lowering.common_hir import collect_unit_common_order as _collect_unit_common_order  # :50
from src.lowering.unit_hir import (is_assumed_char_return, build_unit_params,
                                   hidden_ret_params, unit_signature,
                                   unit_trailing_return, finalize_params)         # :51-58
```

另外 `src/passes/lower_to_cppir.py:2431-2433` 延迟 import `emit_equiv_aliases`、
`src/passes/lower_to_cppir.py:4089` 延迟 import `lower_entry`、`stmt_hir` 在
`src/lowering/stmt_hir.py:4521` 延迟 import `io_hir.lower_io`。

### 1.1 五个域入口的签名与分派方式

| 入口 | 位置 | 签名 | 分派方式 |
|---|---|---|---|
| `lower_expr` | `src/lowering/expr_hir.py:368` | `(expr: Optional[HirExpr], ctx: LowerContext) -> Optional[CppExpression]` | `isinstance` 链（见 §1.2） |
| `lower_stmt` | `src/lowering/stmt_hir.py:65` | `(stmt, hu, ctx, declared, call_lowerer=None, flow_info=None) -> Optional[List[CppStatement]]` | `type(stmt)` 精确类型查表（见 §1.3） |
| `lower_call` | `src/lowering/call_hir.py:571` | `(stmt: HirCall, ctx: LowerContext) -> Optional[List[CppStatement]]` | 分支判定（见 §8） |
| `lower_io` | `src/lowering/io_hir.py:723` | `(stmt: HirIoStmt, ctx, format_labels=None, hir_units=None) -> Optional[List[CppStatement]]` | `io_type` 字符串分派（见 §5） |
| `lower_entry` | `src/lowering/entry_hir.py:880` | `(pass_inst, hu, entry, ctx, declared, common_blocks, equiv_groups, file_static_vars, file_id="") -> Optional[CppFunction]` | 单点，无分派 |

### 1.2 表达式分派：`lower_expr` → `_lower_expr_impl`

`lower_expr`（`src/lowering/expr_hir.py:368-378`）只做一件事：调 `_lower_expr_impl`
并把 `expr.source_loc` 回填到结果（`:375-377`）。

`_lower_expr_impl`（`src/lowering/expr_hir.py:381-423`）是**唯一的表达式分派点**，
用 `isinstance` 顺序判定，共 10 个分支：

| 判别式（行号） | 目标函数 |
|---|---|
| `isinstance(expr, HirLiteral)`（`:393`） | `_lower_literal`（`:394`） |
| `isinstance(expr, HirVariable)`（`:395`） | `_lower_variable`（`:396`） |
| `isinstance(expr, HirArrayRef)`（`:397`） | `_lower_array_ref`（`:398`） |
| `isinstance(expr, HirSubstringRef)`（`:399`） | `_lower_substring_ref`（`:400`） |
| `isinstance(expr, HirBinaryOp)`（`:401`） | `_lower_binary_op`（`:402`） |
| `isinstance(expr, HirUnaryOp)`（`:403`） | `_lower_unary_op`（`:404`） |
| `isinstance(expr, HirFunctionCall)`（`:405`） | `_lower_function_call`（`:406`） |
| `isinstance(expr, HirArrayConstructor)`（`:407`） | `_lower_array_constructor`（`:408`） |
| `isinstance(expr, HirImpliedDo)`（`:409`） | `_lower_implied_do`（`:410`） |
| `isinstance(expr, HirMemberAccess)`（`:411`） | `_lower_member_access`（`:412`） |
| 兜底（其余一切） | **`raise PipelineError`**（`:419-422`），消息含类型名与 `repr` |

兜底是**响亮失败**而非静默回退，注释（`:414-418`）自述这是刻意的（audit 10.5-11）。
注意：`HirCallArg` **不在**该链中——它由 `_call_args_exprs`（`src/lowering/expr_hir.py:2681-2695`）
剥壳后交给 `lower_expr`。

### 1.3 语句分派：`lower_stmt` 的类型表

`lower_stmt`（`src/lowering/stmt_hir.py:65-87`）→ `_lower_stmt_impl`（`:90-116`）：

1. **label 前置**（`:97-107`）：若 `stmt.label` 非 0，先构造 `CppLabel(label=stmt.label)`（`:100`），
   临时把 `stmt.label = 0`（`:102`），**递归调用 `lower_stmt`**（`:103`），恢复（`:104`），
   返回 `[lbl_stmt] + inner`（`:106`）。唯一例外：`HirFormat` 带 label 时直接 `return None`（`:98-99`）
   —— FORMAT 不产生任何 CppIR，连 label 也不发射。
   > 注意（`src/lowering/stmt_hir.py:672` 附近的外部发现）：此实现**在异常路径下无
   > `try/finally`**，`stmt.label` 可能残留。这是 `stmt` 对象被就地修改，与模块
   > docstring 宣称的「All functions are pure」（`src/lowering/stmt_hir.py:4-5`）存在张力。
2. **查表分派**（`:109-116`）：`handler = _LOWER_DISPATCH.get(type(stmt))`（`:113`），
   命中则调用（`:115`），未命中 `return None`（`:116`）。即**按 Python 精确 `type()`**，非 isinstance。
3. 结果非空时回填 `source_loc`（`src/lowering/stmt_hir.py:82-86`）。

`_LOWER_DISPATCH` 在模块末尾 `src/lowering/stmt_hir.py:4929-4953` 注册，共 **22 条**：

| HIR 类型 | 注册行 | 适配器 / 处理器 |
|---|---|---|
| `HirDeclaration` | `:4930` | `_lower_hir_decl(s, ctx, d)` |
| `HirAssignment` | `:4931` | `_lower_hir_assign(s, ctx)` |
| `HirCall` | `:4932` | `_dispatch_call`（优先注入的 `call_lowerer`，否则 `_lower_hir_call_builtin`） |
| `HirIf` | `:4933` | `_lower_hir_if` |
| `HirDoLoop` | `:4934` | `_lower_hir_do` |
| `HirGoto` | `:4935` | `_lower_hir_goto` |
| `HirReturn` | `:4936` | `_lower_hir_return` |
| `HirStop` | `:4937` | `_lower_hir_stop` |
| `HirContinue` | `:4938` | `None`（无操作） |
| `HirCppDirective` | `:4939-4940` | `[CppPreprocDirective(text=s.text)]` |
| `HirDataStmt` | `:4941` | `_lower_hir_data` |
| `HirIoStmt` | `:4942` | `_lower_hir_io`（委派 `io_hir.lower_io`） |
| `HirArithmeticIf` | `:4943` | `_lower_hir_arithmetic_if` |
| `HirSelectCase` | `:4944` | `_lower_hir_select_case` |
| `HirAllocate` | `:4945` | `_lower_hir_allocate` |
| `HirDeallocate` | `:4946` | `_lower_hir_deallocate` |
| `HirWhere` | `:4947` | `_lower_hir_where` |
| `HirForall` | `:4948` | `_lower_hir_forall` |
| `HirPointerAssignment` | `:4949` | `_lower_hir_pointer_assign` |
| `HirNullify` | `:4950` | `_lower_hir_nullify` |
| `HirCycle` | `:4951` | `_lower_hir_cycle` |
| `HirExit` | `:4952` | `_lower_hir_exit` |

**未注册**（落到 `return None`，`:116`）：`HirFormat`（`:98-99` 显式返回 None）、
`HirStructureDef` / `HirInterfaceBlock` / `HirUseStmt` / `HirCrayPointerStmt` / `HirEquivStmt`
（这些在 Pass 层单独处理，不进入语句 lowering）。`HirElseIf` / `HirCase` / `HirElsewhere`
不是独立语句，而作为宿主节点的字段内联处理（`:2955-2960`、`:3483-3498`、`:4180-4188`）。
**不存在** `HirAssociate` / `HirBlock` 节点（`src/hir/nodes.py` 中无此类）。

### 1.4 Pass 层的编排（`LowerToCppIRPass`）

`src/passes/lower_to_cppir.py`（4558 行）是**薄编排层**，docstring（`:1-15`）自述
「ONLY handles: iterating HIR units, assembling final CppFunction, ENTRY delegation」。
其自身**不 import 任何 `src/lowering/*` 之外的 lowering 逻辑**（`:44-58`）。

单单元主流程（`_build_unit_main_body` `:3048-3063`）：

1. `_lower_unit_main_body`（`:3065-3087`）→ `_lower_hir_body(main_body, hu, ctx, declared)`
   —— 逐语句调 `self._lower_hir_stmt`（`:4293-4323`），后者委派 `stmt_hir.lower_stmt`
   并注入 `call_lowerer=_lower_call`（`src/passes/lower_to_cppir.py:4322-4323`）。
2. `_dedup_unit_body`（`:3089`）—— 去重 `CppVarDecl`。
3. `_add_unit_return_var`（`:3124`）—— 返回变量声明。
4. `_add_unit_implicit_decls`（`:3169`）→ 委派 `decl_hir.build_implicit_decls`（`:3198`）。

收尾流程（`_finalize_unit_body` `:3280-3314`）：

1. `_save_body_inits`（`:3327`）→ 2. `_hoist_unit_saves`（`:3352`）→ 3. `_strip_save_assignments`（`:3474`）
→ 4. `_hoist_equiv_save_storage`（`:2420`）→ 5. `_unit_common_exclusions`（`:3722`）→
6. `_apply_unit_common`（`:3761`，内部调 `common_hir.build_common_bindings` `:3769`）→
7. `_finish_unit_body`（`:3303` 附近的 `_apply_array_result_view`）。

EQUIVALENCE 别名在 `src/passes/lower_to_cppir.py:2431-2433` 调 `emit_equiv_aliases`。
ENTRY 点在 `src/passes/lower_to_cppir.py:4089-4091` 调 `lower_entry`。

---

## 2. 域：expr_hir —— 表达式 lowering

**HIR 表达式 → `CppExpression`**。文件 = 4680 行，纯函数式，上下文经 `LowerContext` 显式传入
（`src/lowering/expr_hir.py:1-7` 模块 docstring）。

### 2.1 映射表：Fortran 表达式构造 → CppIR 节点

| HIR 节点 | 目标函数（行号） | 产出 CppIR 节点 | 备注 |
|---|---|---|---|
| `HirLiteral` | `_lower_literal`（`:512`） | `CppLiteral` / `CppStringLiteral` / `CppFunctionCall`（complex/hollerith） | 见 §2.3 |
| `HirVariable` | `_lower_variable`（`:1177`） | `CppVariableRef` / `CppPtrDeref` / `CppLiteral("nullptr")` | 10 路优先级，见 §2.2 |
| `HirArrayRef`（无 range） | `_lower_array_ref`（`:1978`） | `CppFortranArrayRef` / `CppArrayRef` / `CppSliceRef` / `CppFunctionCall`(vector_subscript) | 见 §4 |
| `HirArrayRef`（含 range） | `_lower_array_slice`（`:1335`） | `CppSliceRef` + `CppSliceRange` | 见 §4.3 |
| `HirSubstringRef` | `_lower_substring_ref`（`:2139`） | `CppSubstringRef` / `CppMemberAccess` / `CppFortranArrayRef` | 见 §4.5 |
| `HirBinaryOp` | `_lower_binary_op`（`:2454`） | `CppBinaryOp` / `CppFunctionCall`(pow) | 运算符表 `_FORTRAN_OP_MAP`（`:2430-2440`） |
| `HirUnaryOp` | `_lower_unary_op`（`:2578`） | `CppUnaryOp` / `CppLiteral` / `CppParenExpr` | |
| `HirFunctionCall` | `_lower_function_call`（`:2600`） | 见 §7 | |
| `HirArrayConstructor` | `_lower_array_constructor`（`:4245`） | `CppInitializerList` / 裸 `f2c::ido` | |
| `HirImpliedDo` | `_lower_implied_do`（`:4261`） | `CppFunctionCall`(ido/ido_ref) / `CppLambdaExpr` | |
| `HirMemberAccess` | `_lower_member_access`（`:4569`） | `CppMemberAccess` / `CppSliceRef` / `CppFunctionCall`(ido) | |

### 2.2 `_lower_variable`（`:1177-1253`）的 10 路优先级

顺序即优先级，逐条（行号）：

1. `name = expr.name.lower()`（`:1186`）。
2. `if name in ctx.optional_params:` → `_lower_optional_param_ref`（`:1191-1192`），产出
   `CppPtrDeref(ptr_name=_p_<name>, target_type=<type>)`（`:1256-1269`）。
3. `ret = _ret_var_name(name, ctx)` 非 None → `CppVariableRef(name="_ret_<name>_")`（`:1195-1197`）。
4. `external_module_var_ref(name, ctx)` 非 None → 返回（`:1201-1203`）——USE 导入外部模块变量，
   走 `F2C_ABI_MODULE` mangled 符号（`:825-868`）。
5. `intrinsic_module_constant_ref(name)`（`:1211`）：`"nullptr"` → `CppLiteral("nullptr")`（`:1216-1217`），
   否则 `CppVariableRef(name=c_ref)`（`:1218`）——如 `ISO_FORTRAN_ENV` 的 `ERROR_UNIT` → `f2c::error_unit`。
6. 本模块 PUBLIC 变量（host association）→ `_own_module_var_ref`（`:1227-1229`）。
7. `_is_unit_param(name, ctx)` → `_cpp_var_ref(name, ctx)`（`:1234-1235`）。
8. `orig_name = resolve_rename(name, ctx)`（`:1238`），若不同 → 用 `orig_name`（`:1239-1240`）——USE 改名。
9. `_cpp_var_ref(name, ctx)`（`:1243-1245`）——读符号表 `cpp_name`（DeclResolutionPass 写的权威名）。
10. `name.upper() in _FITC or name.upper() in _IN` → `CppVariableRef(name=emit_abi_func_name(name))`
    （`:1249-1251`）——intrinsic 名撞车时转 ABI 名。
11. 兜底 `CppVariableRef(name=name)`（`:1253`）。

`_cpp_var_ref`（`:1283-1288`）读 `sym.cpp_name`。名字权威链：符号表 `cpp_name`（DeclResolutionPass）
> `safe_ident`（`src/abi/mangle.py`）。

### 2.3 字面量 `_lower_literal`（`:512-568`）

按 `lit_type` 分支，逐条：

- **INTEGER**（`:518`）：带 `expr.kind` 时（如 `2_8`）产
  `CppLiteral(value=f"{tname}({value})", lit_type="INTEGER")`（`:527`）——拼**函数式转换语法**
  `f2c_i8(2)`；类型名取自 `expr.cpp_type`（`_emit_type_str`，`:526`）。无 kind → 剥后缀
  （`split_literal_kind_suffix`，`:528`）。
- **REAL / DOUBLE**（`:531`）：`split_literal_kind_suffix`（`:538`）取 `(v, kind)`；补 `.0`（`:539-540`）；
  单精度（`rw <= 4`）追加 `"f"` 后缀（`:541-544`）；`lit_type` 保留 `DOUBLE`/`REAL` 区分
  （`:548-549`），供 `CppF2CArg` 决定临时量宽度。
- **LOGICAL**（`:551`）：`"true"`/`"false"`（`:552-557`）。
- **CHARACTER**（`:559`）→ `_lower_char_literal`（`:464-473`）：去引号（`:467-471`，Fortran 双写引号还原）
  + 转义 `\` 与 `"`（`:472`），产 `CppStringLiteral`（`:473`）。
- **COMPLEX / DOUBLE_COMPLEX**（`:562`）→ `_lower_complex_literal`（`:476-495`）：列表值走
  `complex_ctor_name(...)`（`f2c_c8`/`f2c_c16`，`:489`），标量值走 `CppLiteral`（`:495`）。
- **HOLLERITH**（`:565`）→ `_lower_hollerith_literal`（`:498-509`）：`hollerith_type_name`（`:508`）
  产 `f2c::hollerith<T>` 调用，`<T>` 取自 `expr.cpp_type`（`_get_hollerith_template_type`，`:429-451`）。
- 兜底 `CppLiteral(value=str(value))`（`:568`）。

### 2.4 二元 / 一元运算

`_lower_binary_op`（`:2454-2575`）：
1. lower 两侧（`:2457-2458`），任一 None → None。
2. `op == "**"` → `CppFunctionCall(name=_rn("pow"), ...)`（`:2465-2470`）。
3. `op == "="` → 取 RHS（`:2473-2474`，关键字实参）。
4. `op == "//"` → 先试 `constant_fold_string_concat`（`:2479`），否则 `CppBinaryOp(op=" + ")`（`:2482`）。
5. **子串比较分支**（`:2486-2555`）：当 `op in _SUBSTR_COMPARE_RUNTIME`（`:2446-2451`）且
   至少一侧是 `CppSubstringRef` 时，把单字符子串与单字符字面量降为直接比较（`:2547-2555`）。
6. 通用：`cpp_op = _FORTRAN_OP_MAP.get(op)`（`:2571`），None → None，否则 `CppBinaryOp`（`:2575`）。

`_FORTRAN_OP_MAP`（`:2430-2440`）把 Fortran 拼写映射到 C++ 运算符文本，如
`.EQ.`→`" == "`、`.AND.`→`" && "`、`.EQV.`→`" == "`、`.NEQV.`→`" != "`、`"//"`→`" + "`。

`_lower_unary_op`（`:2578-2593`）：`-` 字面量折叠为负数字面量（`:2587-2588`）；`.NOT.` → `CppUnaryOp(op="!")`
（`:2590-2591`）；兜底 `CppParenExpr(CppLiteral(f"{op}{operand.render()}"))`（`:2593`）——拼语法。

> **整数回绕**（`:2557-2570` 注释）：普通 C++ 运算符即正确（补码回绕），只有算术 IF 走
> `f2c::arith_if_neg/zero`（在 `stmt_hir` 处理，见 §3.6）。

### 2.5 `LowerContext`（`:88-250`）

`@dataclass`，docstring（`:90-93`）宣称「不可变上下文，全部字段来自上游 pass，lowering 期间不修改」。
字段分组（行号）：

- **单元身份**：`unit_name`（`:96`）、`parent_unit_name`（`:97`）、`current_hu`（`:102`，R12 用，
  回答「本单元自己声明了什么」，符号表按 NAME 键无法回答）、`result_name`（`:103`）、
  `entry_names`（`:104`）、`optional_params`（`:105`）、`unit_param_names`（`:106`）。
- **全局知识**：`global_symbols: ScopedSymbolTable`（`:114`，**语义权威**）、`contained_names`（`:115`）、
  `cray_pointer_names`（`:116`）、`cray_pointee_names`（`:117`）、`cray_ptr_to_pointees`（`:118`）、
  `own_module_vars`（`:119`）。
- **ABI / 类型**：`int_width`（`:122`）、`real_width`（`:123`）、`finit_local_zero`（`:126`）、
  `fortran_compiler`（`:127`）。
- **预计算分析数据**：`call_arg_counts`（`:130`）、`call_arg_visible_counts`（`:131`）、
  `call_arg_hidden_counts`（`:132`）、`equiv_groups`（`:133`）、`assumed_char_returns`（`:134`）、
  `array_result_functions`（`:135`）、`array_result_shapes`（`:136`）、`param_globals`（`:137`）。
- **assumed-char/数组返回物化**：`pending_char_ret`（`:150-151`）、`char_ret_temp_counter`（`:152`）。
- **计数 DO / SELECT 临时量计数器**：`do_trip_counter`（`:166`）、`select_counter`（`:180`）；
  注释（`:156-165`、`:168-179`）说明计数器**必须放在 Pass 上**（`LowerContext` 在
  unit/ENTRY/label 边界重建，per-ctx 计数器会重启撞名）。
- **alternate return / ASSIGN**：`has_alt_return`（`:183`）、`assigned_targets`（`:189`）、
  `assign_label_codes`（`:190`）；property `use_label_codes`（`:192-196`，`ifort and int_width==8`）。
- **派生类型**：`struct_types`（`:199`）、`struct_members`（`:207`）。
- **其它**：`format_labels`（`:210`）、`module_proc_map`（`:213`）、`module_rename_owner`（`:218`）、
  `callee_signatures`（`:221`）、`subroutine_entry_names`（`:222`）、`file_id`（`:225`）、
  `module_rename_map`（`:226`）、`external_module_use`（`:239-240`）、`interface_map`（`:243`）、
  `bind_c_interface_names`（`:244`）、`implicit_types`（`:247`）、`is_read_context`（`:250`）。

> **代码 vs 注释的偏差**：`_host_associated_symbol`（`src/lowering/expr_hir.py:2120`）读
> `getattr(ctx, 'parent_file_id', '')`，但 `LowerContext` **未声明 `parent_file_id` 字段**
> （字段清单 `:95-250` 无此项），故该值恒为空串。这是「注释云云」之外的实际缺陷。

---

## 3. 域：stmt_hir —— 语句 lowering

**HIR 语句 → `CppStatement`**。4953 行，纯函数式（`src/lowering/stmt_hir.py:1-6`）。共 115 个
顶层/嵌套 `def`。文件本身不构造 I/O（全部委派 `io_hir`）也不构造表达式（全部委派 `expr_hir`）。

### 3.1 映射表：Fortran 语句 → CppIR 节点

| HIR 语句 | 目标函数（行号） | 产出 CppIR 节点 |
|---|---|---|
| `HirAssignment`（标量/元素） | `_lower_hir_assign`（`:153`） | `CppExprStmt` + `CppBinaryOp` |
| `HirAssignment`（section） | `_lower_hir_slice_assign`（`:2278`） | `CppSliceRef` / `CppRowRef` / `CppColRef` / `CppFor` / `CppCompound` |
| `HirIf` | `_lower_hir_if`（`:2939`） | `CppIf`（+ `CppLabel`） |
| `HirDoLoop`（计数） | `_lower_counted_do`（`:3006`） | `CppFor` + `CppVarDecl` |
| `HirDoLoop`（runtime 步长） | `_lower_counted_do_tripcount`（`:3255`） | `CppFor` + `CppVarDecl` + `CppIf` |
| `HirDoLoop`（DO WHILE / 无限） | `_lower_hir_do`（`:2974`） | `CppWhile` |
| `HirGoto` | `_lower_hir_goto`（`:3563`） | `CppGoto` / `CppSwitch` |
| `HirArithmeticIf` | `_lower_hir_arithmetic_if`（`:3680`） | `CppIf`(×2) + `CppGoto` |
| `HirSelectCase` | `_lower_hir_select_case`（`:3469`） | `CppSwitch` / `CppIf` 链 + `CppVarDecl` |
| `HirReturn` | `_lower_hir_return`（`:3507`） | `CppReturn` |
| `HirStop` | `_lower_hir_stop`（`:3549`） | `CppExprStmt` + `CppFunctionCall`(stop) |
| `HirAllocate` | `_lower_hir_allocate`（`:3731`） | `CppMethodCall`(resize/set_lbound) + `CppIf` |
| `HirDeallocate` | `_lower_hir_deallocate`（`:3869`） | `CppMethodCall`(deallocate) + `CppIf` |
| `HirPointerAssignment` | `_lower_hir_pointer_assign`（`:4238`） | `CppBinaryOp` / `CppMethodCall`(bind_slice/bind_to) |
| `HirNullify` | `_lower_hir_nullify`（`:4360`） | `CppFunctionCall`(.nullify) / `CppLiteral("nullptr")` |
| `HirCycle` / `HirExit` | `_lower_hir_cycle`（`:4395`）/ `_lower_hir_exit`（`:4403`） | `CppContinue` / `CppBreak` / `CppGoto(name=...)` |
| `HirWhere` | `_lower_hir_where`（`:4146`） | `CppWhereStmt` + `CppElsewhere` |
| `HirForall` | `_lower_hir_forall`（`:4204`） | `CppForallStmt` + `CppForallIndex` |
| `HirDataStmt` | `_lower_hir_data`（`:4415`） | `CppExprStmt` / `CppInitializerList` / `CppSliceRef` |
| `HirIoStmt` | `_lower_hir_io`（`:4519`） | 委派 `io_hir.lower_io` |
| `HirDeclaration` | `_lower_hir_decl`（`:4587`） | `CppVarDecl`（+ `CppExprStmt`/`CppMethodCall`） |
| `HirCppDirective` | 注册表 `:4939` | `CppPreprocDirective` |
| `HirContinue` | 注册表 `:4938` | `None` |

### 3.2 赋值 lowering（`_lower_hir_assign` `:153-230`）—— 判定顺序

1. **切片赋值**：`_is_slice_assign(stmt)`（`:155`，判据 `:343-350`：目标 `HirArrayRef` 含 list/tuple
   下标，或 `HirSubstringRef` 有 start/end）→ `_lower_hir_slice_assign`。
2. **module 整数组赋值**：`_lower_module_array_whole_assign`（`:163-165`，定义 `:409-504`）；
   目标解析 `_resolve_module_array_target`（`:359-406`）。
3. **语句函数定义**：`stmt.is_stmt_func` → `_lower_hir_stmt_func`（`:168-169`）。
4. **`ASSIGN label TO var`**：`stmt.is_assign_stmt` → `_lower_assign_stmt`（`:172-173`）。
5. **CHARACTER*(*)/数组返回函数调用**：`_lower_func_ret_call`（`:176-178`）。
6. **普通路径**（`:181-230`）：lower 目标与值（`:181-182`）→ `_rename_ret_target`（`:187`）→
   `_char_literal_single_quote`（`:195`）。
7. **whole-array 自累加融合**（`:213-228`）：`_whole_array_compound_candidate`（`:239-290`）+
   RHS 是 `HirBinaryOp` 且 `right` 非 None → `A = A <op> X` 改写成 `A <op>= X`：
   `CppBinaryOp(left=tgt, op=f" {stmt.value.op}= ", right=val_rhs)`（`:227-228`）。
   **这是性能关键**：见 §4.6 与 §10.2 的背景。
8. 兜底 `CppExprStmt(CppBinaryOp(left=tgt, op=" = ", right=val))`（`:230`）。

`_COMPOUND_OPS = {"+","-","*","/"}`（`:236`）——`.EQ.` 类逻辑运算与 `**` 刻意不在内
（无 C++ 复合形式或语义不同，`:233-235`）。

`_whole_array_compound_candidate`（`:239-290`）的**全部**结构判定（无硬编码名）：

1. `not isinstance(val, HirBinaryOp) or val.op not in _COMPOUND_OPS` → False（`:260-261`）。
2. `not isinstance(val.left, HirVariable) or not val.left.name` → False（`:262-263`）。
3. `isinstance(stmt.target, HirArrayRef)` → False（`:266-267`，元素赋值不融合）。
4. `not isinstance(stmt.target, HirVariable)` → False（`:268-269`）。
5. `val.left.name.lower() != name` → False（`:273-274`，**左侧必须是自引用**）。
6. `sym = ctx.global_symbols.get(name)`；`sym is None or not sym.is_array` → False（`:280-282`；
   注释 `:275-279` 说明整数组 lower 后是裸 `CppVariableRef`，与标量形状不可分，必须查符号表）。
7. `_has_ranged_subscript(val.right)` → False（`:288-289`，RHS 读 section 的保持不动）。

**整数组 vs 标量广播**由 `_rhs_is_array_valued`（`:507-549`）判定：RHS 是数组值（intrinsic
`ARRAY_VALUED_INTRINSICS`（`:519-521`）、`ctx.array_result_functions`（`:522-523`）、符号表
数组（`:524-525`）、`HirSubstringRef`（`:529-530`）、section `HirArrayRef`（`:537-538`）、
`HirImpliedDo`（`:539-540`））→ 整拷贝；否则逐元素广播（`_lower_module_array_whole_assign`
`:461-504` 的 `_f2c_wi` 循环）。

### 3.3 DO 循环 lowering

`_lower_hir_do`（`:2974-3003`）：
1. 先 lower 循环体（`:2978`）。
2. **共享终止标签**（`:2983-2984`）：`is_shared = flow_info['_shared']` 含 `terminal_label`；
   非共享且 `not body_has_goto_to(body, terminal_label)` 时从体内剔除该 `CppLabel`（`:2988-2989`）。
3. `is_do_while and while_condition` → `CppWhile(cond)`（`:2992-2996`）。
4. 无循环变量（无限 DO）→ `CppWhile(CppLiteral("true"))`（`:2999-3002`）。
5. 否则 `_lower_counted_do`（`:3003`）。

**计数 DO**（`_lower_counted_do` `:3006-3112`）：

1. 循环变量取符号表 `cpp_name`（`:3012-3014`）——C++ 关键字名如 `IF` → `if_`。
2. start 缺省 `"1"`（`:3015`），end 缺省 `"1"`（`:3016`），step 缺省 None（`:3017`）。
3. `comp_op, incr = _do_loop_compare(var, step_s)`（`:3024`，定义 `:3229-3237`）：
   `comp_op = " >= "`（负步长）或 `" <= "`（`:3235`）；`incr = f"{var} += {step_s}"` 或 `f"++{var}"`（`:3236`）。
4. **COMMON 成员循环变量**（`:3040`）：直接复用 `common_ref`，**不发射局部 decl**（`:3109-3110`）。
5. **runtime 符号步长 → `_lower_counted_do_tripcount`**（`:3048-3051`，判据 `_do_step_is_runtime` `:3240-3252`）。
   原因（`:3042-3047`）：Fortran 在入口固定 trip count，负的 runtime 步长会让
   `for(i=1;i<=n;i+=k)` 变成无限循环，而 Fortran 执行零次。
6. **终值提升**（`:3066-3091`）：非常量终值提升为 `_do_end_{n}` 局部（计数器 `ctx.do_trip_counter += 1`），
   产出 `[CppVarDecl, CppExprStmt(end_n = _init_rhs)]`，`bound_ref = CppVariableRef(end_n)`。
   原因（`:3053-3065`）：F2018 11.1.7.4.3 要求循环控制参数在入口只求值一次；C 的 for 比较每次重求，
   且 `-fno-strict-aliasing`（`void*` ABI 必需）下 g++ 无法证明体内存储不撞界，会在体内重建界。
7. `loop_cond = CppBinaryOp(CppVariableRef(var), comp_op, bound_ref)`（`:3093-3094`）。
8. `loop = CppFor(init=f"{var} = {start_s}", cond_obj=loop_cond, incr=incr, body=body)`（`:3107-3108`）。
9. 循环变量在 **for 之外**声明（`:3111`）——Fortran 循环结束后变量保留终值（`:3026-3028`）。

**runtime 步长 trip-count**（`_lower_counted_do_tripcount` `:3255-3328`）：

- 计数器 `ctx.do_trip_counter += 1`，`step_n/trip_n/it_n = _do_step_{uniq}/_do_trip_{uniq}/_do_it_{uniq}`
  （`:3284-3288`）。
- **trip-count 公式**（`:3301-3304`）：`trip_n = ((<end>) - (<start>) + step_n) / step_n`，
  随后 `if (trip_n < 0) trip_n = 0;`（`:3305-3310`）。即 F2018 11.1.7.4 的
  `MAX(0, (end-start+step)/step)`。
- 循环形如 `for (var = start, it = 0; it < trip_n; ++it, var += step_n)`（`:3313-3318`）。

**共 3 处的 DO 循环形态**：计数 DO（静态步长）= `CppFor` 比较式；runtime 步长 = `CppFor` trip-count 式；
DO WHILE / 无限 DO = `CppWhile`。**计数 DO 恒为 C++ `for`**，绝不用 while。

### 3.4 GOTO / label

`_lower_hir_goto`（`:3563-3587`）4 路分派：

| 形态 | 判据 | 产出 |
|---|---|---|
| 无条件 `GOTO N` | `not is_computed and not is_assigned`（`:3571`） | `CppGoto(label=N)`（`:3573`） |
| computed `GOTO (L1..Ln), I` | `is_computed and computed_labels`（`:3576`） | `CppSwitch`，case 值从 1 起（`:3604-3611`） |
| assigned 有列表 `GOTO var, (L..)` | `is_assigned and computed_labels`（`:3580`） | `CppSwitch`（`:3614-3644`） |
| assigned 无列表 `GOTO var` | `is_assigned`（`:3584`） | `CppSwitch` + default `CppBreak`（`:3647-3677`） |

- 数字 label：`CppLabel(label=N)`（`src/lowering/stmt_hir.py:100`），`CppGoto(label=N)`（`:3573`）。
- computed GOTO 每 case：`CppGoto(label) + CppExprStmt(CppLiteral("break"))`（`:3606-3610`）。
- assigned GOTO：`ctx.use_label_codes` 时 switch on label 变量（`:3620-3634`），否则 switch on
  `_f2c_assign_{var}`，case 值 = label 号（`:3635-3644`）。
- **构造名 label**：`CppLabel(name=f"f2c_continue_{cname}")` / `f"f2c_exit_{cname}"`（`:3206-3209`、`:3223-3225`）；
  对应 `CppGoto(name=...)`（`:4399`、`:4407`）——命名空间与数字 label 分开（`CppGoto`/`CppLabel`
  同时有 `label:int` 与 `name:str`）。
- **FORMAT label**：带 label 的 `HirFormat` 直接丢弃（`:98-99`）。

### 3.5 IF / SELECT CASE

`_lower_hir_if`（`:2939-2971`）：条件 `lower_expr`（`:2943`）；then/else body（`:2947-2949`）；
**else-if 链按 `reversed(stmt.else_if_blocks)` 由内向外包 `CppIf`**（`:2955-2960`）；
有 else → 3 参 `CppIf`（`:2964`），无 → 2 参（`:2966`）；`endif_label` 作为 `CppLabel`
追加在 if 块之后（`:2969-2970`）。逻辑运算不在本文件（由 `lower_expr` 产出）。

`_lower_hir_select_case`（`:3469-3500`）：
1. 选择表达式不可 lower → None（`:3473-3475`）。
2. **`_has_open_range_selector`（`:3350-3362`）或 `_selects_on_character`（`:3331-3347`）→ if-else 链**
   （`:3477-3479`），定义 `_lower_select_case_as_if_chain`（`:3403-3466`）：
   引入 `_f2c_sw_val_{n}` 临时量（计数器 `ctx.select_counter`，`:3424-3425`），
   CHARACTER → `auto`，否则整型（`:3435-3436`）。
3. 否则 `CppSwitch`（`:3500`）：每 case `_lower_body` + `CppBreak()`（`:3483-3484`，阻止 fallthrough）；
   default → `CppCase(value="", is_default=True)`（`:3487`）；区间 selector →
   `CppCase(value=f"{val} ... {hi}")`（`:3490-3493`）——**`lo ... hi` 是 GNU C++ case-range 扩展**
   （非标准 C++）。

### 3.6 其余语句要点

- **算术 IF**（`_lower_hir_arithmetic_if` `:3680-3728`）：当条件已是 `CppBinaryOp(op=" - ")` 时用
  `CppFunctionCall(_rn("ARITH_IF_NEG"/"ARITH_IF_ZERO"))`（`:3713-3719`），否则普通比较（`:3720-3722`）；
  产出 `[_cmp("<", pos...), _cmp("==", ...), CppGoto(pos_label)]`（`:3724-3728`）。理由（`:3683-3702`）：
  补码回绕判号，避免 g++ 把 `A-B<0` 重写为 `A<B`。
- **RETURN**（`_lower_hir_return` `:3507-3546`）：alternate 索引 → `CppReturn(str(index))`（`:3519-3521`）；
  函数 assumed-char/数组返回 → `CppReturn("")`（`:3530-3540`）；普通函数 → `CppReturn(f"_ret_{name}_")`（`:3541`）；
  PROGRAM → `CppReturn("0")`（`:3542-3543`）。
- **STOP**（`_lower_hir_stop` `:3549-3560`）：`f2c::stop` 运行时调用（数字码或字符串消息）。
  **PAUSE 无独立节点**（`src/hir/nodes.py` 无 `HirPause`），若归入 `HirStop` 则走 STOP 路径（待确认）。
- **ALLOCATE**（`:3731-3866`）：`CppMethodCall(target, "resize", dims)`（`:3826-3832`）+
  `set_lbound`（`:3771-3788`）+ STAT 的 `CppIf(stat == 0)` 保护（`:3757-3769`）。
- **WHERE**（`_lower_hir_where` `:4146-4197`）：产出 `CppWhereStmt`（字段 `loop_bound/mask_var/loop_var/body/elsewhere`，
  `:4190-4197`）；**实际 for 循环由 emitter 生成**（`src/cpp_ir/emitter.py:898`）；嵌套 WHERE
  不产生新循环，只产生 if-else 链（`:4113-4143`）。`ELSEWHERE` → `CppElsewhere`（`:4180-4188`）。
- **FORALL**（`:4204-4231`）：`CppForallStmt` + `CppForallIndex`（`:4228-4231`）；循环同样由 emitter 生成
  （`src/cpp_ir/emitter.py:958`）。
- **DATA**（`_lower_hir_data` `:4415-4455`）：COMMON 且非 PROGRAM 单元 → 直接 `continue`（跳过，`:4425-4430`）；
  子串 DATA → `CppSliceRef`（`:4433-4449`）。
- **显式声明**（`_lower_hir_decl` `:4587-4609`）：逐 `sym` 先 `_decl_should_skip`（`:4532-4583`，
  返回跳过原因字符串）→ `_decl_already_declared`（`:4612-4638`，DIMENSION-only 可把标量升级为数组）→
  `_decl_resolve_cpp_type`（`:4641-4685`）→ `_decl_emit_var`（`:4839-4920`）。
  **符号表角色是权威的**：`_decl_should_skip`（`:4557-4569`）读 `cur_sym.used_as_function` /
  `is_stmt_func` / `is_procedure and not used_as_variable`——即「本单元如何使用这个名字」由
  unit-scope 符号回答，不重算（符合 `AGENTS.md` 规则 8）。

---

## 4. 数组与 section（性能与正确性的核心）

### 4.1 核心事实：列主序线性化**不再在 lowering 层**

Fortran 是列主序、默认 1-based；C++ 内置数组是行主序、0-based。本项目采用**「布局不动，
下标由运行时容器换算」**策略。关键证据：

- `src/hir/dim_expr.py:246-254`：注释明示「ALWAYS the Fortran spelling: the element is `k(i)`，
  never a flat `k[i-lb]`。**the raw-array branch that used to compute a column-major flat offset
  here is gone.**」——即 **lowering 层不再拼列主序线性化表达式**。
- `src/lowering/expr_hir.py:1605-1633`：`_lower_cstyle_ref` 的非 param 分支注释自述
  「The folded `name[(i) + (j)*n]` branch that used to live here was the FLAT half of
  `elem_form_of`, and it is gone」，实际 `return CppFortranArrayRef(name=safe_name, indices=indices)`
  （`:1633`）——**原始 Fortran 下标**交给容器的 1-based `operator()`。
- `src/runtime/array_v2.h:515-564`：容器定义 `operator()(int i)` / `operator()(I... idx)`，
  **overload family**（含切片），无 `operator[]`（`src/lowering/stmt_hir.py:2235-2237` 注释明示
  「the runtime defines no `operator[]`」）。

**结论**：列主序 stride 计算是**运行时容器（`f2c::arr` / `farrs` / `fortran_array`）的职责**，
不是 lowering 层的职责。lowering 只保证把**原始 Fortran 下标**交给正确的容器。

### 4.2 仍在 lowering 层做的下标换算（全清单）

只有三处：

| 行号 | 表达式 | 语境 | 产出节点 |
|---|---|---|---|
| `src/lowering/expr_hir.py:1563` | `f"({idx.render()} - 1)"` | 点分名结构成员 `s.flags(i)` | `CppArrayRef`（0-based `[]`） |
| `src/lowering/expr_hir.py:1574` | `f"({idx.render()} - {lb})"` | param 的 `adj_indices`（lb 可非 1） | 供 `_lower_cstyle_param` |
| `src/lowering/expr_hir.py:1898-1901` | `CppDeref(CppPtrAdd(CppAddrOf(name), offset="(i-lb, j-lb)"))` | **标量 param 当数组用**（F77 传标量给数组）指针算术 | `CppDeref` + `CppPtrAdd` |

其余**全部**路径产 `CppFortranArrayRef(name=..., indices=<原始 Fortran 下标>)`（`:1601`、`:1633`、
`:1868`、`:1888`、`:1893`、`:1931-1933`、`:1973-1975`、`:2072-2075`），lb 减法由容器 `operator()` 完成。

**section 全长公式**仍在 lowering 层拼：`hi = ({extent}) + ({lb}) - 1`（`:1426`、`:2278`），
因为 `:` 需要在编译期展开成全范围。

### 4.3 `_lower_array_ref`（`:1978-2075`）—— 数组元素入口

1. `has_range = any(isinstance(i,(list,tuple)) for i in expr.indices)`（`:1981`）。
2. `name = resolve_rename(...)`（`:1983`）；`sym = ctx.global_symbols.get(name)`（`:1984`）。
3. `is_param = _is_unit_param(name, ctx) or sym.is_dummy`（`:1994-1995`）。
4. `safe_name = sym.cpp_name if ... else _safe_array_name(name)`（`:1996`）。
5. `has_range` → `_lower_array_slice`（`:1998-2006`）。
6. 逐标量下标 lower（`:2009-2014`），None → `CppLiteral("0", INTEGER)`。
7. USE 导入外部模块数组 → `_lower_external_module_array`（`:2024-2028`）。
8. 本模块 PUBLIC 数组（host association）→ 同 `_lower_external_module_array`（`:2042-2047`）。
9. **向量下标**（`:2052-2060`）：idx 是数组变量 → `CppFunctionCall(_rn("vector_subscript"), [a] + indices)`。
10. `_lower_cstyle_ref`（`:2068-2070`）。
11. 兜底 `CppFortranArrayRef(name=safe_name, indices=indices)`（`:2072-2075`）。

### 4.4 `_use_cstyle_subscript`（`:1728-1773`）与**陈旧 docstring**

该谓词判定「是否用 C-style `[]`」。它返回 True 的三类（`:1747-1773`）：

1. PARAMETER 数组常量（`param_global_is_bare_array`，`:1747-1749`）——file-scope static 裸 C 数组。
2. **本地常量 extent + 数值元素的 `f2c::arr`**（`:1761-1765`）。
3. 标量 fundamental / 非数组模板 / param 数组（`:1766-1773`）。

> **陈旧 docstring（重要）**：`_use_cstyle_subscript` 的注释（`:1751-1760`）与
> `_arr_extents_constant_nonzero`（`:1702-1725`）的 docstring 声称该分支会 emit
> 「branch-free `operator[]` flat `name[(j-1)*rows+(i-1)]`」。**代码未证实**：其唯一消费者
> `_lower_cstyle_ref` 在非 param 分支已改为 `CppFortranArrayRef`（`:1633`，注释 `:1606-1632`
> 自承 flat 分支「is gone」）。因此第 2 类分支虽仍返回 True，但已不再产生 flat `[]`。
> 第 1 类（PARAMETER 裸数组）仍走 `CppArrayRef`（`_lower_cstyle_ref:1564` 只对点分名，
> 或 `_lower_cstyle_param` 落到指针算术）。

### 4.5 多维切片 `_lower_array_slice`（`:1335-1545`）

逐维（`for dim_pos, i in enumerate(expr.indices)`，`:1386`）：

- **range 维**（`isinstance(i, (list, tuple))`，`:1387`）：
  1. 求声明下界 `_lb_s`（默认 `"1"`，`:1391`；从 `sym.dimensions[dim_pos].lower` 或 `lower_expr`，
     `:1392-1402`）。
  2. `lo = lower_expr(i[0])`（`:1403`）；有 `i[1]` → `hi_s`（`:1404-1406`）。
  3. **`:` 全范围**（`i[1] is None`，`:1407`）：
     - 描述符（`is_descriptor`）→ `hi_s = "0"`（`:1416-1419`，运行时 full-range 标记）。
     - 否则 `hi_s` 从 imported extents 或本地 dims 展开：`f"({_ext_s})+({_lb_s})-1"`（`:1423-1426`）；
       或从 `sym.dimensions` 的 `upper`/`upper_expr`（`:1427-1444`）；
       或 `dim_expr in (":","*")`（延迟/假定大小）→ `hi_s = ""`、`_lb_s = ""`（`:1445-1454`，**界省略**，
       由数组自身解析）。
  4. `lo_s = lo.render() if lo else ("0" if is_descriptor else _lb_s)`（`:1483`）。
  5. **stride**：`i[2]` 非 None 且非 1 → `CppSliceRange(..., step=step.render())`（`:1485-1494`）。
- **标量维**（`:1497-1508`）：`CppSliceRange(kind="index", lo=ss)`——**降秩**
  （`A(:,:,K)` → `arr<T,2>`；注释 `:1500-1507`）。

返回值三分支（`:1521-1545`）：external-module `farrs`（`.slice()`）/ 裸 C（`raw_array_slice`，
带 `raw_array/raw_extents/raw_lower_bounds`）/ 描述符（`descriptor_slice=True`）/ 兜底
`CppSliceRef(name=safe_name, slices=slice_args)`。

**1-D 数值 section** 另走 `_lower_substring_ref`（`:2139`）的 `whole_array` 快路径：
`A(:)` 整数组不建 slice（`:2370-2372`），`A(lb:)` 匹配声明下界也不建（`:2377-2382`）。

### 4.6 section 写（`stmt_hir`）

slice 赋值入口 `_lower_hir_slice_assign`（`:2278-2322`）：
`HirSubstringRef` → `_lower_substring_assign`（`:2291-2294`）；`HirArrayRef` 收集 `range_indices`
（`:2298-2304`）；单区间 → `_lower_row_col_slice`（`:2600-2757`）→ `_lower_1d_slice_constructor`（`:2854-2892`）；
兜底 `_lower_array_slice_loops`（`:1862-2275`，本文件最长函数 414 行）。

**多区间 section 单条赋值**（`:1921-1963`）：条件满足时 `CppSliceRef = CppSliceRef` 一条语句，
不做逐元素循环。

**逐元素循环**（`_lower_array_slice_loops` `:2045-2275`）：`_nest_slice_loops`（`:1579-1644`）把
循环变量从内到外嵌成 `CppFor`；runtime 界提升为 `_do_end_sl{i}`（`:1606-1616`）；
方向由 `_section_step_cond`（`:964-986`）按步长符号决定（含 runtime 三元表达式 `:982-985`）。

**自累加特例**（`_lower_row_col_slice` `:2600-2757`）：`a(:,j) = a(:,j) ± X` → `CppColRef`/`CppRowRef`
+ `CppBinaryOp(op="+="|"-=")`（`:2698-2733`）；`X` 若含全范围 section 读则退出（`:2718-2719`）。

### 4.7 元素自累加融合的性能背景（`AGENTS.md` 与 memory）

`_lower_hir_assign:213-228` 的 `A = A <op> X` → `A <op>= X` 融合，与
`_lower_cstyle_ref:1606-1633`、`stmt_hir:3095-3106` 的注释一致：旧的 flat 下标 peephole
（`_hoist_element_accumulator`）在容器改用 `operator()` 后**前提消失**，改由运行时提供融合形式
（`arr::operator+=` 等）。`stmt_hir:3095-3106` 明确记录了保留旧 peephole **反而破坏构建**
（`auto _f2c_acc_N = a(i);` 的初始化被 goto 跨越，硬编译错误）。

### 4.8 `is_bare_array_view` 恒 False（重要陷阱）

`src/lowering/expr_hir.py:890-916` 的 `is_bare_array_view` **恒返回 False**（`:916`），
docstring（`:908-915`）自述「已无裸 C 数组，运行时不再定义 `operator[]`；保留为具名谓词」。
后果（多处不可达路径）：

- `_lower_array_ref:2268` 附近的裸 C 数组 extent 展开。
- `_collect_call_arg_exprs` 的 `external_module_var_is_bare_array` 分支（`:3555`）。
- `_collect_bare_c_array_names` 的 `_capture_name`（`:4448`）。
- `stmt_hir:2191-2197` 甚至以 `raise AssertionError("is_bare_array_view is always False")`
  **固化**该不变式——即 `is_bare` 为真时**直接崩溃**而非降级。

### 4.9 死代码

- `src/lowering/expr_hir.py:1793` `_param_view_data_ok`——**全仓零调用者**（grep 证实只有定义）。
- `src/lowering/expr_hir.py:2126` `_char_array_is_assumed_size`——**全仓零调用者**。
- `src/lowering/expr_hir.py:33` 导入 `OP_CALL` / `FLAT`——无代码引用（仅注释提及 `:1610`/`:1970`/`:2253`）。
- `src/lowering/expr_hir.py:1605` `_ext` 局部变量——赋值后未使用。
- `src/lowering/expr_hir.py:3739` `_collect_hidden_char_len` 的第三个 `elif not callee_info and abi == "char_star"`——
  判别式与首个 `if`（`:3679`）**完全相同**，不可达。

---

## 5. 域：io_hir —— I/O lowering

**HIR I/O 语句 → 类型化 CppIR I/O 节点**。1035 行。文件 docstring（`src/lowering/io_hir.py:1-8`）
自述「直接 HIR 处理，无 dict-AST 桥；产出带丰富 I/O 语义的 CppIR 节点（类型化 specifier，非裸字符串）」。
覆盖：WRITE / PRINT / READ / OPEN / CLOSE / INQUIRE / REWIND / BACKSPACE / ENDFILE。

### 5.1 映射表

| Fortran I/O | 处理器（行号） | 产出 CppIR 节点 |
|---|---|---|
| WRITE / PRINT | `_lower_write`（`:790`） | `CppWriteStmt` |
| READ | `_lower_read`（`:842`） | `CppReadStmt` |
| OPEN | `_lower_open`（`:888`） | `CppOpenStmt` |
| CLOSE | `_lower_close`（`:939`） | `CppCloseStmt` |
| INQUIRE | `_lower_inquire`（`:958`） | `CppInquireStmt` |
| REWIND | `_lower_rewind`（`:1011`） | `CppRewindStmt` |
| BACKSPACE | `_lower_backspace`（`:1020`） | `CppBackspaceStmt` |
| ENDFILE | `_lower_endfile`（`:1029`） | `CppEndfileStmt` |

`lower_io`（`:723-783`）流程：取 `io_type`（`:735`）→ `_unit_str`（`:736`）→ `_resolve_io_fmt`
（`:739-740`）→ `_resolve_internal_file`（`:747-748`）→ 判 `logical_tag`（`:760-764`）→
`_lower_io_items`（`:765-767`）→ `_extract_io_specifiers`（`:772-773`）→ `_dispatch_io_statement`
（`:775-779`）。

### 5.2 单元解析 `_unit_str`（`:198-268`）

- `unit is None` → `"5"`（READ）或 `"6"`（其它）（`:217-220`）——**注释云云**：源码注释
  `:200-215` 说明这是 F2018 12.5.6.2 的 INPUT_UNIT/OUTPUT_UNIT 区分。
- `unit == "*"` → 同上（`:223-224`）。
- 整/浮点 → `str(int(unit))`（`:221-222`）。
- `HirExpr` → `lower_expr(unit, ctx).render()`（`:230-244`），不可 lower 则 `raise PipelineError`
  （`:241-243`，响亮失败）。
- `hasattr(unit,'name')` → `intrinsic_module_constant_ref`（`:248-251`）→
  `external_module_var_ref`（`:254-256`）→ `_cpp_var_name`（`:257`）。

### 5.3 FORMAT 字符串转换（**这部分在 lowering 层拼 C++ 语法**）

- `fortran_fmt_to_cpp`（`:36-81`）：把 Fortran 单引号格式串转 C++ 双引号字面量（`:53-79`）。
  docstring（`:48-49`）自述「Called once at lowering time so that CppIR stores C++-native
  format strings and the emitter has no Fortran syntax knowledge」——即**刻意**在 lowering 层
  完成 Fortran→C++ 字符串转换，让 emitter 不碰 Fortran 语法。
- Hollerith：`_replace_hollerith_tokens`（`:88-102`）、`_finalize_hollerith_format`（`:104-124`）、
  `convert_hollerith_format`（`:126-154`）。注释（`:112-119`）说明「1H1」类纯数字内容**保留原
  `nH` 形式**，由运行时 H-format 解析器处理（「the runtime is the authority for nH content」）。
- `_resolve_fmt`（`:271-292`）：label 引用 → `format_labels.get(fmt_label)`；否则剥外层单引号
  后 `convert_hollerith_format`。

### 5.4 单元/记录/格式说明符

- `_lower_iostat_spec`（`:181-195`）：标量走 `_cpp_var_name`；`HirArrayRef` 走 `lower_expr`。
- `_extract_io_specifiers`（`:659-677`）：REC/IOSTAT/ERR/END/ADVANCE。
- `_resolve_internal_file`（`:610-657`）：内嵌文件（CHARACTER 变量/数组/子串）vs 非 CHARACTER 表达式
  当外部单元（`unit_override`）。`_char_kind_of`（`:295-317`）区分 scalar/array。

### 5.5 WRITE / READ 的字段清单

`_lower_write`（`:790-835`）产 `CppWriteStmt` 携带：`unit`（PRINT → 强制 `"6"`，`:800-801`）、`fmt`、
`fmt_expr`、`items`、`iostat_var`、`err_label`、`end_label`、`advance`、`rec`、`internal_file`、
`internal_file_lo/hi`、**`nml_group`**、**`namelist_vars`**、`unformatted`、`int_width`、`real_width`。

- **NAMELIST**（`:804-805`）：`nml_group` 与 `namelist_vars` 从 stmt 提取，作为字段携带。
- **unformatted 判定**（`:811-815`）：`no_format = not stmt.fmt and not stmt.fmt_label`；
  `fmt_expr` 非 None → formatted；否则 `unformatted = no_format`。注释（`:807-810`）说明
  resolved `fmt` 会把「无格式」与「list-directed `*`」都塌成 `"*"`，所以必须从**原始 `stmt.fmt`** 判。
- **隐含 DO**：不在此文件构造——`_lower_io_items`（`:398-436`）在 READ 上下文设 `ctx.is_read_context = True`
  （`:422-423`），由 `expr_hir._lower_implied_do`（`src/lowering/expr_hir.py:4261`）据
  `ctx.is_read_context` 决定 lambda 捕获方式（`&` 按引用 vs 按值元组，`:4401-4406`）。

`_lower_read`（`:842-881`）产 `CppReadStmt`，多一个 `pos`（`:858-864`）。

### 5.6 LOGICAL 的 list-directed 输出标记（`:749-764`）

`logical_tag` 只在 `io_type in ("WRITE","PRINT") and is_formatted and fmt_expr is None and
fmt_raw_orig.strip() == "*"` 时设定（`:761-764`）：内嵌文件用 `_is_logical_item`（所有 LOGICAL 种类），
外部文件用 `_is_aliased_logical_item`（仅与 INTEGER 存储撞车者）。理由（`:749-759`）：
外部路径 `write_default_fp` 已有 `f2c_logical` 分支，内嵌路径 `sprintf_list_builder` 没有。

### 5.7 派生类型 I/O 展开（`:439-516`）

`_expand_derived_type_item`（`:480-516`）：格式化/表控 I/O 下，派生类型项**逐成员展开**
（F2018 12.6.4.8），嵌套递归（`:512-515`）；数组成员保持单项（`:503-509`，运行时逐元素消费描述符）；
非成员载体（implied-DO、构造器、子串）保持单项（`:494-497`）。成员布局权威是
`ctx.struct_types` / `ctx.struct_members`（`:451-477`），**不从 HIR 重推**（`:459-460` 注释）。

---

## 6. 域：decl_hir / common_hir

### 6.1 decl_hir —— 隐式声明（204 行）

职责：为**未被显式声明**的隐式变量生成 `CppVarDecl`（`build_implicit_decls` `:169-204`）。

| 函数 | 行号 | 职责 |
|---|---|---|
| `_should_skip_implicit_decl` | `:27-57` | 5 类跳过：本单元 PARAMETER（`:37-39`）、intrinsic 名撞车且无 `cpp_name`（`:40-45`）、过程名但未用作变量（`:46-49`）、语句函数名（`:54-56`） |
| `_implicit_var_cpp_type` | `:60-72` | Cray pointee 的类型不能被作用域表覆盖（`:69-71`） |
| `_implicit_decl_for` | `:75-121` | 分 3 桶 `cray_ptr`/`pointee`/`other`（`:82-121`） |
| `_declared_or_default` | `:124-136` | 无类型时回退文件 INTEGER 默认（`:134-135`） |
| `_cray_extra_ptr_decls` | `:139-166` | IMPLICIT NONE 下仍活跃的 Cray 指针声明 |
| `build_implicit_decls` | `:169-204` | 入口；返回 `cray_ptr + pointee + other`（`:204`） |

产出节点：`CppVarDecl`（标量 `init="{0}"`，`:121`；Cray 指针 `int_type_name(8)`，`:83-84`；
数组 `CppArrayType`，`:113-115`）。

**PARAMETER 权威**（`AGENTS.md` 规则 8 的实例）：`:30-38` 注释说明「PARAMETER constants are
program-unit scoped：only THIS unit's own symbol being a PARAMETER skips the local decl」，
用 `gs.lookup_current(vname)`（`:37`）而非项目级 param_globals 名集。

### 6.2 common_hir —— COMMON 绑定（358 行）

**映射**：COMMON 块 → 成员 `CppVarDecl`（视图）+ 一条 `CppExprStmt(CppF2CCommonBind)`。

| 函数 | 行号 | 职责 |
|---|---|---|
| `collect_unit_common_order` | `:39-61` | **本单元 COMMON 语句的源序** → `{block_key: [成员名]}` |
| `_common_member_elem_type` | `:64-83` | 成员元素类型（per-unit 视图优先） |
| `_common_member_ref_type_name` | `:86-107` | 标量成员的 `common_ref<T>` 模板名 |
| `_emit_common_member_decl` | `:110-150` | 数组 → 非拥有视图 `CppArrayType(view_base=cb.cpp_name)`（`:124-142`）；标量 → `CppTemplateType(KIND_COMMON_REF, init="{}")`（`:143-150`） |
| `_collect_unit_commons` | `:153-202` | 选出本单元的块 |
| `_emit_common_block_bindings` | `:204-261` | 逐成员发射 + 末尾一条 `CppF2CCommonBind`（`:256-261`） |
| `_emit_common_member_binding` | `:263-313` | 单成员声明 + 绑定 |
| `build_common_bindings` | `:316-358` | 入口，返回 `(var_decls, unit_commons, safe_names)` |

**语义权威 = 本单元的 COMMON 语句（HIR）**，非符号表插入序：`collect_unit_common_order`
（`:39-61`）明确注释（`:44-47`）「NOT from the scoped symbol table's insertion order, which
type declarations that precede the COMMON statement would perturb（a proxy, see AGENTS.md §5）」。
`build_common_bindings` 的 `unit_common_order` 参数（`:322`）覆盖排序（`:336-337`）。
**这正是 `AGENTS.md` §5 worked example（a42a8 的 F2C_COMMON member-order bug）的根因修复点。**

关键设计（`:124-132`）：COMMON 成员是**块共享存储的别名，从不是所有者**——数组声明为
`view_base=cb.cpp_name` 的非拥有视图，否则每次调用会 malloc+memset 整块
（注释云云，代码见 `:131-141`：`CppArrayType(..., view_base=base)`）。

---

## 7. 调用与 ABI 包装（call_hir）

### 7.1 `lower_call`（`:571-643`）的判定顺序

1. **INTERFACE / BIND(C)**（`:582-590`）：名字在 `ctx.interface_map` → 直接用裸 C 名
   `CppFunctionCall(name=c_name, args=bare_args)`，**无 f2c_arg 包装**（C ABI）。
2. **特殊运行时函数**（`:593-595`）：`_lower_builtin_runtime`（定义 `:723-787`）。
3. **ELEMENTAL 函数** → `_lower_elemental_call`（`:598-600`）。
4. **关键字实参重排**（`:612-614`）：`_apply_keyword_args`（`:501-568`）——把
   `CALL SHOW(1, C=3, B=2)` 按 callee 形参名重排；无法确定性解析则返回原调用（`:513-516` 注释：
   「a call left as-is is at worst what the old code did」）。**OPTIONAL 中间空洞保留占位**（`:545-566`，
   注释记录 round-26 audit R26-1 曾因压实导致 SIGSEGV）。
5. `_build_call_args`（`:616-617`）→ 6. 空调用/alternate return 判定（`:619-630`）→
   7. `_pad_call_args`（`:632-633`）→ 8. `_build_call_expr`（`:635`）。

### 7.2 ABI 包装的**判别式清单**（`_build_call_args` `:237-373`）

逐实参计算的分类标志（行号）：

| 标志 | 求值函数（行号） | 含义 |
|---|---|---|
| `abi` | `a.arg_abi`（`:253`） | `scalar` / `char_star` / ... |
| `is_raw_ptr` | `_call_arg_is_raw_ptr`（`:80-97`） | 假定大小数组 dummy（裸 `T*`） |
| `is_descriptor_view` | `_call_arg_is_descriptor_view`（`:138-149`） | 跨文件 deferred-shape 模块数组 |
| `is_bare_c_array` | `_call_arg_is_bare_c_array`（`:151-175`） | 裸 C 数组（PARAMETER/模块显式形状） |
| `declared_cpp_type` | `_call_arg_declared_type`（`:99-135`） | 本单元声明的类型 |
| `callee_is_assumed_char` | `_callee_param_is_char`（`:177-208`） | callee 该形参是 CHARACTER |
| `is_const_lvalue` | `:266-279` | INTENT(IN) 或 PARAMETER |
| `callee_dummy_assumed_shape` | `:288-293` | callee 形参是 assumed-shape |

**假定形状形参**（`:299-347`）：若 `is_descriptor_view` → 转发实际量的 `CppAddrOf`（零拷贝，
`:305-308`）；否则构造栈上描述符 `_f2c_desc_{tc}`，经
`fortran_descriptor_type_name(elem, rank) + "::from_contiguous"`（`:338-343`），
**下界取 dummy 声明的界**（`:326-334`，注释说明 callee 索引数学用 dummy 的界）。

**隐藏 CHARACTER 长度**：`wrap_call_arg`（`src/abi/call_lowering.py`）返回 `(wrapped, second)`，
`second` 非 None 时追加为隐藏长度实参（`:362-369`）；默认全部追加在**所有可见实参之后**
（`:371-372`，Fortran ABI 约定）。

**补位**（`_pad_call_args` `:388-438`）：callee 定义被**补到调用点最大值**
（`ctx.call_arg_counts/visible/hidden`，`:415-421`）：缺可见实参 → `nullptr`（`:425-426`），
缺隐藏长度 → `0`（`:427-428`）。

### 7.3 `_build_call_expr`（`:440-468`）—— 调用形态

1. `name in ctx.interface_map` → `CppFunctionCall(c_name)`（`:451-453`）。
2. 函数指针 dummy / EXTERNAL → `CppFunctionPtrCall`（`:454-463`）。
3. CONTAINS 子程序 → `CppFunctionCall(name)`（`:464-466`）。
4. 兜底 → `CppF2CAbiCall(name, args, mod_name=module_proc_owner(...))`（`:467-468`）。

### 7.4 alternate return（`:470-488`）

`CppVarDecl(_f2c_ret, init_expr=call_expr)` + 逐 label 的 `CppIf(_f2c_ret == idx) { CppGoto(label) }`
（`:475-486`）。

### 7.5 表达式侧的调用（`expr_hir`，§7 的对称面）

`_lower_function_call`（`src/lowering/expr_hir.py:2600-2678`）分派：intrinsic（`:2626`）→
external-module 数组（`:2650-2652`）→ 数组当调用（`:2655-2656`，`_lower_array_as_call`）→
elemental（`:2659-2661`）→ struct 构造器（`:2664-2665`）→ 用户调用（`:2677-2678`，`_lower_user_call` `:4118-4187`）。

`_lower_user_call` 的 ABI 分支（`:4118-4187`）：INTERFACE/BIND(C)（`:4135-4142`）→
收集实参 `_collect_call_arg_exprs`（`:4149-4150`）→ 语句函数（`:4155-4156`）→
subroutine entry（`:4159-4160`，`_lower_entry_call` 产 `CppCommaExpr(call, 0)`）→
函数指针（`:4163-4164`）→ CONTAINS（`:4167-4168`）→ assumed-char 返回（`:4171-4176`）→
数组返回（`:4179-4183`）→ 兜底 `CppF2CAbiCall`（`:4186-4187`）。

**hidden args 收集**：`_collect_hidden_char_len`（`:3660-3758`）产 `CppReinterpretCast("void*")`
或 `CppLiteral` 长度；`_collect_assumed_shape_dims`（`:3597-3657`）产 `_f2c_desc_*` 描述符。
> 代码观察：`_collect_hidden_char_len` 的首个 `if not callee_info and abi == "char_star"`（`:3679`）
> 与第三个 `elif`（`:3739`）判别式完全相同 → 后者不可达。

---

## 8. 域：unit_hir —— 单元签名与形参组装（299 行）

职责：`HirUnit` → C++ `extern "C"` 函数签名的形参列表 / 返回类型 / ABI 隐藏参数。
docstring（`src/lowering/unit_hir.py:1-10`）自述「stateless: everything comes in via arguments」。

| 函数 | 行号 | 职责 |
|---|---|---|
| `is_assumed_char_return` | `:29-32` | `CHARACTER*(*)` 返回判定 |
| `build_unit_params` | `:35-113` | 形参列表 + 隐藏 CHARACTER 长度槽 |
| `finalize_params` | `:131-203` | 补位到调用点最大值（见 §7.2）；隐藏长度设 `default_value="-1"`（`:198-202`） |
| `hidden_ret_params` | `:206-249` | 隐藏返回参数，**移到最前**（`:243-247`，gfortran ABI：结果缓冲/槽是第一个参数） |
| `unit_signature` | `:252-284` | 返回类型 + C 符号名 |
| `unit_trailing_return` | `:287-299` | 追加尾部 RETURN |

**关键 ABI 事实**（`build_unit_params` `:106-113` 注释，代码 `:91-102` 证实）：
Fortran ABI 的隐藏 CHARACTER 长度参数在**所有可见实参之后**；callee 侧（本函数）与
caller 侧（`call_hir._build_call_args` / `expr_hir` hidden_args）必须一致。
隐藏长度槽名经单一权威 `abi.calling.hidden_len_param_name`（`:100`、`:190`、`:223`），
否则 `access` → `access_` 类转义会两侧不一致（`:96-98` 注释）。

**pass 层补位契约**：`finalize_params` 的 `ctx` 用 `CallArgCounts` Protocol（`:116-129`）声明，
只要求 `call_arg_counts` / `call_arg_visible_counts` / `call_arg_hidden_counts` 三个 map——
使 `LowerContext` 与 `PassContext` 都能满足（`:137-139`）。

---

## 9. 域：entry_hir —— ENTRY 点函数拆分（1238 行）

**HIR ENTRY 点 → 独立 `CppFunction`**。`lower_entry`（`:880-918`）把 13 个 phase helper
串起来，共享状态经 `_EntryBuild` dataclass（`:399-446`）传递。

### 9.1 问题本质

一个 Fortran 单元的多个 ENTRY 点共享同一个符号作用域与存储序列，但每个 ENTRY 是**独立的
C++ 函数**。因此 entry 函数必须：只包含自己的语句段；继承父单元在 ENTRY 之前的声明；
把 GOTO 可达的、位于自己段外的 label 段**复制进来**；共享 SAVE/EQUIVALENCE/COMMON 存储。

### 9.2 `lower_entry` 的 13 个 phase（`src/lowering/entry_hir.py:905-918`）

| # | phase | 定义 | 职责 |
|---|---|---|---|
| 1 | `_build_entry_signature` | `:517` | 返回类型 + 形参 |
| 2 | `_build_entry_body` | `:526` | lower 自己的语句段 `[body_index, end_idx)` |
| 3 | `_build_entry_locals` | `:536` | 继承 + 隐式局部声明 |
| 4 | `_build_entry_labels` | `:562` | 复制可达 label 段 |
| 5 | `_assemble_entry_body` | `:571` | 排序声明、显式终止段、追加 label 代码 |
| 6 | `_dedup_init_entry_body` | `:590` | 去重 + DATA 初始化 |
| 7 | `_prune_unused_entry_decls` | `:613` | 删除未引用声明 |
| 8 | `_fix_entry_body_extents` | `:639` | 修复悬空 extent |
| 9 | `_add_entry_return_var` | `:668` | 返回变量声明 |
| 10 | `_emit_entry_equiv_aliases` | `:729` | EQUIVALENCE 别名 |
| 11 | `_build_entry_common_bindings` | `:761` | COMMON 绑定 |
| 12 | `_add_entry_assign_tracking` | `:805` | `_f2c_assign_*` 跟踪变量 |
| 13 | `_add_entry_trailing_return` | `:844` | 尾部 RETURN |

### 9.3 label 段复制（entry 拆分的关键）

`_copy_entry_label_segments`（`:209-257`）：
1. 建 label → body 位置的映射（`:229-233`）。
2. 切到 ENTRY 上下文（`_entry_label_context` `:260-276`：`_current_unit_name = ename`、
   `_current_parent_unit_name = saved_unit_name`，并 `_invalidate_lctx()`）。
3. **Phase A**：`_reachable_label_closure`（`:287-320`）——**迭代闭包**：复制的段可能再 GOTO
   新 label，循环到不动点（`:307-319`）。因相邻 label 段间是 fall-through，每个可达 label
   的扫描覆盖**整个剩余段**（`:300-304`）。
4. **Phase B**：按源序复制——pre-body 从最早可达 pre-label 到 ENTRY（`:250-252`），
   tail 从最早可达 tail-label 到单元末尾（`:253-255`）。
5. 恢复父上下文（`:256`）。

`_hir_scan_goto_targets`（`:124-171`）：递归扫描 GOTO/算术 IF/alt-return 目标，
遍历 `CONSTRUCT_BODY_ATTRS`（`:168-171`）——注释（`:144-146`）说明**必须从 `src.hir.nodes` 导入**
而非 `src.passes.hir_utils`（层契约）；注释（`:131-137`）记录曾因手写容器列表漏掉
`default_body`/`elsewhere`（round-24 audit F-6）。

### 9.4 共享状态

- **SAVE/static**：`_dedup_init_entry_body`（`:590-611`）的 dedup 集用 `static_names` **种子**，
  否则 entry 内局部声明会遮蔽共享存储（`:592-602` 注释，引 gap_entry_equiv_shadow）。
- **EQUIVALENCE**：`_emit_entry_equiv_aliases`（`:729-758`）先 `_seed_entry_equiv_bases`（`:684-726`）
  在 entry 内声明基变量，再调 `emit_equiv_aliases`；随后**删除**被 buffer 重定向的原始
  `CppVarDecl`（`:744-749`）与本地 buffer 声明（`:754-758`，父单元已 hoist 到 file scope）。
- **COMMON**：`_build_entry_common_bindings`（`:761-802`）用 `collect_unit_common_order(hu.body)`
  （`:791`）作为序权威。

---

## 10. 域：equiv_hir —— EQUIVALENCE 别名（3270 行）

这是 lowering 层最大、最复杂的模块。**核心问题**：Fortran 的 EQUIVALENCE 让多个不同类型/形状的
变量共享同一段存储。C++ 没有等价物，必须用「共享 buffer + 别名视图」模拟。

### 10.1 主入口 `emit_equiv_aliases`（`:3221-3270`）

签名（`:3221-3228`）：`(body_stmts, equiv_groups, declared, symtab=None, int_width=4,
common_member_dims=None, equiv_data_inits=None) -> (Set[str], Set[str])`。
返回 `(buffer_redirect_primaries, static_data_inited)`（`:3270`）。调用点：
`src/lowering/entry_hir.py:735`、`src/passes/lower_to_cppir.py:2433`。

10 个有序步骤（`:3248-3270`）：

1. `common_member_dims` 默认 `{}`（`:3248-3249`）。
2. 构造 `_EquivEmit`（`:3250-3254`）。
3. `_setup_equiv_emit`（`:3255`）——预处理 + 删 aliased 声明 + 定 insert_pos。
4. `_build_component_buffers`（`:3256`）——组件共享 buffer + root/other 视图，插入 `body_stmts`。
5. `_build_char_buffers`（`:3257`）——不同长度 CHARACTER 组 buffer。
6. `_emit_group_aliases`（`:3258`）——逐组逐成员 alias。
7. `_apply_array_primary_data_inits`（`:3259`）——EQUIV 成员的 DATA 静态初始化。
8. `_emit_transitive_aliases`（`:3260-3262`）——传递性 alias。
9. `alias_stmts` 插入 `body_stmts`（`:3264-3265`）。

### 10.2 `_EquivEmit` 字段（`:1198-1245`）

| 字段 | 行号 | 语义 |
|---|---|---|
| `body_stmts` / `equiv_groups` / `declared` / `symtab` / `int_width` / `common_member_dims` | `:1210-1215` | 不可变输入 |
| `aliased_names` | `:1218` | 需删除的 `CppVarDecl` 名（Fortran 小写原名） |
| `bridge_primaries` | `:1219` | 桥变量主名 |
| `common_anchored` | `:1220` | COMMON 锚定闭包 |
| `buffer_redirect_primaries` | `:1221` | 需共享 buffer 的 primary |
| `char_equiv_groups` | `:1222` | `(primary_low, alias_low)` 集合 |
| `insert_pos` | `:1223` | alias 插入点 |
| `chain_buffers` | `:1226` | primary → `(buf_name, cpp_name, extent_str, buf_low)` |
| `redirect_decls` | `:1227` | 组件 buffer + root view 声明 |
| `equiv_var_offsets` | `:1228` | 变量 → buffer 内字节偏移 |
| `char_buf_info` / `char_buf_decls` | `:1231-1232` | CHARACTER 组 buffer |
| `equiv_data_inits` / `static_data_inited` | `:1235-1240` | DATA 初始化 |
| `alias_stmts` / `emitted_aliases` / `alias_member_base` | `:1243-1245` | alias 发射阶段 |

### 10.3 分组预处理（`:48-177`）

`_prepare_equiv_groups`（`:48-80`）有序执行（`:62-79`）：`_reorder_common_primary`（`:83-100`，
COMMON 成员提为 primary）→ `_sort_groups_by_primary`（`:103-114`，COMMON-primary 组最先）→
`_compute_aliased_names`（`:117-125`，非 primary 成员）→ `_detect_bridge_primaries`（`:128-168`，
检测跨组的桥变量）→ `_sort_groups_by_alias_dep`（`:171-177`）→ `_bridge_group_order`
（`:506-538`，Kahn 拓扑排序）。

### 10.4 union-find 组件（`:1248-1424`）

**为什么需要 union-find**（`_component_uf_parent` `:1300-1325` 注释 `:1304-1307`）：必须把
「通过一个非 redirect 的共享数组成员相连」的组并入**同一 buffer**——例
`EQUIVALENCE (CRANK1,IHEAD(3)), (CRANK2,IHEAD(4))` 下 CRANK1 与 CRANK2 必须与 IHEAD
共享**一个** component buffer，而非各自 alias 不同切片。

- `_uf_find`（`:1248-1253`，带路径压缩）/ `_uf_union`（`:1256-1260`）。
- `_component_root`（`:1328-1359`）：**组件根如何选**——sinks（不作为任何组成员的 primary）中
  优先选 array（`:1349-1353`）；无 sinks 时选 component 中的 array（`:1355-1358`）。注释（`:1334-1335`）：
  root 是「never a member of another group」的 primary，其声明由 redirect 恢复。
- `_component_closure`（`:1362-1391`）：BFS 前沿扩张，把与组件相关的组拉入（`:1373-1390`）。
  动机（`:1365-1369`）：桥 primary 必须拉入自己的组，否则 buffer span 覆盖不到其 view 的字节范围。
- `_component_positions`（`:1394-1424`）：BFS 解字节位置，核心 delta（`:1409-1412`）：
  `pos[member] = pos[primary] + (_byte_in_var(primary) - _byte_in_var(member))`。
- `_component_span`（`:1427-1445`）/ `_component_symbolic_extent`（`:1448-1490`）。

> 代码观察（重复实现）：模块级 `_uf_find`/`_uf_union`（`:1248`/`:1256`）与
> `_build_equiv_no_anchor_components` 内的**局部** `_uf_find_all`/`_uf_union_all`（`:810`/`:815`）
> 语义相同、作用域不同。

### 10.5 字节偏移 / 锚点公式（代码实际表达式）

| 函数 | 行号 | 公式 |
|---|---|---|
| `_offset_str` | `:399-403` | `({offset}) * static_cast<int>(sizeof({elem}))` |
| `_linear_offset` | `:440-460` | 列主序 1-based：`offset += (idx-1)*stride; stride *= dims[i]`（`:458-459`） |
| `_flat_equiv_pos` | `:305-348` | 带下界的平面位置：`pos += (iv-lb)*stride; stride *= ev`（`:343-347`） |
| `_byte_in_var` | `:463-503` | 成员在自身存储内的字节偏移；`s2(2)(3:3)` → `(2-1)*3+(3-1)=5`（`:470`） |
| `_bridge_byte_offset` | `:1933-1986` | 桥偏移 `bp_lin - p_lin + m_lin - bm_lin`（`:1959-1961`）；无可算回退则 `raise ValueError`（`:1982-1985`） |
| `_compute_extent_expr` | `:425-437` | 维度 extent 乘积的 C++ 表达式字符串（`" * "` join，`:437`） |

**注意**：`_linear_offset`（`:440-460`）与 `_flat_equiv_pos`（`:305-348`）是 **EQUIVALENCE 专用的
列主序线性化**——这是 **lowering 层唯一仍在做列主序 stride 的地方**（与 §4.1 的数组访问路径不同：
EQUIVALENCE 需要在**编译期**算字节偏移以决定 buffer 布局，而普通数组访问交给了运行时容器）。

### 10.6 COMMON 交互

- `_common_anchored_names`（`:694-731`）：EQUIVALENCE 名的 **COMMON 锚定传递闭包**，
  迭代到不动点（`:710-730`）。docstring（`:700-706`）说明：gfortran 把 EQUIV 组任一成员在
  COMMON 时整组视为 in_common，其存储即 COMMON 存储；**COMMON 锚定名永不 buffer-redirect**。
- `_scan_buffer_overflow_redirects`（`:734-800`）：`if psym.is_common or plow in common_anchored:
  continue`（`:764-767`）——COMMON 由编译器扩展容纳所有 alias。
- `_filter_common_connected_redirects`（`:897-943`）：连到 COMMON primary 的 bridge primary
  **丢弃** buffer redirect，改走 bridge alias 直指 COMMON。
- `_char_group_common_or_buffer`（`:2867-2917`）：COMMON primary 直接 alias 到 COMMON 内存。

本文件与 COMMON 的全部接口有 5 个：`CppTemplateType(KIND_COMMON_REF)`、`sym.is_common`、
`._ptr`、`common_anchored`、`common_member_dims`。`_build_entry_common_bindings` **不在此文件**
（在 `common_hir.py` / `entry_hir.py`）。

### 10.7 buffer overflow 重定向（`:624-1103`）

- `_group_alias_overflows`（`:624-692`）：判定成员溢出 primary 存储（公式 `:685-691`：
  `byte_off + alias_byte_total > prim_byte_extent or byte_off < 0`），以及 scalar 比 primary 宽
  （`:664-668`）。
- `_detect_no_anchor_components`（`:835-862`）/ `_build_equiv_no_anchor_components`（`:802-833`）：
  所有成员皆非 owning 的组件 → buffer。
- `_propagate_buffer_redirects`（`:864-895`）/ `_propagate_char_bridge_redirects`（`:1009-1064`）。
- `_compute_equiv_buffer_redirects`（`:1067-1103`）：编排上述全部。

### 10.8 CHARACTER 组特例（`:945-987`、`:1732-1867` 等）

- `_elem_byte_size`（`:202-225`）：CHARACTER 未知长度（`length <= 0`，`-1`=assumed，`0`=运行时定长）
  返回 **1**（`:223-224`），绝不落 INTEGER 的 4——注释（`:208-214`）记录旧代码漏 `>0` 守卫导致
  alias stride 四倍（round-20 audit group C finding 5，ASan 确认 global-buffer-overflow）。
- `_detect_char_equiv_groups`（`:945-987`）：真正检测**不同长度 CHARACTER 标量组**。
- `_emit_char_group_buffer`（`:1828-1867`）：组 buffer 尺寸 `max_off = max(off)`；
  `buf_size = max((max_off - off) + byte_len)`（`:1836-1837`）。

### 10.9 DATA 初始化（`:1524-1559`、`:1783-1825`、`:3040-3171`）

- `_apply_component_buffer_data_init`（`:1524-1559`）：buffer 内 offset==0 的成员**必须恰好 1 个**
  （`:1541-1542`）；写 `CppLiteral('"' + chars.ljust(byte_len, ' ') + '"')`（`:1557-1559`）——
  Fortran CHARACTER 赋值语义（空格补齐）。
- `_apply_array_primary_data_inits`（`:3040-3171`）：普通数组 primary 的 DATA 静态初始化；
  `p0i = _flat_equiv_pos(primary_idx, ...)`（`:3105`）——**多维下标折叠为平面位置**。
  注释（`:3096-3104`）记录 dblat1.f 的 bug：只读 `indices[0]` 使四个 alias 全塌到 0，
  DROTM 320 项里 278 项错。

### 10.10 `is_equiv_buffer_name`（`:37-46`）与命名单一权威

`return name.startswith("_f2c_equiv_")`（`:45`）。docstring 声明 buffer 拼写由本模块拥有，
消费者必须用 helper 而非前缀匹配。调用点：`src/lowering/entry_hir.py:756`、
`src/passes/lower_to_cppir.py:2519`；测试 `tests/unit/test_arch_guards.py:497,502` 明确**禁止**
外部再写 `startswith("_f2c_equiv_")`（`AGENTS.md` 铁律 6d 的实例）。

---

## 11. 纪律问题

### 11.1 单职责 Pass / 一文件一 Pass

`AGENTS.md` 规则 1 针对 `src/passes/`；lowering 层的对应物是**每文件的域单一职责**，
见 `src/lowering/__init__.py:1-10` 的模块清单，代码与之一致。

### 11.2 无硬编码运行时名（intrinsics 表）

`AGENTS.md` 规则 2：所有 Fortran→C++ 运行时映射必须在 `src/intrinsics.py`。

**代码验证**：对 `src/lowering/*.py` grep `"f2c::`（引号内的硬编码运行时函数名字符串）
返回**零命中**；仅 docstring 中出现（如 `src/lowering/expr_hir.py:433`、
`src/lowering/call_hir.py:797`）。实际全部经 `src/intrinsics.py` 查表：

| 表 / 函数 | 位置 | 用途 |
|---|---|---|
| `FORTRAN_INTRINSIC_TO_C` | `src/intrinsics.py:92` | Fortran intrinsic → C++ 运行时名 |
| `INTRINSIC_NAMES` | `src/intrinsics.py:572` | 全部 intrinsic 名（含无表达式映射者） |
| `BUILTIN_ARG_STRATEGY` | `src/intrinsics.py:586` | builtin 子程序的实参包装策略 |
| `BUILTIN_RUNTIME_NAME` | `src/intrinsics.py:617` | 子程序形式 builtin 的 C++ 名（`second`） |
| `INTRINSIC_MODULE_CONSTANTS` | `src/intrinsics.py:633` | intrinsic-module 命名常量 |
| `runtime_name()` | `src/intrinsics.py:733` | 带宽度解析的查表入口（lowering 经 `_rn` 调用） |

lowering 层经 `_rn(...)` 调 `runtime_name`（`src/lowering/expr_hir.py:43`、
`src/lowering/stmt_hir.py:54`），如 `_rn("pow")`（`expr_hir:2467`）、`_rn("ido")`（`expr_hir:4304`）、
`_rn("raw_array_slice_write")`（`stmt_hir:2845`）。

> **例外（本文件内硬编码，但非项目运行时函数）**：`stmt_hir` / `expr_hir` 有若干**标准库/语言构造**
> 的硬编码文本，不属 `FORTRAN_INTRINSIC_TO_C` 管辖：`"std::array"`、
> `"std::forward_as_tuple"` / `"std::make_tuple"`、`"::from_contiguous"`、`"void*"`、
> `"static_cast<ptrdiff_t>"`。另 `expr_hir._SUBSTR_COMPARE_RUNTIME`（`:2446-2451`）
> 把 `"STR_EQ"` 等**硬编码在本文件**——这是 intrinsics 表之外的**一处**硬编码运行时映射。

### 11.3 lowering 层**确实**直接产出 C++ 语法字符串

`AGENTS.md` 规则 3 要求「CppIR nodes, not raw strings」。**代码证实该规则在 lowering 层
被部分违反**（既有设计，非本次改动）。三类：

**(a) `CppLiteral(value="<C++ 语法>")` 形式**（`expr_hir`）：`:962`（`std::array<int,N>{...}`）、
`:4106-4108`（构造调用）、`:4362`（`std::make_tuple(...)`）、`:1901`（指针算术 offset）、
`:3631`/`:3638`（`static_cast<ptrdiff_t>`）。`stmt_hir`：`:983-985`（**完整 C++ 三元表达式**）、
`:3493`（`val ... hi` GNU case-range）、`:461`+`:502`（`" * "` 乘积）。

**(b) `CppFor.init` / `.incr` 字符串字段**（本就声明为字符串，见 `src/cpp_ir/nodes.py:222-236`）：
`stmt_hir:498`、`:503`、`:1085`、`:1087`、`:1628`、`:1630`、`:3107`、`:3314`、`:3317`。

**(c) `.render()` 把子表达式降为字符串**（跨「节点 → 文本」边界）：`expr_hir` 24 处、
`stmt_hir` 24 处、`io_hir` 5 处（`grep -c "\.render()" src/lowering/*.py` 实测；
`call_hir` / `common_hir` / `decl_hir` / `entry_hir` / `unit_hir` 为 0）。

**归类**：`CppSliceRange.lo/hi/step` 与 `CppCase.value` 等节点字段本就声明为字符串，
这些 `.render()` 是节点类型**自身的设计**，不是擅自越层；但 (a) 表中
`CppLiteral(value="<C++ 语法>")` 形式确实是**在 lowering 层拼 C++ 语法文本**，
与规则 3 存在张力。

**`io_hir` 的 FORMAT 转换是刻意的**：`fortran_fmt_to_cpp`（`:36-81`）docstring（`:48-49`）
明示「Called once at lowering time so that CppIR stores C++-native format strings and the
emitter has no Fortran syntax knowledge」——即**故意**让 lowering 吸收 Fortran 格式语法，
换取 emitter 的 Fortran-agnostic。

### 11.4 单职责 helper 的边界

`entry_hir` 的 `_EntryBuild`（`:399-446`）是「30 个互相依赖 local 显式化」的正例
（docstring `:402-406` 自述）。但 `equiv_hir` 的若干 helper 存在**扁平化信号**
（`AGENTS.md` memory: a-flat-helper-is-evidence-the-abstraction-lacked-a-field）：
`_register_component_buffers`（`:1493-1502`）写 `chain_buffers[p] = (buf_name, None, ...)`
（`:1499`），第二元 `cpp_name` 恒为 `None`，全文件无消费者。

### 11.5 无按名硬编码特例（`AGENTS.md` 规则 8）

grep `src/lowering/*.py` 未发现 `if name == 'xxx'` / `if filename == 'yyy'` 形式的分支。
具体 Fortran 名（`detgbs.f`、`CRANK1`、`dblat1.f` 等）**只出现在注释中作为示例**，
不参与分支判断。类型/形状判定全部结构（`isinstance` / `getattr(..., 'is_array')`）。

---

## 12. 附录：CppIR 节点类型索引

本文引用的 CppIR 节点类（定义位置）：

**语句 / 声明**（`src/cpp_ir/nodes.py`）：`CppStatement`（`:98`）、`CppCompound`（`:125`）、
`CppVarDecl`（`:131`）、`CppExprStmt`（`:159`）、`CppPreprocDirective`（`:175`）、`CppReturn`（`:186`）、
`CppWhile`（`:211`）、`CppFor`（`:223`）、`CppIf`（`:238`）、`CppGoto`（`:246`）、`CppContinue`（`:253`）、
`CppBreak`（`:258`）、`CppLabel`（`:263`）、`CppSwitch`（`:270`）、`CppCase`（`:277`）、
`CppGlobalVar`（`:289`）、`CppCommonBlock`（`:306`）、`CppCommonMember`（`:329`）、
`CppLambda`（`:344`）、`CppFunction`（`:65`）、`CppParam`（`:80`）、`CppTranslationUnit`（`:40`）。

**I/O**（`src/cpp_ir/nodes.py`）：`CppWriteStmt`（`:358`）、`CppReadStmt`（`:399`）、
`CppOpenStmt`（`:437`）、`CppCloseStmt`（`:478`）、`CppInquireStmt`（`:493`）、
`CppRewindStmt`（`:542`）、`CppBackspaceStmt`（`:550`）、`CppEndfileStmt`（`:558`）、
`CppWhereStmt`（`:570`）、`CppElsewhere`（`:591`）、`CppForallStmt`（`:648`）、`CppForallIndex`（`:667`）。

**表达式**（`src/cpp_ir/expressions.py`）：`CppExpression`（`:61`）、`CppLiteral`（`:114`）、
`CppVariableRef`（`:124`）、`CppPtrDeref`（`:154`）、`CppF2CArg`（`:168`）、`CppBinaryOp`（`:356`）、
`CppUnaryOp`（`:388`）、`CppFunctionCall`（`:399`）、`CppF2CAbiCall`（`:411`）、`CppArrayRef`（`:424`）、
`CppStringLiteral`（`:470`）、`CppMemberAccess`（`:479`）、`CppMethodCall`（`:499`）、
`CppSubstringRef`（`:516`）、`CppSubstringWrite`（`:753`）、`CppSliceRange`（`:844`）、
`CppSliceRef`（`:865`）、`CppRowRef`（`:987`）、`CppColRef`（`:1024`）、`CppInitializerList`（`:1061`）、
`CppParenExpr`（`:1106`）、`CppDataRef`（`:1116`）、`CppAddrOf`（`:1126`）、`CppReinterpretCast`（`:1136`）、
`CppStaticCast`（`:1148`）、`CppStringLen`（`:1160`）、`CppFortranArrayRef`（`:1170`）、
`CppF2CCommonBind`（`:1193`）、`CppDeref`（`:1229`）、`CppPtrAdd`（`:1239`）、`CppLambdaExpr`（`:1250`）、
`CppAsLogical`（`:1269`）、`CppCommaExpr`（`:1289`）、`CppFunctionPtrCall`（`:1301`）、
`CppTemplateInstantiation`（`:1316`）。

**类型**（`src/cpp_ir/cpp_types.py`）：`CppType`（`:17`）、`CppFundamentalType`（`:166`）、
`CppArrayType`（`:193`）、`CppStringType`（`:245`）、`CppPointerType`（`:270`）、`CppReferenceType`（`:284`）、
`CppTemplateType`（`:308`）、`CppNamedType`（`:334`）；kind 常量 `KIND_COMMON_REF`（`:301`）、
`KIND_PTR_ARRAY`（`:302`）、`KIND_SCALAR_PTR`（`:303`）、`KIND_DESC_ARRAY`（`:304`）。

---

## 13. 待确认项（本文未能从代码确定）

1. **DO 步长为字面 0**：`_step_sign_class`（`src/lowering/stmt_hir.py:932-961`）把 `0` 归为 `"pos"`
   （正则匹配），产出 `<=` + `i += 0` → 潜在死循环。本文件无特判。是否在更早的 pass 拒绝——待确认。
2. **`flow_info['_shared']` 的填充者**：`_lower_hir_do`（`:2983-2984`）依赖 `flow_info` 的第 6 参数，
   其来源在 `lower_to_cppir.py`；具体填充 pass 与语义待确认。
3. **WHERE 多数组形状一致性**：`_find_where_loop_bound`（`:4085-4110`）取「表达式中第一个数组的
   `.size()`」，多数组不同形状时未做一致性校验。
4. **`_component_symbolic_extent` 的 `" > "` 连接**（`src/lowering/equiv_hir.py:1489`）：
   生成的 `char buf[a > b]` 中 `a > b` 是 C++ bool 而非 max，实际语义待核实。
5. **PAUSE**：HIR 无 `HirPause` 节点；若解析器归入 `HirStop` 则走 STOP 路径——待确认。
6. **`_param_view_data_ok`（`src/lowering/expr_hir.py:1793`）零调用但保留**：是否有测试或其他
   动态引用——仅静态 grep 确认无调用者。
7. **`_lower_transitive_aliases` 的 `_redeclared_names`**（`src/lowering/equiv_hir.py:1112-1115`）
   只从 `alias_stmts` 收集，不含 `body_stmts` 中已存在的 primary 声明——是否漏判待确认。

---

## 14. 相关文档

- `AGENTS.md`「LLVM Pass Architecture」「Compiler Invariants」「Fix the Root Cause」
  —— 本文所引的层契约与语义权威原则的出处。
- `src/lowering/__init__.py:1-10` —— 模块职责一览。
- `src/passes/lower_to_cppir.py:1-15` —— Pass 层编排的自我描述。
- `src/intrinsics.py:88-92` —— Fortran→C++ 运行时映射的唯一权威表。
- `src/abi/call_lowering.py`（`wrap_call_arg`）—— 调用实参 ABI 包装的实际实现（本文 §7 只引用其入口）。
