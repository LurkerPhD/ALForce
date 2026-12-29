# ALForce 内核设计文档 — CppIR 层 + 发射器（emitter）

> 读者假定：**完全不了解本项目**。
> 纪律：本文所有事实来自**代码本身**（类定义、字段、函数体、分支、常量表、字面量表）。
> docstring / 注释仅用于定位，不作为事实依据；凡只能靠注释支撑的结论标注「注释云云，代码未证实」；
> 代码与注释矛盾时以代码为准并显式标注。每条论断附 `相对路径:行号`。
> 无法从代码确定处写 `待确认`。

---

## 0. 这一层是什么与边界架构

ALForce 是 Fortran → C++ 转译器。在 `BoundProgram` 密封降维之后，进入**纯 C++17 中间表示与薄渲染层 `src/alforce/cpp_ir/`**（由 `import-linter` 契约 #2/#3 严格禁止导入 `hir` 与 `passes`）：

```mermaid
flowchart LR
    LOW["lowering/ (Pass 14)\nbound_unit.py 等降维模块"]

    subgraph CPPIR["src/alforce/cpp_ir/ (零 Fortran 知识 · 禁止导入 hir/passes)"]
        direction LR
        NODES["结构化 CppIR 节点模型\nnodes.py (CppTranslationUnit / Stmt)\ncpp_types.py (CppType)\nexpressions.py (CppExpression)"]
        VAL["IR 校验门禁\nvalidation.py: validate_translation_unit()\n1. _validate_labels (V001)\n2. _validate_types (V002-V004)\n3. _validate_function_names (V005)\n4. _validate_recursive_lambda_binding"]
        AUX["纯分析 / 改写辅助\nanalysis.py + transform.py"]
        EMIT["无状态薄渲染层 (Pass 15 调用)\nemitter.py 编排 4 子模块:\n_emit_base.py / _emit_header.py\n_emit_stmts.py / _emit_io.py"]
        NODES --> VAL
        NODES -.-> AUX
        VAL -->|"校验通过放行"| EMIT
    end

    ABI["alforce.abi\nAbiTarget / compiler_header_macros\ntype_to_string"]
    FAIL["单单元 Diagnostic 汇报\nstep6_transpile 仅写占位 .h"]
    OUT["C++17 源码文本\n*.cpp / *.h / *.map.json\ncommon_blocks.{h,cpp}\n会话级 F2C_MIXED_BUILD"]

    LOW --> NODES
    ABI --> NODES
    ABI --> EMIT
    VAL -.->|"校验失败 (不中断同批)"| FAIL
    EMIT --> OUT
```

CppIR 的职责边界：

| 层 | 可以 | 不可以 |
|---|---|---|
| `src/alforce/passes/` | 分析 `SourceProgram`/`SemanticBuilder`、填充 `ctx.*`、密封与调度 lowering | 发 C++ 语法串、直接构造 CppIR 节点（契约 #5 仅放行 3 条直接豁免边） |
| `src/alforce/lowering/` | 只读消费 `BoundProgram` 降级为 CppIR 节点 | 做名称解析/类型推断、导入 `passes`（契约 #1） |
| `src/alforce/cpp_ir/` | 表达 C++ 语义、发射文本、分析/校验/变换 CppIR 树 | 含 Fortran 知识、引用 HIR 节点或导入 `passes`（契约 #2/#3） |

> **现行补充**：`BoundLoweringPass`（`src/alforce/passes/bound_lowering.py` + `src/alforce/lowering/bound_unit.py:L2244`）在产出每个 `CppTranslationUnit` 前调用 `validate_translation_unit(tu)` 校验四类不变量（含 `_validate_recursive_lambda_binding`）；薄发射器已拆分为 `emitter.py` + `_emit_base.py` / `_emit_header.py` / `_emit_stmts.py` / `_emit_io.py`，并在会话粒度决策 `#define F2C_MIXED_BUILD`。

当前 `src/alforce/cpp_ir/` 包包含 12 个文件（`blockdata.py` 已在 branch-aware 重构后移除）：

| 文件 | 角色 |
|---|---|
| `src/alforce/cpp_ir/__init__.py` | 包门面（重导出类型与节点） |
| `src/alforce/cpp_ir/cpp_types.py` | C++ 类型 IR 节点 |
| `src/alforce/cpp_ir/nodes.py` | 语句 / 单元 / 声明节点 + 序列化 + body 字段权威 |
| `src/alforce/cpp_ir/expressions.py` | 表达式节点（每个带 `render()`） |
| `src/alforce/cpp_ir/emitter.py` | 顶层无状态发射编排 + `F2C_MIXED_BUILD` 会话头渲染 |
| `src/alforce/cpp_ir/_emit_base.py` | `_LineBuffer`、行号映射 `#line`、`emit_type` 转发 |
| `src/alforce/cpp_ir/_emit_header.py` | `.h` 头文件与 `common_blocks.{h,cpp}` 渲染 |
| `src/alforce/cpp_ir/_emit_stmts.py` | 函数签名、`BIND(C)` 边界与语句分派渲染 |
| `src/alforce/cpp_ir/_emit_io.py` | `WRITE`/`READ`/`INQUIRE` 等 I/O 链渲染 |
| `src/alforce/cpp_ir/transform.py` | CppIR→CppIR 改写 |
| `src/alforce/cpp_ir/analysis.py` | CppIR 上的分析（goto 目标、变量名收集） |
| `src/alforce/cpp_ir/validation.py` | CppIR 校验（4 项检查，返回 `Diagnostic`，不抛） |

CppIR 层**自身不产生 C++ 文本的地方只有一处例外**：表达式节点把 `render()` 方法内建在自己身上
（`expressions.py:68`），而这个 `render()` 需要外部传入一个「类型→文本」函数 `emit_type`
（见 §2.2）。所有语句/单元级的 C++ 文本决策集中在 `emitter.py`。

---

## 1. 四组节点穷尽清单

本节把 `nodes.py` / `expressions.py` / `cpp_types.py` / `blockdata.py` 里**全部 dataclass 类**按四组列出。
字段名、类型、默认值来自反射（`dataclasses.fields`）与逐行阅读，二者一致。默认值列写 `—` 表示无默认
（dataclass 必填）或该字段无默认值。

### 1.1 语句节点（`nodes.py`，全部继承 `CppStatement`）

`CppStatement`（`nodes.py:98`）**不是 dataclass**，是一个普通基类，带一个类属性
`source_loc: Any = None`（`nodes.py:104`）和两个方法 `to_dict()`/`from_dict()`（`nodes.py:106`/`116`）。
它的 24 个 dataclass 子类如下；同一个数字也说明它们与 `emitter._EMIT_STMT_DISPATCH`（§3.6）**一一对应、无遗漏**。

| 类 | 行 | 字段（名: 类型 = 默认） | 含义 |
|---|---|---|---|
| `CppCompound` | 124 | `stmts: List[CppStatement] = []` | 花括号块 `{ ... }` |
| `CppVarDecl` | 130 | `name: str=""`；`type: CppType=CppFundamentalType(F2C_INTEGER_CTOR,4)`；`init: Optional[str]=None`；`init_expr: Optional[CppExpression]=None`；`is_static/is_const/is_constexpr/is_extern: bool=False`；`alignas: str=""`；`comment: str=""`；`lead_comment: str=""` | 变量声明（含可选初始化） |
| `CppExprStmt` | 158 | `expr_obj: CppExpression = None` | 表达式语句（如赋值） |
| `CppPreprocDirective` | 174 | `text: str=""` | 逐字继承的预处理器行（`#ifdef`/`#else`/`#endif`） |
| `CppReturn` | 185 | `value: str=""`；`value_expr: Optional[CppExpression]=None` | `return [expr];` |
| `CppWhile` | 210 | `cond_obj: Optional[CppExpression]=None`；`body: List[CppStatement]=[]` | `while (cond) { body }` |
| `CppFor` | 222 | `init: str=""`；`cond_obj: Optional[CppExpression]=None`；`incr: str=""`；`body: List[CppStatement]=[]` | `for (init; cond; incr) { body }` |
| `CppIf` | 237 | `cond_obj: Optional[CppExpression]=None`；`then_body: List[CppStatement]=[]`；`else_body: List[CppStatement]=[]` | `if / else if / else` |
| `CppGoto` | 245 | `label: int=0`；`name: str=""` | `goto label_N;`（`name` 非空 → `goto name;`） |
| `CppContinue` | 252 | （无自有字段） | `continue;`（Fortran 无名 DO 的 CYCLE） |
| `CppBreak` | 257 | （无自有字段） | `break;`（Fortran 无名 DO 的 EXIT） |
| `CppLabel` | 262 | `label: int=0`；`name: str=""` | `label_N:;` 或具名标签 |
| `CppSwitch` | 269 | `expr_obj: Optional[CppExpression]=None`；`cases: List[CppCase]=[]` | `switch (expr) { case ... }` |
| `CppLambda` | 343 | `name: str=""`；`params: List[CppParam]=[]`；`body: List[CppStatement]=[]`；`return_type: Optional[CppType]=None`；`comment: str=""` | `auto name = [&](params) -> ret { body };` |
| `CppWriteStmt` | 357 | 见 §1.5 I/O 详表 | `WRITE`/`PRINT` |
| `CppReadStmt` | 398 | 见 §1.5 | `READ` |
| `CppOpenStmt` | 436 | 见 §1.5 | `OPEN` |
| `CppCloseStmt` | 477 | 见 §1.5 | `CLOSE` |
| `CppInquireStmt` | 492 | 见 §1.5 | `INQUIRE` |
| `CppRewindStmt` | 541 | `unit: str=""`；`err_label: Optional[int]=None`；`iostat_var: Union[str,CppExpression]=""` | `REWIND` |
| `CppBackspaceStmt` | 549 | 同 `CppRewindStmt` | `BACKSPACE` |
| `CppEndfileStmt` | 557 | 同 `CppRewindStmt` | `ENDFILE` |
| `CppWhereStmt` | 569 | `loop_bound: str=""`；`mask_var: str=""`；`loop_var: str="_f2c_wi"`；`int_width: int=4`；`body: List[CppStatement]=[]`；`elsewhere: List[CppElsewhere]=[]` | `WHERE` 构造 |
| `CppForallStmt` | 647 | `indices: List[CppForallIndex]=[]`；`mask_var: Optional[str]=None`；`body: List[CppStatement]=[]`；`int_width: int=4` | `FORALL` 构造（嵌套循环） |

**两个 `__post_init__` 自动转换（代码事实，非注释）**：

- `CppVarDecl.__post_init__`（`nodes.py:150-155`）：若 `init` 非空而 `init_expr` 为空，把 `init` 包成
  `CppLiteral(value=init)` 赋给 `init_expr`，并把 `init` 清回 `None`。故 `init` 是**遗留字段**，
  任何构造后读取 `init` 都得到 `None`。
- `CppReturn.__post_init__`（`nodes.py:197-203`）：`value` 非空且 `value_expr` 为空时转成 `CppLiteral`，
  并把 `value` 清空；`value==""` 表示裸 `return;`。
- `CppExprStmt.__post_init__`（`nodes.py:166-171`）：`expr_obj is None` → 置为 `CppLiteral(value="")`；
  是 `str` → 包成 `CppLiteral`。

### 1.2 辅助（非语句、非表达式）节点

这些**不是** `CppStatement` 子类，但对 IR 完整（也进 `from_dict` 的 `_AUX_REGISTRY`）：

| 类 | 行 | 字段 | 含义 |
|---|---|---|---|
| `CppCase` | 276 | `value: str=""`；`body: List[CppStatement]=[]`；`is_default: bool=False` | `switch` 的一个 `case` |
| `CppElsewhere` | 590 | `mask: Optional[str]=None`；`body: List[CppStatement]=[]` | `WHERE` 的 `ELSEWHERE` 分支 |
| `CppForallIndex` | 666 | `var: str=""`；`start: str="1"`；`end: str="1"`；`step: str="1"` | `FORALL` 一个维度 |
| `CppSliceRange` | 843 | `kind: str="range"`；`lo: str=""`；`hi: Optional[str]=None`；`step: Optional[str]=None` | 数组区段一维（`"range"`/`"index"`） |
| `CppStructMember` | 30 | `name: str=""`；`type: CppType=CppFundamentalType(F2C_INTEGER_CTOR,4)`；`array_extents: List[str]=[]`；`init: Optional[str]=None` | 派生类型的一个成员 |
| `CppCommonMember` | 328 | `name: str=""`；`type: CppType=…`；`offset: int=0`；`is_array: bool=False`；`array_extents: List[str]=[]`；`lower_bounds: List[str]=[]` | COMMON 块一个成员 |

### 1.3 单元与声明节点（`nodes.py`）

| 类 | 行 | 字段 | 含义 |
|---|---|---|---|
| `CppTranslationUnit` | 39 | `source_path: str=""`；`header_name: str=""`；`includes: List[str]=[]`；`cpp_includes: List[str]=[]`；`extern_c_blocks: List[CppExternBlock]=[]`；`global_vars: List[CppGlobalVar]=[]`；`common_blocks: List[CppCommonBlock]=[]`；`forward_decls: List[str]=[]`；`constructor_functions: List[CppFunction]=[]`；`struct_defs: List[CppStructDef]=[]` | 一个 `.cpp` 文件 |
| `CppExternBlock` | 54 | `functions: List[CppFunction]=[]` | `extern "C" { ... }` 块 |
| `CppFunction` | 64 | `name: str=""`；`return_type: CppType=CppFundamentalType("void",0)`；`params: List[CppParam]=[]`；`body: List[CppStatement]=[]`；`early_decls: List[CppStatement]=[]`；`is_program: bool=False`；`comment: str=""`；`is_constructor: bool=False`；`module_name: str=""`；`is_bind_c: bool=False` | 一个 `extern "C"` 函数 |
| `CppParam` | 79 | `name: str=""`；`cpp_name: str=""`；`type: CppType=CppFundamentalType("void",0)`；`is_void_ptr: bool=True`；`is_assumed_char: bool=False`；`is_optional: bool=False`；`is_const: bool=False`；`is_value: bool=False`；`is_bind_c_byaddr: bool=False`；`default_value: Optional[str]=None` | 函数参数（ABI 上恒为 `void*`，带类型别名） |
| `CppGlobalVar` | 288 | `name: str=""`；`type: CppType=…`；`is_extern: bool=True`；`is_static: bool=False`；`is_constexpr: bool=False`；`is_constexpr_def: bool=False`；`alignas: str=""`；`module_name: str=""`；`init: Optional[str]=None` | 文件作用域全局变量 |
| `CppCommonBlock` | 305 | `name: str=""`；`cpp_name: str=""`；`size: int=0`；`members: List[CppCommonMember]=[]`；`declaring_files: List[str]=[]` | COMMON 块存储区 |
| `CppStructDef` | 22 | `name: str=""`；`members: List[CppStructMember]=[]`；`comment: str=""` | 派生类型 → C++ `struct` 定义 |

> 注意：`CppFunction` 的 `is_program`/`is_constructor`/`module_name`/`is_bind_c` 三个布尔 + 一个名字，
> 是发射器决定「函数名怎么拼、参数怎么排、是否走构造器分支」的全部输入（§3.5）。

### 1.4 表达式节点（`expressions.py`）

基类 `CppExpression`（`expressions.py:60`）是 dataclass，唯一字段
`source_loc: Any = None`，并定义 `render(emit_type=None) -> str`（`:68`），
基类实现直接 `raise NotImplementedError`（`:70`）。

中间基类 `CppNamedBase`（`expressions.py:73`）继承 `CppExpression`，**不是** dataclass 声明
（但 `dataclasses.is_dataclass` 对其返回 True，因为它继承了 dataclass 字段）。它声明
`name`/`module_name` 两个抽象 property（`:89`/`:93`）和 `_named_base(fallback)`（`:97`）；
后者是「名字→文本」的唯一规则：`module_name` 非空则渲染成
`DEFAULT_TARGET.module_symbol(module_name, name)`，否则渲染 `fallback`（`:108-110`）。
引用类节点共 6 个继承它。

表达式节点共 **34 个**（反射计数，不含 `CppExpression` 与 `CppNamedBase`）：

| 类 | 行 | 基类 | 字段 | `render()` 输出 |
|---|---|---|---|---|
| `CppLiteral` | 113 | `CppExpression` | `value: str=""`；`lit_type: str=""` | 逐字返回 `value` |
| `CppVariableRef` | 123 | `CppNamedBase` | `name`；`safe_name`（`__post_init__` 里预计算）；`module_name` | `_named_base(safe_name)` |
| `CppVoidPtrRef` | 144 | `CppExpression` | `name: str=""` | `(void*)&name` |
| `CppPtrDeref` | 153 | `CppExpression` | `ptr_name`；`target_type` | `*static_cast<T*>(ptr)` |
| `CppF2CArg` | 167 | `CppExpression` | `inner: Optional[CppExpression]=None`；`int_width: int=4`；`real_width: int=4` | `F2C_ARG_WRAPPER(...)`，含整数/逻辑/关系/双精度/浮点字面量的加宽分支（§2.3） |
| `CppBinaryOp` | 355 | `CppExpression` | `left`；`op: str=""`；`right` | `lhs op rhs`，按 `_CPP_BINOP_PRECEDENCE` 补括号（`:345`） |
| `CppUnaryOp` | 387 | `CppExpression` | `op`；`operand` | `op(operand)` |
| `CppFunctionCall` | 398 | `CppExpression` | `name`；`args: List[CppExpression]=[]`；`is_intrinsic: bool=False` | `name(a, b)` |
| `CppF2CAbiCall` | 410 | `CppExpression` | `name`；`args`；`mod_name: str=""` | `DEFAULT_TARGET.call_symbol(name, mod_name)(args)` |
| `CppArrayRef` | 423 | `CppNamedBase` | `name`；`module_name`；`indices: List[CppExpression]=[]`；`elem_form: str=""` | `elem_form==OP_CALL` → `base(i, j)`，否则 `base[i, j]` |
| `CppStringLiteral` | 469 | `CppExpression` | `value: str=""` | 逐字返回 `value` |
| `CppMemberAccess` | 478 | `CppExpression` | `target`；`member: str=""`；`indices: List[CppExpression]=[]` | `target.member` 或 `target.member(i, j)`；`target` 为空 → `/* ? */` |
| `CppMethodCall` | 498 | `CppExpression` | `target`；`method: str=""`；`args` | `target.method(args)`；`target` 空 → `/* ? */` |
| `CppSubstringRef` | 515 | `CppNamedBase` | 16 字段，见下 | 多形态：元素下标 + `.substr`/`.slice`/`{lo,hi}`（§2.4） |
| `CppSubstringWrite` | 752 | `CppNamedBase` | 12 字段，见下 | `prefix({lo, hi}) = value` |
| `CppSliceRef` | 864 | `CppNamedBase` | `name`；`safe_name`；`slices: List[CppSliceRange]=[]`；`module_name`；`raw_array: str=""`；`raw_extents: List[str]=[]`；`raw_lower_bounds: List[str]=[]`；`descriptor_slice: bool=False` | `base({lo,hi}, ...)` 或 `f2c::raw_array_slice<T>(...)` |
| `CppRowRef` | 986 | `CppExpression` | `name`；`safe_name`；`row_index`；`slice_range: Optional[CppSliceRange]` | `name.row(i)` / `name.row(i, {…})` |
| `CppColRef` | 1023 | `CppExpression` | `name`；`safe_name`；`col_index`；`slice_range` | `name.col(j)` / `name.col(j, {…})` |
| `CppInitializerList` | 1060 | `CppExpression` | `elements: List[CppExpression]=[]` | `{a, b, c}` |
| `CppParenExpr` | 1105 | `CppExpression` | `inner` | `(inner)` |
| `CppDataRef` | 1115 | `CppExpression` | `inner` | `inner.data()` |
| `CppAddrOf` | 1125 | `CppExpression` | `inner` | `&inner` |
| `CppReinterpretCast` | 1135 | `CppExpression` | `target_type: str="void*"`；`inner` | `reinterpret_cast<T>(inner)` |
| `CppStaticCast` | 1147 | `CppExpression` | `target_type: str="void"`；`inner` | `static_cast<T>(inner)` |
| `CppStringLen` | 1159 | `CppExpression` | `inner` | `inner.len()` |
| `CppFortranArrayRef` | 1169 | `CppNamedBase` | `name`；`safe_name`；`module_name`；`indices` | `base(i, j)`（恒用 `operator()`） |
| `CppF2CCommonBind` | 1192 | `CppExpression` | `block_name`；`safe_block`；`block_size: int=0`；`comment_name`；`members: List[str]=[]` | `F2C_COMMON(safe_block), m1, m2`；另有 `comment()` 方法（`:1219`） |
| `CppDeref` | 1228 | `CppExpression` | `inner` | `*inner` |
| `CppPtrAdd` | 1238 | `CppExpression` | `base`；`offset: str="0"` | `base + offset` |
| `CppLambdaExpr` | 1249 | `CppExpression` | `capture: str="&"`；`params: List[str]=[]`；`body`；`return_type: str=""` | `[&](params) -> ret{ return body; }` |
| `CppAsLogical` | 1268 | `CppExpression` | `inner` | `as_logical_fn_name()(inner)` |
| `CppCommaExpr` | 1288 | `CppExpression` | `left`；`right` | `(lhs, rhs)` |
| `CppFunctionPtrCall` | 1300 | `CppExpression` | `ptr_name: str=""`；`return_type: str="void"`；`n_args: int=1`；`call_args: List[CppExpression]=[]` | `(*reinterpret_cast<ret(*)(void*,…)>(ptr))(args)` |
| `CppTemplateInstantiation` | 1315 | `CppExpression` | `template_name: str=""`；`template_args: List[str]=[]`；`ctor_args: List[CppExpression]=[]`；`is_aggregate: bool=False` | `Tpl<A,B>(args)`，或 `is_aggregate` 时 `Tpl<A,B>{args}` |

`CppSubstringRef` 全部字段（`expressions.py:528-605`）：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `name` | `str` | `""` | 基名 |
| `safe_name` | `str` | `""` | `__post_init__` 预计算 |
| `module_name` | `str` | `""` | 非空 → 模块修饰符号 |
| `lo` | `Optional[CppExpression]` | `None` | 1-based 起点 |
| `hi` | `Optional[CppExpression]` | `None` | 1-based 终点（None = 到末尾） |
| `step` | `Optional[CppExpression]` | `None` | 跨步 |
| `is_char_array` | `bool` | `False` | True → 走 `.slice`/`raw_array_slice` 而非 `.substr` |
| `numeric_slice` | `bool` | `False` | 数值/逻辑一维区段 |
| `whole_array` | `bool` | `False` | 区段即整数组 → 渲染裸数组名（零拷贝） |
| `indices` | `List[CppExpression]` | `[]` | 元素下标 |
| `fortran_style_indices` | `bool` | `False` | True → `arr(i)` 1-based `operator()` |
| `flat_0based_indices` | `bool` | `False` | True → 已是拍平 0-based 下标 |
| `elem_form` | `str` | `""` | `OP_CALL`/`FLAT`，元素下标形态权威 |
| `raw_array_elem` | `str` | `""` | 裸 C 数组成员元素类型 |
| `raw_array_lb` | `str` | `"1"` | 裸数组 Fortran 下界 |
| `address_mode` | `bool` | `False` | True → 渲染 `&s(lo)`（取地址） |
| `single_char` | `bool` | `False` | True → 渲染 `s(J)`（单字符比较用） |

`CppSubstringWrite` 全部字段（`expressions.py:769-794`）：`name`、`safe_name`、`module_name`、
`lo`、`hi`、`value`、`indices`、`fortran_style_indices`、`flat_0based_indices`、`elem_form`、
`raw_array_elem`、`raw_array_lb`（含义同 `CppSubstringRef` 对应项）。

**两个模块级常量**：`OP_CALL = "op_call"`、`FLAT = "flat"`（`expressions.py:56-57`），
被 `CppArrayRef` / `CppSubstringRef` / `CppSubstringWrite` 的 `elem_form` 字段使用。

**两个结构化谓词（模块级函数）**：
`is_zero_init(expr)`（`:1070`）—— `None`、`CppLiteral(value="")`、单元素 `{0}` 判为「零初始化」；
`is_one_literal(expr)`（`:1093`）—— 结构上是字面量 `1`（`CppLiteral.value == "1"`）。
`contains_call(expr)`（`:1333`）—— 树中任意位置是否有调用节点（列表见 `:1344-1346`）。

> 代码瑕疵（不是错误，但值得记录）：`expressions.py:466` 有一个**孤立的 `@dataclass` 装饰器**
> 紧跟在另一个 `@dataclass`（`:469`）之前，二者共同装饰 `CppStringLiteral`（`:470`）。
> Python 允许装饰器之间夹空行，故可解析；效果是对同一类应用 `dataclass` 两次（幂等）。

### 1.5 I/O 语句节点逐字段（`nodes.py`）

`CppWriteStmt`（`:357`）18 字段：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `unit` | `str` | `"6"` | I/O 单元号 |
| `fmt` | `str` | `"*"` | 格式（已是 C++ 原生文本） |
| `fmt_expr` | `Optional[CppExpression]` | `None` | 表达式/变量格式（非 None 时优先） |
| `items` | `List[CppExpression]` | `[]` | 输出项 |
| `int_width` / `real_width` | `int` | `4` / `4` | 本文件 INTEGER/REAL 宽度（无格式写加宽用） |
| `iostat_var` | `Optional[Union[str,CppExpression]]` | `None` | `IOSTAT=` 目标 |
| `err_label` / `end_label` | `Optional[int]` | `None` | `ERR=` / `END=` 标签 |
| `advance` | `str` | `""` | `ADVANCE=`（`"NO"` 走非推进） |
| `rec` | `Optional[str]` | `None` | `REC=` 直接访问记录号 |
| `internal_file` | `Optional[str]` | `None` | 内部文件 CHARACTER 变量 |
| `internal_file_lo` / `internal_file_hi` | `Union[int,CppExpression,None]` | `None` | 子串范围（1-based） |
| `nml_group` | `str` | `""` | `NAMELIST` 组名 |
| `namelist_vars` | `List[str]` | `[]` | NAMELIST 变量名 |
| `unformatted` | `bool` | `False` | 无格式 I/O |

`CppReadStmt`（`:398`）15 字段：`unit: str=""`、`fmt: str="*"`、`items`、`int_width`、`real_width`、
`iostat_var`、`err_label`、`end_label`、`rec`、`pos: Optional[str]=None`（流定位）、`internal_file`、
`nml_group`、`namelist_vars`、`unformatted`。

`CppOpenStmt`（`:436`）25 字段：`unit`、`file: str=""`/`file_expr`、`status`/`status_expr`、
`access`/`access_expr`、`form`/`form_expr`、`recl: Optional[str]=None`、`action`/`action_expr`、
`position`/`position_expr`、`delim`/`delim_expr`、`pad`/`pad_expr`、`blank`/`blank_expr`、
`iostat_var: Union[str,CppExpression]=""`、`newunit_var: str=""`、`err_label: Optional[int]=None`。
每对 `<spec>`/`<spec>_expr` 遵循同一规则：`<spec>` 存带引号字面量、`<spec>_expr` 存表达式且**优先**
（发射器按 `expr` 先判，见 §3.4）。

`CppCloseStmt`（`:477`）5 字段：`unit`、`status`/`status_expr`、`iostat_var`、`err_label`。

`CppInquireStmt`（`:492`）29 字段：`unit`、`file`/`file_expr`；逻辑/整型查询
`exist_var`、`opened_var`、`named_var`、`number_var`、`recl_var`、`nextrec_var`、`pos_var`、`size_var`；
字符型查询 `name_var`、`sequential_var`、`direct_var`、`access_var`、`blank_var`、`formatted_var`、
`form_var`、`action_var`、`position_var`、`delim_var`、`pad_var`、`unformatted_var`、`stream_var`；
以及 `err_label`、`iostat_var`。（字段清单以 `nodes.py:502-538` 为准。）

`CppRewindStmt`/`CppBackspaceStmt`/`CppEndfileStmt`（`:541`/`:549`/`:557`）各 3 字段。

### 1.6 body 字段权威（`nodes.py`）

`_BODY_ATTRS_BY_CLASS`（`nodes.py:614-625`）是「哪些字段装嵌套语句列表」的**字段名权威**：

```
CppCompound:'stmts'  CppFor:'body'  CppWhile:'body'  CppForallStmt:'body'
CppLambda:'body'  CppIf:('then_body','else_body')  CppWhereStmt:('body','elsewhere')
CppElsewhere:'body'  CppSwitch:('cases',)  CppCase:'body'
```

`CPP_CONTAINER_CLASSES`（`:627`）是上表的类元组；`cpp_stmt_body_attrs(stmt)`（`:630`）
用 `isinstance` 返回该节点的 body 属性名元组（叶子返回 `()`）。
`transform.py` 与 `analysis.py` 的全部递归遍历都走这个函数（§5、§6）。
`tests/unit/test_cpp_stmt_body_attrs.py`（`nodes.py:613` 注释所指）通过反射重推导，新增 body 字段而未登记会失败。

> **存在两套并行的 body 遍历权威**（代码事实）：
> 一套是上面的 `nodes.cpp_stmt_body_attrs`（被 transform/analysis 用），
> 另一套是 `validation._stmt_child_bodies`（`validation.py:70`，被 validation 用），
> 后者是**手写 isinstance 链**而非调用前者。二者覆盖的容器集合相同，但代码上是两份。
> 前者的 docstring 与后者 docstring 都自称「SINGLE authority」（`nodes.py:601`、`validation.py:73`），
> 这一点二者矛盾——以代码为准：它们是两份独立实现。

---

## 2. 类型系统（`cpp_types.py`）

### 2.1 类型节点种类（7 个 dataclass + 基类）

`CppType`（`cpp_types.py:16`）是空 dataclass 基类。7 个子类：

| 类 | 行 | 字段 | 含义 |
|---|---|---|---|
| `CppFundamentalType` | 165 | `name: str=""`；`size: int=4` | 基元类型（`f2c_i4`、`f2c_r8` …） |
| `CppArrayType` | 192 | `element_type: CppType=CppFundamentalType()`；`extents: List[str]=[]`；`lower_bounds: List[str]=[]`；`is_c_array: bool=False`；`is_assumed_size: bool=False`；`is_assumed_shape: bool=False`；`view_base: str=""`；`zero_init: bool=False`；`local_inline_storage: bool=False` | 列主序数组类型 |
| `CppStringType` | 244 | `length: int=1`；`deferred: bool=False` | 定长字符串 `f2c::string<N>`；`deferred` → `fstring_dyn` |
| `CppPointerType` | 269 | `pointee_type: CppType=CppFundamentalType()`；`is_function: bool=False`；`signature: str=""` | 指针 `T*`；函数指针用 `signature` 全文 |
| `CppReferenceType` | 283 | `pointee_type: CppType=CppFundamentalType()` | 引用 `T&`（EQUIVALENCE 别名等） |
| `CppTemplateType` | 307 | `kind: str=""`；`name: str=""` | 运行时模板实例（`f2c::common_ref<T>` …） |
| `CppNamedType` | 333 | `name: str=""`；`size: int=0` | 具名用户/库类型（派生类型 `struct`） |

**基元类型的 `{w}` 占位替换**：`CppFundamentalType.__post_init__`（`:179-181`）在构造时把名字里
的 `"{w}"` 用 `str(size)` 替换。这是唯一一处「默认 kind 名 → 显式宽度名」的转换点：
构造后 `name` 不再含 `{w}`。代码不印证注释里「src/abi/names 用 {w} 拼写」的说法——见
`待确认`，但替换逻辑本身是代码事实。

**`CppTemplateType` 的一致性守卫**（`:319-328`）：`kind` 与 `name` 必须同时非空或同时为空，
否则 `__post_init__` 抛 `ValueError`。四个 `KIND_*` 常量在 `:301-304`：
`common_ref` / `ptr_array` / `scalar_ptr` / `desc_array`。

**`CppArrayType` 关键语义（代码事实）**：

- `extents` 长度就是 Fortran rank；注释（`:200-207`）称语料实测 10750 次 `type_to_string` 从未见过空
  `extents` 或 `is_assumed_size=True`——**注释云云，代码未证实**，但该字段语义由
  `CppArrayType` 到文本的映射（§2.2）与 emitter 的数组分支（§3.3）共同使用，是真实读取的字段。
- `view_base` 非空 → 发射器产出**非拥有视图** `arr<T> name((T*)::BASE, {extents})`（`emitter.py:187-197`）。
- `zero_init` 是 `--finit-local-zero` 的唯一开关，默认关闭（gfortran 默认不初始化局部量）。
- `local_inline_storage` 声明「可改写成内联存储 `f2c::farrs`」；是否真的改写由
  `type_mapping.local_array_is_farrs` 决定（`emitter.py:224`）。

### 2.2 类型 → C++ 文本的映射**不在** `cpp_types.py`

`cpp_types.py` **不含**任何 `to_string`。类型到 C++ 文本的唯一权威是
`src/abi/types.py:type_to_string`（`src/abi/types.py:23-55`）：

| 类型 | 输出 |
|---|---|
| `CppFundamentalType` | `t.name` |
| `CppStringType` | `deferred` → `fstring_dyn_type_name()`；否则 `fstring_type_name(t.length)` |
| `CppArrayType` | `arr_type_name(type_to_string(element_type), len(extents), omit_rank=(len(extents)==1))` |
| `CppPointerType` | `is_function` → `t.signature`；否则 `elem*` |
| `CppReferenceType` | `pointee_type&` |
| `CppTemplateType` | `t.name` |
| `CppNamedType` | `t.name` |
| 未知 | `raise PipelineError(...)`（`src/abi/types.py:53`） |

要点（代码事实）：

1. `type_to_string` 对 `CppArrayType` **只读 `element_type` 和 `len(extents)`**，不读 extents 的数值、
   不读 `is_c_array`/`view_base`/`is_assumed_size`/`is_assumed_shape`/`zero_init`。这些字段全部由
   **emitter 的声明分支**消费（§3.3），所以同一个 `CppArrayType` 在不同上下文（普通声明 vs 裸 C 数组
   vs farrs vs view）会渲染成不同文本，而 `type_to_string` 只给出默认形态。
2. `type_to_string` 对未知 `CppType` **抛异常**而非回退（`:53-55`）。
3. 该函数是 `cpp_ir` 的**上游**（`src/abi/types.py:15-19` 从 `src.cpp_ir.cpp_types` 导入），
   即存在 `abi.types → cpp_ir.cpp_types` 的依赖边；`emitter.emit_type`（`emitter.py:54-57`）
   是唯一的懒加载转发口，用以打破导入环（`emitter.py:49-52` 注释；代码上确为函数内 `import`）。

### 2.3 结构谓词（不是类型节点，但定义「这个类型是什么」）

`cpp_types.py` 提供一系列 `is_*_cpp_type` 结构谓词，全部按 `isinstance` + `name` 常量集判断，
**比较渲染后的文本**：

| 谓词 | 行 | 判据 |
|---|---|---|
| `is_void_cpp_type` | 22 | `None` 或 `hasattr(name)` 且 `name in (None,'void','')` |
| `is_char_cpp_type` | 35 | `CppFundamentalType` 且 `name=="char"` |
| `is_auto_cpp_type` | 45 | `CppFundamentalType` 且 `name=="auto"` |
| `is_i8_cpp_type` | 56 | `CppFundamentalType` 且 `name=="f2c_i8"` |
| `is_integer_cpp_type` | 77 | name ∈ `{f2c_i1,i2,i4,i8,i16}`（`:72`） |
| `is_float_cpp_type` | 92 | name ∈ `{f2c_r4,r8,r16}`（`:87`） |
| `is_logical_cpp_type` | 111 | name ∈ `{f2c_l1,l2,l4,l8,l16}`（`:102`） |
| `is_aliased_logical_cpp_type` | 129 | name ∈ `{f2c_l1,l2,l16}`（`:124`，与整型别名冲突的 kind） |
| `is_complex_cpp_type` | 140 | name ∈ `{f2c_c8,c16,c32}`（`:106`） |
| `is_numeric_fundamental_cpp_type` | 151 | 上述四集合之并（`:145`） |
| `is_fortran_character_cpp_type` | 252 | `CppStringType`，或递归 `CppArrayType` 的元素 |
| `is_zero_fillable_local_element_type` | 417 | `CppStringType` 或 numeric fundamental |

`collect_named_type_names(cpp_type, into)`（`:343`）递归收集 `CppNamedType` 名（只下降 `CppArrayType`）。

### 2.4 序列化（`cpp_types.py`）

`_TYPE_KIND_MAP`（`:362`）把类名映射到类；`cpp_type_to_dict`（`:373`）递归转 dict；
`cpp_type_from_dict`（`:392`）递归重建，未知类型**原样返回 dict**（不抛）。

> `CppReferenceType` 与 `CppTemplateType` **没有**从包门面 `__init__.py` 再导出
> （见 §7），但它们是 `_TYPE_KIND_MAP` 的成员，序列化正常。

---

## 3. emitter（`emitter.py`）

### 3.1 无状态性在代码上的体现

**结论：`emitter.py` 本身没有任何模块级可变状态。** 代码证据：

- 模块级带值名字只有 `_LINE_DIRECTIVE_RE = re.compile(...)`（`:96`，编译后的正则，不可变）
  和 `_EMIT_STMT_DISPATCH`（`:1063`，一个 dict，导入时构建，**运行时从不被写入**——
  全仓库唯一引用是 `:980` 的 `.get()`）。
- 没有任何 `global` 语句（`grep "global "` 仅命中 docstring 文本）。
- `CppEmitter` 类（`:2027`）**没有 `__init__`、没有实例属性**，四个方法全部直接转发到模块级函数。
- 每个 `emit_*` 函数把状态放**局部**：`emit_translation_unit` 每次新建 `_LineBuffer()`（`:1869`）。
- `_LineBuffer`（`:83-93`）继承 `list`，把逐次发射的状态 `last_loc`/`source_map`
  作为**类属性默认值**，运行时用 `setattr` 写在实例上（`:153`；`getattr` 读，`:130`/`139`）。
  因每次发射都新建实例，跨调用不泄漏。注意 `_LINE_DIRECTIVE_RE`/`_emit_source_line_directive`
  对普通 `list` 也安全：`setattr` 抛 `AttributeError` 时被 `except` 吞掉（`:154-155`）。

对照：`nodes.py` **有**模块级可变 memo 状态——`_STMT_REGISTRY`/`_EXPR_REGISTRY`/`_AUX_REGISTRY`
三个 dict（`:704`/`:707`/`:710`），由 `_ensure_registries()`（`:749`）惰性填充。发射器不依赖它们。

### 3.2 类型/参数渲染入口

| 函数 | 行 | 职责 |
|---|---|---|
| `emit_type(t)` | 54 | 懒加载转发到 `src.abi.types.type_to_string`（唯一类型→文本口） |
| `local_array_is_farrs(t)` | 60 | 转发 `type_mapping.local_array_is_farrs` |
| `module_array_is_farrs(t)` | 71 | 转发 `type_mapping.module_array_is_farrs` |
| `extract_line_map(cpp_text)` | 100 | 从已生成文本里抓 `#line` 指令，返回 `{out_line,in_file,in_line}` 列表 |
| `_render_iostat_arg(value)` | 40 | `str` 直接用，`CppExpression` 走 `render()`，`None` → `""` |

### 3.3 语句发射函数清单

`_emit_statement(stmt, lines, indent)`（`:976`）是唯一分发点：先 `_emit_source_line_directive`
（`:118`，`#line`，受 `source_map` 门控），再查 `_EMIT_STMT_DISPATCH.get(type(stmt))`；
**未命中即 `raise PipelineError`**（`:987`），不静默丢弃。

| 发射函数 | 行 | 读的节点字段 | 输出格式 |
|---|---|---|---|
| `_emit_compound` | 992 | `stmts` | `{` … `}`，内层 `indent+1` |
| `_emit_var_decl` | 160 | `lead_comment`、`type`、`init_expr`/`init`、`is_static`/`is_const`/`is_constexpr`/`is_extern`/`alignas`、`comment`、`name` | 见 §3.3.1 |
| `_emit_expr_stmt` | 999 | `expr_obj` | `render(emit_type);` |
| `_emit_preproc_directive` | 1003 | `text` | 逐字（**列 0**，无分号） |
| `_emit_return` | 1014 | `value_expr` | `return expr;` 或 `return;` |
| `_emit_for` | 339 | `init`、`cond_obj`、`incr`、`body` | `for (init; cond; incr) {` … `}` |
| `_emit_while` | 348 | `cond_obj`、`body` | `while (cond) {` … `}` |
| `_emit_if` | 357 | `cond_obj`、`then_body`、`else_body` | `if (cond) {` … `} else if (…) {`（单项 `CppIf` 链被展平，`_emit_else_chain` `:382`） |
| `_emit_switch` | 401 | `expr_obj`、`cases[].value/is_default/body` | `switch (expr) { case V: … }`；**空 body 的 case 自动补 `break;`**（`:414`） |
| `_emit_goto` | 1021 | `label`、`name` | `goto name;` 或 `goto label_N;` |
| `_emit_continue`/`_emit_break` | 1028/1032 | — | `continue;`/`break;` |
| `_emit_label` | 1036 | `label`、`name` | `name:;` 或 `label_N:;`，缩进 `indent-1`（`:1038`） |
| `_emit_lambda` | 1043 | `params`、`return_type`、`body`、`name` | `auto name = [&](params) -> ret {` + void* 解引用块 + body + `};` |
| `_emit_write` | 418 | 见 §3.4 | `f2c::write(...)` 链 |
| `_emit_read` | 597 | 见 §3.4 | `f2c::read(...)` 链 |
| `_emit_open`/`_emit_close`/`_emit_inquire` | 734/796/807 | 见 §3.4 | 方法链 |
| `_emit_rewind`/`_emit_backspace`/`_emit_endfile` | 858/875/892 | `unit`、`err_label`、`iostat_var` | `f2c::rewind(...)` 等 |
| `_emit_where` | 898 | `loop_bound`、`loop_var`、`mask_var`、`int_width`、`body`、`elsewhere` | 外层加 `for` 包裹，嵌套则只出 if-else 链 |
| `_emit_forall` | 958 | `indices`、`mask_var`、`body`、`int_width` | 嵌套 `for`（`{` 包裹），可选 mask `if` |

#### 3.3.1 变量声明发射（最复杂分支）`_emit_var_decl`（`:160`）

前缀由 `_var_decl_prefix`（`:279`）按 **static → constexpr → const(且非 constexpr) → extern → alignas**
顺序拼（`:287-296`，注释说明 `static` 必须先于 decl-specifier）。

数组分支（`isinstance(cpp_type, CppArrayType) and cpp_type.extents`）按下列**顺序**判断：

| 顺序 | 条件 | 输出 |
|---|---|---|
| 1 | `is_c_array` | `prefix elem name[dim_args] [= init];`（裸 C 数组） |
| 2 | `view_base` | `prefix T name((elem*)::BASE, {dim_args});`（非拥有视图） |
| 3 | `init_expr is not None` | `prefix T name = <render>;` |
| 4 | `init is not None` | 花括号 → 一维 `= {…}`、多维 `(std::array<int,N>{dims}, {…})`；否则 `(dim_args, init)` |
| 5 | `local_array_is_farrs(cpp_type)` | `farrs_type_name(elem, spec) name;`（内联存储，无 dims 实参） |
| 6 | else | `zero_init` → `({{dims}}, elem{})`；否则 `(dims)` |

之后对每个非 1 下界发 `name.set_lbound(dim_idx, lb);`（`:271-276`）。

标量分支 `_emit_scalar_var_decl`（`:300`）：`auto` 类型 + `init_expr` 是带 `module_name` 的
`CppVariableRef` → `auto &name = <mangled>;`（`:313-318`）；字符串类型的 `{0}` 初始化被丢弃（`:324-326`）。

### 3.4 I/O 发射

- `_emit_write`（`:418`）：NAMELIST → `_WRITE_NAMELIST(unit,"grp").add("v",v)…`（`:431-434`）；
  内部文件 → `_emit_internal_write`（`:489`，用 `_SPRINTF`，支持子串范围 `lo/hi`）；
  外部 → `_write_chain_str`（`:546`）+ 项渲染 `_render_write_item`（`:472`，无格式时把纯整型字面量
  按 `int_width` 包成 `f2c_i4(...)`/`f2c_i8(...)`）。**字面量直通重载**：
  `_is_literal_direct_write`（`:516`）全条件满足且无项、无 ERR/END 时，产
  `f2c::write(unit, fmt, f2c::literal);`。ERR/END 分支见 `_emit_write_label_handling`（`:563`）。
- `_emit_read`（`:597`）：NAMELIST / 内部（`_SSCANF`）/ 外部三路；`_read_chain_str`（`:674`）
  拼 `.unformatted()/.rec()/.pos()/.iostat()` 与 `_handler_chain`（`:692`，`.end(label)`/`.err(label)`）。
- `_emit_open`（`:734`）：`newunit_var` → `open().newunit(v)`，否则 `open(unit)`；逐对
  `<spec>_expr` 优先再 `<spec>`；`err_label` 时用 `.exec()` 判 `if (!…exec()) goto label_N;`（`:790`）。
- `_emit_close`（`:796`）、`_emit_inquire`（`:807`，字符型查询用 `<var>.data(), <var>.capacity()` 双参，`:848`）、
  `_emit_rewind`/`_emit_backspace`/`_emit_endfile`（`:858`/`:875`/`:892`）。

### 3.5 函数 / 头文件 / 翻译单元发射

- `_emit_function`（`:1093`）：顺序 = 注释 → 构造器分支（`_emit_constructor_body` `:1131`，
  `__attribute__((constructor)) static void name()`）→ 签名 `ret name(params) {` →
  `early_decls`（`:1109`，**先于** void* 解引用）→ `expand_void_params` 解引用块（`:1116`）→ body →
  `_emit_trailing_return`（`:1148`）→ `}`。函数名走 `DEFAULT_TARGET.declared_symbol`
  （`_emit_function_name` `:1198`）；参数列表由 `_emit_function_params`（`:1160`）构造，
  `is_program` 无参（`:1162`）、`is_bind_c` 走值/指针分支（`:1170`）。
- `emit_header`（`:1212`）顺序：`_emit_header_guard`（`:1231`，include guard + `runtime/common.h` +
  `runtime/abi_mangle.h` + `includes`）→ `_emit_struct_defs`（`:1275`）→ `forward_decls`
  包在 `extern "C" { }` → `_emit_header_global_vars`（`:1323`）→ `#endif`。
- `emit_common_blocks_header`（`:1456`）：`#pragma once` + 属性 shim + `extern "C" {` 下每块
  `#ifndef F2C_SKIP_COMMON_<sym>` / `F2C_ATTR_COMMON char <sym>[size];` / `#endif`（`:1503-1506`）。
- `emit_common_blocks_source`（`:1511`）：每块 `alignas(32) char sym[size] [F2C_ATTR_WEAK];`（`:1555`），
  BLOCK DATA 块加 weak（`:1549`），随后发射 `constructors`（`:1557-1561`）。
- `emit_translation_unit`（`:1854`）顺序：`_LineBuffer`（记 `source_map`）→ 文件头
  （banner + 编译器宏 + 可选 `#define F2C_MIXED_BUILD` + includes，`_emit_translation_header` `:1567`）→
  全局变量定义（`_emit_global_var` `:1618`）→ `extern "C" { 前向声明 + 函数定义 }` →
  PROGRAM 单元（`extern "C" { MAIN__ }` + `__attribute__((weak)) int main(...)` `:1917`）→
  `constructor_functions`。`F2C_MIXED_BUILD` 的判定读 `session_has_program` 与各块内 `func.is_program`
  （`:1594-1599`）。
- `_emit_global_var`（`:1618`）按类型分支：module `is_assumed_shape` 数组 → 描述符；module 延迟字符 →
  字符描述符；module 显式形状数组 → `farrs` 或裸 C 数组；普通数组 → `farrs`/`fixed_arr`（**仅环境变量
  `F2C_FIXED_ARR` 非空时**，`:1752-1770`）/`arr` 构造器，含非标准下界实参（`:1811-1816`）。
- 兼容层：`emit_abi_func_name`（`:1934`）、`emit_abi_fwd_decl`（`:1943`）、`emit_fwd_decl`（`:2005`）、
  `_fmt_fwd_param`（`:1964`，默认值只在 `.h` 前向声明里出现，`:1187-1189` 有说明）。

### 3.6 分发表（与语句节点一一对应）

`_EMIT_STMT_DISPATCH`（`emitter.py:1063-1088`）24 项。反射验证：
`CppStatement` 的 24 个子类与表中 24 项**完全相同，无遗漏、无多余**（本机反射脚本实测）。

### 3.7 缩进 / 格式约定

- 缩进单位是 **4 空格**：`"    " * indent`，全文件一致。
- `CppLabel` 用 `indent - 1`（`:1038`/`:1040`），使标签在 C++ 里顶格。
- 预处理器指令逐个 `lines.append(stmt.text)`，**列 0**（`:1011`）。
- 空行插入点：early_decls 之后（`:1112`）、解引用块之后（`:1120`）、声明块之间等。
- 输出统一 `"\n".join(lines)`。

---

## 4. `transform.py` — CppIR→CppIR 改写清单

全部函数是纯函数或「就地改写传入结构」的显式过程；模块级无可变容器。
逐个列出：

| # | 函数 | 行 | 规则 |
|---|---|---|---|
| 1 | `bind_module_aliases(stmts, bindings)` | 61 | 把 `(module, orig_name)` 的引用改写成局部别名：引用节点清 `module_name`、换 `name`、同步 `safe_name`；并对 **字符串字段**（extents、slice 边界、I/O unit 号）做文本替换，替换源文本取自 `DEFAULT_TARGET.module_symbol`（同一权威）。遍历靠 dataclass 反射 |
| 2 | `constant_fold_string_concat(left,right,op)` | 138 | `op=="//"`（Fortran 拼接）：两个 `CppStringLiteral` → 折叠成一个；否则把字符串字面量包成 `std::string(...)` 并返回 `CppBinaryOp(" + ")`；非拼接返回 `None` |
| 3 | `remove_cpp_var_decls(body, remove_names)` | 177 | 删除名字（lower）在集合里的 `CppVarDecl`（EQUIVALENCE 别名用） |
| 4 | `find_var_decl_insert_pos(body)` | 191 | 返回初始块内最后一个 `CppVarDecl` 之后的位置（遇到首个非声明即停） |
| 5 | `dedup_stmt_by_text(stmts, match_text)` | 207 | 是否已有同名 `CppVarDecl`（结构化，非 repr 子串） |
| 6 | `match_loc_assignment`/`match_malloc_call`/`match_any_assignment`/`match_reinterpret_to_data`/`match_equiv_assignment` | 237/259/270/326/345 | Cray 指针的结构化模式匹配器（不再用正则） |
| 7 | `dedup_cpp_var_decls(body)` | 360 | 去重同名 `CppVarDecl`（保留首个）；递归走 `cpp_stmt_body_attrs`；`CppCompound` 用 seen 的副本（真作用域） |
| 8 | `build_array_static_init_list(cpp_type, pos_vals)` | 395 | 静态数组编译期初始化列表串；未提到的位置补零（CHARACTER 元素补 `f2c::fstring<N>()`）；符号 extent 返回 `None` |
| 9 | `apply_data_inits(body, local_data_inits, is_commontype_fn, static_data_inited)` | 426 | 把 DATA 初值应用到声明：COMMON/数组/引用类型走「声明+赋值」，其余置 `init_expr` + `is_static`；并按「最后一次写入」语义剔除冗余的 `name = literal` 语句（`:473-504`） |
| 10 | `_apply_data_init_to_decl` | 522 | 单项 DATA 应用 |
| 11 | `insert_assign_tracking_var(body, var_name, is_static)` | 554 | 插入 `_f2c_assign_<name>` 声明（跟踪 ASSIGN 目标） |
| 12 | `inject_common_data_into_main` | 583 | 向 main body 注入 COMMON DATA 声明 + 初始化（gfortran/ifort 的「first/last wins」差异在 `build_common_data_prelude` `:616`） |
| 13 | `emit_common_data_decls`/`common_member_decls`/`common_binding_stmt`/`inject_common_prelude` | 640/661/692/715 | 上述注入的子步骤；`common_binding_stmt` 遍历成员列表（保序） |
| 14 | `fixup_cray_pointers(cpp_units, gs, cray_entries)` | 741 | 对每个 TU 的每个函数 body 做 Cray 指针改写 |
| 15 | `fixup_function_body` / `fixup_loc_pointer` / `fixup_malloc_pointer` / `add_set_ptr_after_assignments` / `rewrite_loc_expr` / `replace_pointee_refs_in_body` / `replace_var_ref` / `build_pointee_set_ptr` / `build_scalar_deref_expr` | 750/1040/1153/789/1065/955/981/888/846 | Cray 指针：`p = f2c::loc(t)` → `reinterpret_cast<f2c_i8>(…)`；非标量 pointee 在 malloc/LOC 后插 `.set_ptr(...)`；pointee 引用替换为解引用表达式。读符号表 `gs` 的 `cpp_type`/`dimensions`/`dim_expr`/`is_parameter`/`init_value`（`is_scalar_pointee` `:817`、`resolve_symbolic_dim` `:875`） |
| 16 | `_symbol_is_farrs` / `_symbol_is_descriptor_view` | 1126/1139 | 从符号表判断是否 `farrs` / 描述符视图（`is_assumed_shape`） |
| 17 | `malloc_insert_pos`/`equiv_pointer_pos`/`set_ptr_target_pos`/`pointee_elem_type_name`/`pointee_extents` | 1178/1195/1208/923/938 | set_ptr 插入点计算 |
| 18 | `hoist_write_func_calls(cpp_units)` | 1238 | 单元素、非内建函数调用的 WRITE：把调用提到临时量（`_f2c_wtmp_<n>`）再写，避免运行时嵌套 I/O 深度计数压制内层输出 |
| 19 | `_should_hoist`/`_hoist_write`/`_has_goto_or_label`/`_process_write_hoist_body`/`_walk_write_hoist_children` | 1258/1268/1281/1303/1321 | 上述提升的子步骤；有 goto/label 时把 (临时量声明, WRITE) 包进 `CppCompound` 防止跨跳转（`:1312-1315`）；递归走 `cpp_stmt_body_attrs` |

> `hoist_write_func_calls` 用 `itertools.count()` 生成临时名（`:1242`），是**每次调用新建的局部迭代器**，
> 不是模块级状态。

---

## 5. `analysis.py` — CppIR 上的分析

纯函数，模块级只有只读常量 `_NAMED_EXPRS`（`:117`，9 个引用类）、`_IO_STMTS`（`:121`，8 个 I/O 类）、
`_IDENT_RE`（`:125`，`^[A-Za-z_]\w*`）：

| 函数 | 行 | 职责 |
|---|---|---|
| `body_has_goto_to(stmts, target_label)` | 28 | 递归（经 `cpp_stmt_body_attrs`）判断是否存在跳到 `target_label` 的 `CppGoto` |
| `collect_cpp_var_names(stmts)` | 56 | 收集 CppIR 树里所有被引用变量名：引用类节点的 `name`；I/O 语句的 `unit`/`internal_file`/`iostat_var` 里用正则取**前导标识符**（`:105-109`）。用于 ENTRY lowering 决定 COMMON 绑定范围 |
| `_visit_cpp_value`/`_visit_cpp_expr`/`_visit_cpp_stmt` | 76/89/99 | 递归实现（dataclass 反射） |

注意 `collect_cpp_var_names` 走的是「dataclass 反射 + 引用类 isinstance」，而不是 `cpp_stmt_body_attrs`——
它收集的是**名字**，不是 body。

---

## 6. `validation.py` — 校验什么、是否致命

### 6.1 校验内容

`validate_translation_unit(tu)`（`validation.py:23`）依次运行三项，返回 `Diagnostic` 列表（**不抛异常**）：

| 检查 | 函数 | 行 | 诊断码 | 条件 |
|---|---|---|---|---|
| 标签匹配 | `_validate_labels` | 95 | `V001` | 有 `CppGoto.label` 无对应 `CppLabel.label` |
| 类型非空 | `_validate_types` | 133 | `V002` | `CppFunction.return_type is None` |
| | | | `V003` | `CppParam.type is None` |
| | `_validate_stmt_types` | 155 | `V004` | 任意（递归）`CppVarDecl.type is None` |
| 函数名唯一 | `_validate_function_names` | 171 | `V005` | 同一 TU 内 `func.name` 重复 |

诊断定位：`_loc_of`（`:41`）优先用节点的 `source_loc`，否则用 TU 级 fallback（`_tu_loc` `:63`，
只有文件名）。body 递归用 `_stmt_child_bodies`（`:70`，手写 isinstance 链，见 §1.6 的「两套权威」说明）。

### 6.2 是否致命（用代码验证）

AGENTS.md 说「Validation errors are fatal (not warnings)」。原旧管线（历史参考 `src/passes/lower_to_cppir.py`）与现行 `BoundLoweringPass` 均将 `validate_translation_unit(tu)` 校验失败视为致命错误。代码事实（旧管线对照）：

1. `_validate_and_build_tu` 调用 `validate_translation_unit(tu)`（`lower_to_cppir.py:1746`）。
2. 有诊断时，**每条** `self._dc.emit(d)` 并 `errors.append((source_path, f"IR validation {d.code}: {d.message}"))`
   （`:1748-1750`，注释标 `2.11: errors are fatal, not warnings`）。
3. 这些 `errors` 汇入 `_lower_hir_units` 的返回，写进 `ctx._lower_errors`，且 `PassResult.failure(...)`
   （`:1009-1011`）。
4. `src/steps/step6_transpile.py` 把 `_lower_errors` 并入 `errors`（`:235-236`），据此
   把失败源文件写**只有 .h 没有 .cpp** 的 fallback（`:335-341`），并打印 `[F2C_ERROR] N conversion error(s)`
   到 stderr（`:145`）。`main()` 正常返回（`：exit 0`）。

**结论（代码证实）**：validation 的错误对该翻译单元是**致命**的——该单元不再产出 `.cpp`（转换失败），
且 `PassResult` 为 failure、诊断带码上报。它**不是**进程级 abort（`step6.main()` 不 `sys.exit(非零)`），
而是「该文件转换失败、其余文件继续」的**逐文件致命**。

---

## 7. `blockdata.py` — BLOCK DATA 的 CppIR 表示

纯函数集合，把 BLOCK DATA 的 DATA 条目构造成 CppIR 语句，最终包成一个
`is_constructor=True` 的 `CppFunction`：

| 函数 | 行 | 职责 |
|---|---|---|
| `parse_var_name(var_name)` | 33 | `"skip(1,1)"` → `("skip",[1,1])` |
| `dim_bounds(d)` | 50 | 维度项 → `(lo, hi)`（`[hi]` 形式补 lo=1；非数值退化 `(1,1)`） |
| `element_offset` / `flat_element_offset` | 68/86 | 列主序字节偏移（下标 / 拍平下标） |
| `_complex_part_text` / `_is_numeric_text` | 104/131 | COMPLEX 实虚部文本；识别裸数值 token 与 PARAMETER 引用 |
| `init_value_expr(val, cpp_type_str, is_char, param_values)` | 156 | 一个 DATA 初值 → CppExpression：HOLLERITH → `f2c::hollerith<T>` 或字符串字面量；命名常量/常量表达式 → 经 `resolve_hir_param_expr` **折成值**；COMPLEX → `f2c_c8/c16(re, im)`；标量 → `CppLiteral`；**其余一律 `raise PipelineError`**（`:217`/`:243`/`:261`，拒绝把不可渲染节点 stringify 进生成代码） |
| `build_once_guard_body(init_stmts)` | 266 | 包成 `static bool _f2c_comdata_init=false; if(!…){…}; …=true;` 一次性守卫 |
| `build_blockdata_init_stmts(bd, layouts, flags, param_values)` | 282 | 逐变量生成写语句（`bd_emit_data_init` `:367`）：用 COMMON 布局的成员偏移/维度，逐值算字节偏移，生成 `*(T*)(cb_sym + off) = value;`（`:429-437`） |
| `bd_layout_view` / `bd_var_offsets` | 324/335 | 布局视图与逐变量字节偏移/大小（经 `fortran_scalar_size` 唯一权威） |
| `build_blockdata_constructor(name, init_stmts)` | 307 | 唯一构造构造器 `CppFunction` 的地方（`is_constructor=True`，`:320`） |
| `is_char_ftype` | 441 | 正则 `CHARACTER\*\d+`（**Fortran 类型串判断**，见 §8） |
| `fortran_char_to_cpp` | 446 | Fortran 字符字面量 → C++ 串（去引号、`''`→`'`、转义） |

发射侧对应：`emitter._emit_constructor_body`（`emitter.py:1131`）把它渲染成
`__attribute__((constructor)) static void name()`，且 `emit_common_blocks_source` 可把这些构造器
集中到 `common_blocks.cpp`（`emitter.py:1557`）。

---

## 8. 「CppIR 不含 Fortran 知识」在代码上的体现

### 8.1 反向 import 守卫（存在，且有两条）

**契约**（`pyproject.toml` 的 `[tool.importlinter]`）：

- `name = "cpp_ir must not import hir (no Fortran knowledge in CppIR)"`，`source_modules=["src.cpp_ir"]`，
  `forbidden_modules=["src.hir"]`（`pyproject.toml` 合约段）。
- `name = "cpp_ir must not import passes (emitter is stateless)"`，`forbidden_modules=["src.passes"]`。
- 两条 **transitive** 例外被显式登记：`src.cpp_ir.blockdata -> src.param_expr`、
  `src.cpp_ir.transform -> src.symbol_table`（它们经由共享工具模块间接到达 `src.hir.nodes`）。

**逐函数 import 守卫测试**：`tests/unit/test_layer_imports.py` 用 AST 解析每个文件，排除
`if TYPE_CHECKING:` 的纯类型导入，断言 `cpp_ir/` 不 import `src.passes`；同类规则还覆盖
passes/lowering 互不引用。

**实测的直接导入面**（本机 `grep`）：`src/cpp_ir/*.py` 只从这些 `src.*` 子模块导入——
`src.abi.*`、`src.diagnostics`、`src.intrinsics`、`src.param_expr`、`src.pipeline_utils`、
`src.symbol_table`、`src.type_mapping`、以及包内 `src.cpp_ir.*`。
**没有**任何对 `src.hir` / `src.lowering` / `src.parser` / `src.lexer` / `src.ast_nodes` / `src.passes`
的直接导入。守卫是「层依赖」守卫：它禁止 CppIR **import** HIR/Pass，不禁止 CppIR 携带 Fortran 语义。

### 8.2 但 CppIR 内确实存在 Fortran 知识（诚实的边界说明）

「不含 Fortran 知识」若按字面理解，代码不成立。以下都是 Fortran 语义，且位于 `cpp_ir/` 内：

| 位置 | Fortran 知识 |
|---|---|
| `blockdata.py:441` `is_char_ftype` | 正则判断 Fortran 类型串 `CHARACTER*\d+` |
| `blockdata.py` 全篇 | BLOCK DATA / DATA / COMMON 布局 / EQUIVALENCE 覆盖语义、列主序偏移、Hollerith |
| `blockdata.py:214` | 调用 HIR 常量表达式渲染器 `resolve_hir_param_expr` |
| `blockdata.py:367` `bd_emit_data_init` | COMMENT 提到「DATA 对象自身 Fortran 类型是语义权威（F77 8.4）」 |
| `transform.py:741-1150` | Cray 指针、EQUIVALENCE、COMMON DATA 的改写；读符号表的 `dim_expr`/`is_parameter`/`init_value`/`dimensions` |
| `transform.py:583-733` | COMMON DATA 注入（gfortran/ifort 差异） |
| `cpp_types.py:252` `is_fortran_character_cpp_type` | Fortran CHARACTER（标量/数组） |
| `cpp_types.py:417` `is_zero_fillable_local_element_type` | 对应 gfortran `-finit-local-zero` 的元素类型范围 |

因此准确的表述是：**CppIR 禁止依赖 HIR/Pass 的代码结构（由 import-linter + 单测守卫），
但允许在自身文件里内嵌 Fortran 语义**（BLOCK DATA、Cray 指针、EQUIVALENCE、COMMON、DATA 等）。
这些内嵌点全部通过 `src.param_expr`、`src.symbol_table`、`src.type_mapping` 读取 HIR 事实，
而非直接 import HIR 类型——这正是 pyproject 里两条 transitive 例外存在的代码原因。

---

## 9. 序列化（`nodes.py`）

`CppStatement.to_dict()`（`:106`）/`from_dict()`（`:116`）是 CppIR 的通用序列化：

- `_dataclass_to_dict`（`:679`）：每个 dict 带 `__type__` = 类名，递归处理 list/dict/dataclass；
  非 dataclass 但带 `to_dict` 的对象走其 `to_dict`（`:692`）。docstring 称「循环引用不处理——CppIR 树按构造无环」。
- 三个注册表：`_STMT_REGISTRY`（`:704`）、`_EXPR_REGISTRY`（`:707`）、`_AUX_REGISTRY`（`:710`），
  由 `_register_stmt_subclasses`（`:713`）、`_register_expr_subclasses`（`:723`）、
  `_register_aux_subclasses`（`:733`）惰性填充（`_ensure_registries` `:749`）。
- `_dataclass_from_dict`（`:758`）：按 `__type__` 在三个注册表里找类；找不到则委托
  `cpp_type_from_dict`（`:790`）；再找不到返回普通 dict（`:793`）。

---

## 10. 包门面（`__init__.py`）

`__init__.py`（66 行）**部分再导出**：从 `cpp_types` 导出 6 个类型 + 两个序列化函数
（`CppType`、`CppFundamentalType`、`CppArrayType`、`CppStringType`、`CppPointerType`、`CppNamedType`、
`cpp_type_to_dict`、`cpp_type_from_dict`）；从 `nodes` 导出 20 个类；从 `expressions` 导出 20 个类；
末尾导出 `CppEmitter`（`:66`）。

**未从门面再导出**（必须从子模块直接导入）的类，反射实测：

| 子模块 | 未导出类 |
|---|---|
| `nodes`（36 个中 16 个未导出） | `CppWhile`、`CppContinue`、`CppBreak`、`CppPreprocDirective`、`CppWriteStmt`、`CppReadStmt`、`CppOpenStmt`、`CppCloseStmt`、`CppInquireStmt`、`CppRewindStmt`、`CppBackspaceStmt`、`CppEndfileStmt`、`CppWhereStmt`、`CppElsewhere`、`CppForallStmt`、`CppForallIndex` |
| `expressions`（37 个中 17 个未导出） | `CppNamedBase`、`CppMemberAccess`、`CppMethodCall`、`CppSubstringRef`、`CppSubstringWrite`、`CppSliceRange`、`CppSliceRef`、`CppRowRef`、`CppColRef`、`CppInitializerList`、`CppParenExpr`、`CppDataRef`、`CppAddrOf`、`CppReinterpretCast`、`CppStaticCast`、`CppStringLen`、`CppLambdaExpr` |
| `cpp_types`（8 个中 2 个未导出） | `CppReferenceType`、`CppTemplateType` |

仓库内消费方普遍直接从 `src.cpp_ir.nodes` / `src.cpp_ir.expressions` / `src.cpp_ir.cpp_types` 导入
（§8.1 的 grep 佐证）。

---

## 11. 关键不变量与陷阱（全部代码可证）

1. **一个 Fortran 构造 → 一个 CppIR 构造**；CppIR 不做跨节点优化（跨节点改写集中在 `transform.py`，
   由 pass 调度）。
2. **C++ 语法决策只在 emitter**——`cpp_types.py` 里 `CppReferenceType` 的 `&`、`CppPointerType` 的 `*`
   都由 `abi/types.py` 拼；`expressions.py` 的 `CppArrayRef.render` 只在 `elem_form==OP_CALL` 时用 `()`，
   否则 `[]`。表达式节点的 `render()` 是唯一例外（内嵌在表达式类上）。
3. **节点字段名是契约**：`CppArrayType`/`CppStringType` **没有** `.name` 属性，
   故所有「是否 void」判断走 `is_void_cpp_type`（`cpp_types.py:22`），不能直接 `t.name`。
4. **`CppVarDecl.init`/`CppReturn.value` 构造后即被清空**（`__post_init__`），
   读初值必须读 `init_expr`/`value_expr`；读 `init`/`value` 得到 `None`/`""`。
5. **未命中分发即抛**：`_emit_statement`（`:987`）对未知 `CppStatement` 抛 `PipelineError`；
   `_emit_scalar_var_decl` 等无静默回退。
6. **两套 body 权威并存**（§1.6）：`nodes.cpp_stmt_body_attrs` 与 `validation._stmt_child_bodies`，
   代码上是两份手写实现，新增容器类需同时更新（测试 `test_cpp_stmt_body_attrs.py` 反射检查第一份）。
7. **`type_to_string` 只读部分字段**（§2.2）：数组的真实形态由 emitter 声明分支决定。
8. **validation 逐文件致命**（§6.2）：不产出 `.cpp`、诊断带 `V001`–`V005`，但进程不 abort。
9. **emitter 无模块级可变状态**（§3.1）；`nodes.py` 有惰性注册表（memo）。

---

## 12. 未证实 / 待确认

- `CppFundamentalType.name` 里 `{w}` 占位「由 `src/abi/names` 拼写」——**注释云云，代码未证实**；
  本文只确认 `__post_init__` 的替换逻辑（`cpp_types.py:179-181`）。
- `CppArrayType` docstring 里「语料实测 10750 次调用、从未空 extents」这一**计数**——**注释云云，代码未证实**。
- `validation._stmt_child_bodies` 与 `nodes.cpp_stmt_body_attrs` 谁才是「SINGLE authority」——
  两份 docstring 互相矛盾（`nodes.py:601`、`validation.py:73`）；代码上是两份独立实现。以代码为准。
- `_BODY_ATTRS_BY_CLASS` 是否覆盖所有会被遍历的结构，由测试反射保证，本文未穷举验证测试内容。
- `BlockDataGenPass` / `LowerToCppIRPass` 等调度方在 `src/passes/`（不在本文范围），
  本文只在 §6.2 引用了 `lower_to_cppir.py` 的校验汇流点以回答「是否致命」。
