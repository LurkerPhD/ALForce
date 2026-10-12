# TDD 修复审计台账

**用途**：每轮 tdd 修复合入后，审计该轮 fix + 其 gap/变体测试，把发现的问题追加到这里。
tdd 整体跑完后，**按本台账逐条生成红测试**（`gap_*` 复现案例，走正常 gap 验证）。

**审计轴（每条必查，缺一即记为发现）**
1. **落点是否权威结构** —— 源码语法→lexer/parser；声明/类型语义→HIR；Fortran→CppIR→lowering；C++ 语法→emitter；运行期→runtime 头；名字/类型真源→intrinsics.py/type_mapping.py/符号表。
2. **根因是否修完整** —— 生产端与消费端是否都改？同一事实有几条派生路径（是否只改了一条）？
3. **是否引入 sidecar / 平行路线**（AGENTS 规则 #8）—— 重建符号表/HIR 已能回答的事实。
4. **是否代理形态** —— ① C++ 运行期名当键 ② `.render()` 输出判等 ③ ABI 前缀硬匹配 ④ 裸运行期类型名。另：`#nosec`、按具体变量名/文件名特判（§8）。
5. **测试是否真能击穿代理修法**（鉴别力）—— 且是否覆盖该缺陷的**真实形态**（单文件测试盖不到跨文件缺陷）。

来源标注：**✓** = 监督者已独立复核；**audit** = 子代理只读审计结论（未复跑）。

---

## run#1 — 016-json-fortran（2026-10-08 17:55 → 进行中）

被审提交：`321efa14` `6e33b717` `45517e39` `bdc6cc11` `dda7323b` `28835f63` `181e2763` `b01f04c3`（8 个 fix）+ 其 gap/变体。

### 正面（也记，作为后续轮次的基线）
- 8 个 fix 的**落点全部在权威结构**上；`45517e39` **删掉 34 行代理**（自建 `type_cache` name→type sidecar + `default_implicit_type_name` 兜底），`6e33b717` 删掉闭合表 `_OP_TO_INTERFACE`，`181e2763` 删掉一个 child→host 名字映射。✓
- 无 `#nosec`、无 §8 式按名特判、无四类代理形态。audit
- 全量回归：6863→6896 PASS，**零 DIFF/FAIL**（未引入回归）。✓

### A. 根因修不完整（生产端/派生路径）
- **A1 [高]** `src/passes/module_use_pass.py:628,636`（跨文件分支）构造 `ext_var_entries[vname]` 时**漏写 `"declared"`**，而同 TU 分支 `:674-681` 写了；消费端 `_record_external_module_imports:747` 读 `entry.get("declared") or orig` → 回退到**可访问名** → 发 `F2C_ABI_MODULE(owner, <可访问名>)`，一个无人定义的符号。触发形态：`m1: integer v` / `m2: use m1, only: w=>v` / 另一文件 `use m2; w=5`。**三 gap 测试皆单文件，走同 TU 分支，永盖不到。** ✓（读代码核实两分支形状）
- **A2 [中]** `src/passes/module_use_pass.py:922-927`（native 侧 `_collect_external_module_vars`）插入键用目标**可访问名**却从不调 `_use_local_name`、也无 `declared` → "一个模块的 export set"存在**两份实现**，转换侧已改、native 侧未改，同一源两个答案。audit
- **A3 [中高]** `src/passes/ast_to_hir.py:306-309` + `:774`：回退路径 `_branch_scope_of` 读 `self._current_file_id`，而该字段 `:311` 才赋值 → 拿到**上一个文件**的 id（首文件为空串）→ `flags_for_file` 取到别文件的 defines/include_dirs。且 `src/passes/module_use_pass.py:1597-1604` 的回退跑在**新建的 `sub` PassContext** 上（`file_flags` 从未填充）→ **`defines` 恒为空**，答案取自 gfortran 默认宏态而非构建的 `-D`；对 016 侥幸同值，对定义 `INT8/REAL32` 的构建会保留**错支**——即本修复在转换路径消灭的那类缺陷在该路径仍在。audit
- **A4 [低-中]** `src/hir/type_identity.py:196-205` `_PROCEDURE_IDENTITY` 对裸 `void` 的归一建立在一句**与实现不符**的前提上（注释称"类型 pass 对 void 返回 None"，实际 `expr_type_resolution.py:1230` 返回 `CppFundamentalType("void",0)`）→ 任何 void 值表达式都归为 PROCEDURE，过宽。audit

### B. 测试鉴别力失效 / 盖不到
- **B1 [更正：高→中｜案例"名不副实/过定义"，但**可修**]** `tests/e2e_multi/gap_absent_module_derived_type_member/`（base）。**先前判"修不绿、违反 §10 第 4 条"是错的**——11:33 它**已 PASS**（见下方 run#1·第4轮）。真实情况：它确实**过定义**（同时踩 ①缺席模块成员访问 ②`class(t)` 多态描述符 ABI ③缺席 kind），且**其名字命名的根因（缺席模块）不是阻塞它的那个**——实际阻塞的是②（多态描述符 ABI）。代价可测：修复者被名字误导，**3 次 attempt / ~3 小时**（08:49→11:33）才定位到真因。**教训**：gap 案例应**单一机制**，名字须对应真因；否则把定位成本转嫁给修复者。
- **B2 [中]** `tests/e2e_single/gap_defined_operator_dotted_name_variant.f90:15-16,49,68`：`join_i(a,b)=a*100+b` 对第二操作数**线性** → `join_i(a,b)+c ≡ join_i(a,b+c)`。两读法都打印 **105**；注释声称的"105 与 302"在本文件不可复现。**"忽略优先级"的代理修法照样通过** ⇒ `_DEFINED_OP_PREC=1`（R1022 最松绑定）**零测试覆盖**。✓（代数验算 `join(1,2+3)=105=join(1,2)+3`）建议形状：`a + b .join. c`。
- **B3 [中]** A1 的**真实形态是跨文件**，而 `gap_module_use_rename_*` 三个测试**全是单文件** → 该形态无任何测试。audit
- **B4 [中]** `src/hir/call_args.py:112-132` `call_actual_dummies` 只做**位置关联**，完全忽略 `call.keyword_args`，也没复用既有权威 `keyword_args.associate_actuals`（该模块 docstring 自述要处理 `dummy=value`）。变体自述"keyword 顺序与 dummy 一致" → 该洞**未被任何测试钉住**。audit
- **B5 [中]** `src/hir/call_args.py:94` `binding_dummy_lists` 遍历**所有** struct 的 binding 表、丢掉对象自身派生类型（既有权威 `select_generic_target` 文档写明只吃"THAT struct's own binding table"）→ 同名成员出现在两个类型上时,**别的类型**的哑元成证据。变体未覆盖。audit

### C. 架构 / 契约
- **C1 [中]** pass 顺序违规：`operator_overload_resolve`（`pipeline_def.py:134`，第 24 位）**早于** `GenericInterfaceResolve`(26)/`ExprTypeResolution`(28)，却向类型 pass 索取答案（自建 `ExprTypeResolutionPass()` 提前 `prepare`）。后果：(a) 泛型接口调用作操作数时被类型权威答成 `None` →"定义算子 + 泛型调用操作数"恒 H008；(b) 24 位定下的 `cpp_type` 被 26/28 继承不可修正；(c) `requires` 未声明经另一模块读到的 `struct_defs/callee_signatures/module_rename_map/external_struct_defs` — **依赖契约测试扫不到跨 pass 调用**。audit
- **C2 [中]** `src/passes/expr_type_resolution.py:780-784`：`any(p.lower() != expr.name.lower() for p in iface)` 用**名字形状**推断"是不是命名泛型"，权威应是接口块**形态**。反例：`interface foo; module procedure foo; end interface`（泛型与唯一具体同名，合法）被误当普通可调用体返回 INTEGER。audit
- **C3 [中]** `src/passes/expr_type_resolution.py:326-344`：`found`/`declared` 被施加到 `_units_in(hu)` 的**每个后代** → 宿主的一次过程实参调用会撤掉 CONTAINS 子/孙单元里**同名隐式局部**（`bucket` 属于后代、`declared` 却是宿主的）。audit

### D. 潜伏 / 低
- **D1 [低]** `src/hir/branch_scope.py:131-154`：事实语义是"该行**产出了内容**"而非"构建编译该行"，故**每个 `#if/#elif/#else/#endif` 行都是 `compiled=False`**（实证：json_kinds 94-104 整组不在集合内）。当前无消费者按 `compiled` 剪枝（全 src grep 确认）；将来若有人剪枝，会连指令行一起删（`#if` 失衡、删掉 LAPACK 的 `#if defined(_OPENMP)` 区）。audit
- **D2 [低]** `branch_scope` 是每文件**第二个**预处理器子进程（`gfortran -E`），与 `_active_macros` 的 `-dM` 并列；驱动**写死 gfortran**（`branch_scope.py:102,118`）而 `_active_macros` 用 flags 里的驱动。一次构建两个模型。audit
- **D3 [低]** `src/passes/module_use_pass.py:535-536` `... or external_module_vars.get(m) or None`：全私有成员的转换模块 export set 为 `{}` → `or` 继续下滑到 `None` → ONLY 列表重新成权威、导入私有名（旧代码非空 `mod_vars` 过滤不会）。仅非法程序可触发。audit
- **D4 [低]** `_use_imported_names` only 分支现只要求 `stmt.only_flag`（`module_use_pass.py:2145`），旧要求 `only_flag and rename_pairs`；`only_flag=True` 且 `rename_pairs` 空时导入 0 名。当前不可达（parser 把裸名记成恒等对）。audit
- **D5 [低]** `src/abi/call_lowering.py:276`（`_wrap_external_func` 直呼 `module_symbol`）vs `:331`（`wrap_proc_pointer_target` 走 `declared_symbol`，含 BIND(C) 优先）：同一决定两个入口，BIND(C) 模块过程两者会分歧。audit
- **D6 [低]** `src/lexer/lexer.py:112-136` `_is_delimited_operator_name` 的 `pre=="(" and post==")"` 分支：固定格式下空白无义时 `r .a. b`（=`r.a.b`）会被读成算子。需编译器探针。audit
- **D7 [低]** `src/symbol_table.py:244-245`：查询名就是当前单元时不再回退 host 记录（`or` 语义变了）；`set_host` 用**宿主** file_id 建键（`:223`）而子作用域用**子**的 file_id，两者仅因"同一文件"才相等。audit

### E. 流程
- **E1 [低]** `bdc6cc11` **混装**两个 stem（`gap_module_use_rename_unresolved` + `gap_defined_operator_dotted_type_bound`）的 src 修复 + 一个变体测试同提交；后者**无以其命名的 fix 提交**。违反 one-commit-one-layer。audit
- **E2 [低]** `e99b82a1`（gap 提交）夹带 `tests/unit/test_branch_scope.py` + `tests/codegen_check/*.f90`，超出 EDD 规定的 `tests/gap_{stem}*` 范围。audit
- **E3 [更正：中→已消解·但代价真实]** 先前判"潜在无限循环"。实际：11:33 该条目**第 3 次 attempt PASS**，循环**不是无限**、是**每轮 30–60 分钟的慢循环**（08:49→11:33 共 ~3 小时）。流程行为正确：`need_help` → 保住 src/ 修复（`619e187a`）→ `repair-test-case` 修接线 → 验证仍红（对，gap 就该红）→ 重开 → 第 3 轮修成。**但根因是 B1 的"名不副实"**：案例名指向缺席模块，真因是多态描述符，修复者被误导 3 轮。**处置方向**（同 B1）：单一机制案例 + 名字对应真因；过定义案例入树前拆分。

### 未复测的声明（不当作已证）
- 各 gap/variant 的"4 配置 PASS"：本轮只读，未独立复跑（`tests/cache/*` 有参考输出 ≠ f2c 侧 PASS）。
- C1/D6/A4 的真实爆炸半径需一次语料级运行界定。

---

## 后续轮次

（每轮 tdd 修复合入后追加：`run#N — <stem> — <日期>`，按上面 A–E 分类。）

### run#1 · 第4轮（`gap_absent_module_derived_type_member`，11:33 PASS，3 次 attempt / ~3h）

**正面（本轮质量高，值得记为后续基线）**
- **根因落在权威层**：`src/parser/parser.py` 把 `CLASS(name)` 直接归一成 `TYPE(name)`，**丢掉了多态**（而 ABI 需要它）。修复改的是那条归一规则本身。✓（读 report）
- **识别并主动规避代理修法**：report 自述"只键『哑元是 `class(t)`』是**代理**：对 base 成立、对转换后的同伴失败"。这正是审计轴④要防的形态，修复者自己写明了。✓
- **用反汇编实证 ABI**：gfortran `-S`（`leaq x; movq rax,(rbp-16)`）与 ifort 均显示**同序两字 `{data, type_info}`**；实测传对象地址 = 错值 SIGSEGV。✓
- **复查并关闭一个回归**：`619e187a`（10:12 那次保住 src/ 的提交）曾致**4 配置全 CPP_BUILD_FAIL**，本轮修复后 8/8 PASS。✓
- **把过定义拆成单一机制**：新建 `tests/e2e_multi/gap_absent_module_class_descriptor/`（专测描述符 ABI）+ `tests/e2e_multi/gap_absent_module_derived_type_member_variant/`。**这正是 B1/E3 的处置方向，修复者自己做了。** ✓

**本轮新增条目**
- **F1 [中]｜过定义案例把定位成本转嫁给修复者** —— base 案例名指向"缺席模块"，真因是"多态描述符 ABI"。代价可测：**3 轮 / ~3 小时**。案例应单一机制、名字对应真因。（= B1/E3 的合并结论，写在此处作为本轮唯一教训。）
- **F2 [待审]** 本轮 fix 有 **19 文件 404 行**（新运行期头 `src/runtime/f2c_class_desc.h`、`src/abi/arg_classes.py`、`src/hir/call_args.py`、`src/hir/call_counts.py`）——**下一个审计周期逐文件审其落点与是否引入平行路线**（尤其 `call_counts.py` 是否为新的 `call_args.py` 平行物）。**未审**。

**第4轮审计结果（子代理只读，`f3601e6e`）**
- **正面**：权威落点正确 —— CLASS/TYPE 的差别是**源语法事实**（F2018 R702），由 `parser.py:3337,3370` 记在**声明**上（`is_polymorphic`），ABI 判定在 `hir/call_args.py:95-114` 一处，分类器与 lowering 共用同一谓词（非下游补偿）。ABI 接线经 `abi/names.py:216` 的 `class_descriptor_make_fn_name()`，**无硬编码 `f2c::*` 字符串**；类名登记进 `abi/arg_classes.py` 且由 `tests/unit/test_abi_class_authority.py` 双向断言。无 `#nosec`、无 §8 按名特判。
- **判别变体有效** ✓：`gap_absent_module_class_descriptor/` 同文件内含**被转换**（`dtm_conv.f90`，多态∧已转换 → 必须*不*用描述符）与**未转换**（`dtm_native.f90`，多态∧原生 → 必须用）两半，钉住合取；与 base（原生非多态）合起来把"只键 class(t)"/"只键 external_module"两种代理都堵死。
- **F2 → 已审，结论：无平行路线**。`call_counts.py`（槽位普查，定 fallback arity）与 `call_args.py`（实参↔哑元关联）**职责不重叠**；`param_expr.py` 与二者无重叠。
- **新增缺陷**：
  - **D1 [中｜代理形态②④，已核实 ✓]** `src/param_expr.py:643-646`：默认-kind 字面量时**从 `target_cpp_type.name`（C++ 渲染名）正则刮尾数**当 kind。注释"trailing digit IS that default"是**假前提**（那是*声明*的宽度，非*字面量*的默认）。反例 `integer,parameter::sp=kind(1.0)`（LAPACK 原样写法）：REAL8 开 INT8 关时应 8、此处给 4，经 `kind_resolution.py:300-315` 变原生模块 kind 数 → **ABI 后果**。现有测试看不到（harness 仅在 int8 时附 REAL8，默认宽总同步）。
  - **D2 [中]** 同一事实"调用打到哪个过程"**三处拼写**：新共享版 `passes/hir_utils.py:226-241 reached_call_name`、`hir/call_counts.py:52-59` 内联同形、既有 `hir/bindings.py:51-60 bound_target`。共享版放在 **passes** 层，hir 层只好私有复制——**权威按层放反了**（应与 bindings 同层供两边 import）。
  - **D3 [低]** `passes/forward_decls.py:351-353` `tset.add(_cn)` 无空值保护（兄弟处 `hir_utils.py:262-267` 有 `if _bound:`）。
  - **D4 [低]** `lowering/expr_hir.py:3657-3663` 直呼 `class_descriptor_arg`，**绕开** `wrap_call_arg`/`require_arg_abi` 校验；ABI 类决策谓词 `hir/call_args.py:95-114` 位于 **hir** 层（该层出现 ABI 类名串）。
  - **D5 [低]** `hir/call_counts.py:79-90` 成员访问形式只写 totals/visibles、从不写 hiddens（`HirCall` 分支两者都写），角色枚举不对称。
  - **D6 [低｜流程]** `f3601e6e` 一个 `fix:` **捆两个独立机制**（class 描述符 ABI + 原生模块 PARAMETER 的 kind 折叠），message 仅 subject、未提任一机制。
- **局限（疑点）**：多态哑元的 **rank / ALLOCATABLE 轴未覆盖** —— `dummy_uses_class_descriptor` 只问 `is_polymorphic`，不问成分形状，故 `class(t), dimension(:)` / `class(t), allocatable` 哑元会被套**标量** `class_desc`（错误 ABI 形态）；语料中是否出现未查。描述符布局 `{data,type_info}` 仅由 `f2c_class_desc.h` 注释（反汇编）背书，本轮未复验。

### run#1 · 第5轮（`gap_generic_binding_absent_module_type`，12:46，`41a33902`）

- **正面**：1 文件 43 行，落在**权威**（`module_use_pass` 的回退派生链补全）。原链缺 `SymbolCollectorPass`（→ `global_symbols` 空 → 哑元全跌落 IMPLICIT 首字母定型）与 `ParamTypeResolutionPass`（→ 哑元不进 `callee_signatures`）。修复把链补成**依赖有序的流水线前缀**，且注释写明每环 `produces` 是下一环 `requires`——非任意子集。无代理形态、无新 sidecar。
- **测试好**：多文件案例 + `README.md` + **两个变体**（`_variant`、`_splitdim_variant`，后者正对"F77 `dimension a(4)` 哑元按首字母误定型"这个代理）。**单一机制、名字对应真因**——正是第4轮 F1 教训的正确形态。
- **A3 升级（中高→高·已是活的）**：本轮修复的目标路径**就是** A3 指的那个回退派生（`_derive_native_modules` 的 `sub` PassContext）。修复注释还自承"sub-context 没有 ImplicitResolverPass，`implicit_types` 合法为空"。⇒ **该回退路径是活跃使用的、不是死代码**，因此 A3（`ast_to_hir` 回退读未赋值的 `_current_file_id` + `sub.file_flags` 从未填充 → `defines` 恒空 → 取 gfortran 默认宏态而非构建的 `-D`）是**活缺陷**，会在任何"改宏就改分支"的构建上复现。见 A3 行。

### run#1 · 第6轮（`gap_type_bound_call_on_reexported_type`，13:16 PASS，`d8f5d48e`）

- **正面（#8 的正面样板）**：新增 `src/hir/bindings.py::binding_target_names(sdef)` 作为"一个类型的绑定可达哪些过程"的**单一权威**，docstring 明引 AGENTS §8：「any consumer that must know which procedures a type brings with it asks HERE rather than folding `CppStructBinding.target`/`.generics` its own way」。修复本体：派生类型经 USE 关联时**随其绑定的过程一起走**（F2018 12.5.1，绑定是类型自身的访问路径）——facade 只再导出类型名时，类型体走了、callee 签名没走 → `select_generic_target` 无法定位 → H008。
- **门控严谨**：按"该 USE 是否真的导入这个类型"（`_use_imports_name`）设门，**不是**按目标模块的整个过程集；且每个名字只在目标自身导出集带到的范围内传播——**不过度导入**。无代理形态、无新 sidecar。
- **与 A1 的关系**：本轮修的是**类型侧**再导出（绑定过程随类型走）；**A1 是变量侧**（跨文件分支漏写 `declared`）。**不同事实，A1 仍在。**

### run#1 · 第7轮（`gap_generic_array_constructor_actual`，14:18 PASS，`63040f9b`）

- **正面（收敛到位，非并行）**：新增 `src/hir/type_identity.py::array_value_cpp_type` 作"数组构造器/隐含 DO 的类型是**数组**（元素类型的数组），而非元素类型"的**单一权威**（F2018 R769/R771），docstring 明写"消费者问一次、别各自重推"。**旧路径被真删除**：`expr_type_resolution._first_element_type`（返回元素类型——历史 bug 本身）已删，两处调用改委托新权威；`type_identity.py:205` 复用之。**未留下第二条路径。**
- 递归处理 ac-value 的秩（`ac-implied-do` 贡献 rank 0，嵌套构造器贡献 rank 1，C7110）——该细节正确。无代理形态、无新 sidecar。
- **正面（第6轮 F1 教训已内化）**：测试为多文件 + README + **判别变体**，单一机制。
- **里程碑**：转换 8→**6** F2C_FAIL（`jf_test_15/17/19` 收账）。

### run#1 · 第8轮（`gap_rename_alias_kind_selector`，进行中；已 2 次 attempt）

**案例现状（独立复现 ✓）**：base 案例 `tests/e2e_single/gap_rename_alias_kind_selector.F90:57,63`
同时写 `public :: json_ik, core` 与 `type, public :: core` —— 同一 access-id `core` 被指定两次，
**违反 F2018 C861**。gfortran `-std=legacy` 与 `-std=f2018 -pedantic-errors` 均 rc=0 收下；
**真 ifort 2021.4.0 `-std18` 拒绝**：
```
gap_rename_alias_kind_selector.F90(63): error #6251: This symbol has multiple PUBLIC
  statement/attribute declarations which is not allowed.   [CORE]
```
⇒ 该案例在 ifort 的 2 个配置上 **FORTRAN_BUILD_FAIL 是测试源自身的缺陷，与 alforce 无关**。

**本轮修复本身是好的（正面）**：`conclusion: fixed`，根因落在权威——KIND 选择子的别名解引用
接进了 `src/hir/const_expr.py::eval_kind_constant`（kind/len 常量求值的唯一权威）与
`ctx.module_rename_map`（ModuleUsePass 产出的别名表），且**别名只作用于引用方写下的那个名字**
（递归进符号自身 init_value 时不传 renames）——这条语义正确，两个判别变体（int64 / scoped）都建齐。
无代理形态、无 sidecar。

**G1 [高｜流程]｜"src 修对了但案例自身过不了" 被路由成盲重试，无 per-entry 上限**
- **机制（已核实 ✓）**：`check_report_contract`（`tdd_mods.py:212+`）对 `conclusion == need_help`
  有一条完整的自动逃生通道——派发 `repair-test-case` skill 去只修测试基建。**但这条通道只认
  fixer 自报的 conclusion。** 本轮 fixer 正确修了 src/ 且发现了测试基建缺陷，却按"我改了 src/"
  报了 `fixed`（根因正文里确实写了 C861），于是流程落不到 need_help 分支 → `verify_regression`
  → ifort 2 配置 FORTRAN_BUILD_FAIL → `_retry_reopen` → RETRY → 重开同一 entry → 再来一轮 agent。
- **无上限（已核实 ✓）**：`tdd_flow` docstring 自述 "nothing is ever skipped for exhausting
  attempts"；`tdd_loop.py --max-iterations` 默认 **100**（且 `_run_tdd` 不传该参数，`fix.py:75-78`
  只传 `--agent`）；`_run_loop` 预算耗尽时**优雅返回 NEXT**（`mod.py:169-176`）而非 ABORT，
  于是 tdd_loop rc=0 → `et_verify_tdd` 见 entry 未 done → `fix_outcome='retry'` → 外层
  `fix_flow` 整体重来 → `et_ctx_prepare` 递增 `fix_attempts`，**上限 100**（`config.json`
  把默认 2 覆盖成 100）。⇒ 两层各 100，且每轮 tdd agent ≈27 分钟（本轮实测 14:50→15:17）。
- **判据**：合法 gap 案例的全部准入标准里，"Fortran 版本编译运行正确"必须**在全部要求配置上**成立；
  但准入闸 `verify_test_passes_fortran`（`verify.py:109`）只要求**任一**编译器产出参考二进制，
  而验收闸 `verify_regression`（`verify.py:~137`）要求**全部非黑名单配置** PASS——**准入判据严格
  弱于验收判据**，于是"gfortran 过、ifort 不过"的案例必被准入、必过不了验收、必被盲重试。
  `verify.py:155` 的注释自己就把这个死循环命名为 "the sizeRev death loop"。
- **处置方向**（待功能窗口，不在本 run 内动手）：① fixer 的报生契约要能表达"src 修对 + 案例基建坏"
  （现在只有 need_help 一个值承载，但 need_help 的语义被"src 没修"占据，fixer 不敢选）；
  ② `verify_regression` 把某配置判为 **FORTRAN_BUILD_FAIL**（即参考 Fortran 该配置编译不过）
  时，应视作**案例缺陷信号**去走 repair-test-case，而不是 `_retry_reopen` 盲重试；
  ③ 准入闸应与验收闸同口径（全部要求配置）。**① 与 ② 任一即可打破本循环。**

**已知测试基建缺陷（沿用第4轮 F1 教训，同一形态）**：案例名 "rename alias kind selector" 对
**别名解引用**机制是准的（比 F1 好），但它**额外**带了一个 F2018 C861 违规——单一机制案例
又在案例内部混入了第二个缺陷。这使一个"src 已修对"的条目在 4 配置验收上永久红。

**G1 结局（15:48 落定，实际行为已核实 ✓）**：循环**自愈**，代价是 1 个浪费的轮次。
- 第 1 次 attempt（14:50→15:17，27 min）：fixer 报 `fixed`（正确修了 src/，也在根因正文里写了 C861）→
  `check_report_contract` 不派发 repair → `verify_regression` 2 配置 FORTRAN_BUILD_FAIL → `_retry_reopen` → RETRY。
- 第 2 次 attempt（15:17→15:48，31 min）：fixer 改报 **`need_help`** → 走 B 路（`tdd_mods.py:246+`）：
  `need_help but src/ has real edits — committing src/ to preserve the fix` → 提交 `6b94bf5e`
  （`src/hir/const_expr.py` +105、`src/lowering/expr_hir.py`、`src/passes/expr_type_resolution.py`，含两变体）
  → 派发 `repair-test-case` 修 base 案例的 C861。
- **结论校正**：G1 **不是**"烧 100 次"的死循环，而是**"首次 attempt 必浪费一轮"** 的确定性缺陷——
  逃生通道真实存在且有效，但它**只认 fixer 自报的 conclusion**，而"src 修对了 + 案例基建坏"这个组合
  在报告契约里没有自己的取值（`need_help` 的语义被"src 没修"占据）。修法不变（见 G1 处置方向 ②：
  让 `verify_regression` 把 **FORTRAN_BUILD_FAIL** 认作案例缺陷信号），但严重度从"高"降为**中**：
  成本可测 = 每遇一次这类案例多花一轮（~30 min），不是无限。若某 fixer 始终报 `fixed`，
  上限 = 熔断（tdd 100 迭代 / edd 100 attempts）。

**G1 闭环确认（15:50，✓ 独立核对）**：repair-test-case 用 **142 秒** 修好基建，提交
`931187d8 test: gap_rename_alias_kind_selector — test-infra fix`，**只改一行**
（`type, public :: core` → `type :: core`；`public :: json_ik, core` 已导出该名）。
提交信息明写 C861 与"复现意图不变（pre-fix src/ 上仍 H008）"——**修基建不弱化案例的正面样板**。
随后验证 `4 tests: 4 PASS`，`gap_rename_alias_kind_selector PASSES on all relevant configs`。
**全案代价**：2 次 fixer attempt（27+31 min）+ 1 次 repair（142s）≈ **62 分钟**，
其中**首次 attempt 的 27 分钟是 G1 缺陷造成的纯浪费**（fixer 报 `fixed` 时流程不派 repair）。

### run#1 · 第9轮（`jf_test_34` → 新 gap `gap_generic_function_keyword_actual`，16:04 提取，修复进行中）

**正面（提取质量高）**：新案例 `tests/e2e_single/gap_generic_function_keyword_actual.f90`（`71d074ee`）
单一机制、名字对应真因，且**自设判别轴**：两个具体过程的哑元**同名不同型**（`i, r`），
调用点 `kv(r = 2.0, i = 7)` **逆序**书写——位置比对会选错具体、逆序/排序实参也错。
正确值 72。

**与台账 B4 的关系（已厘清 ✓）**：两者**不同层、互补**，非重复。
- 本轮 gap：**函数引用**（表达式级调用）的 keyword 名 **parser 根本没捕获**——
  `_parse_paren_call_or_ref`（`src/parser/_expr_mixin.py`）建 `FunctionCall(name, args)` 无 keyword 通道，
  AST 节点（`src/ast_nodes.py:809`）也没这个字段；keyword 名于是被读成 `BinaryOp("=")` 的一部分，
  只剩一个实参 → `GenericInterfaceResolvePass._get_arg_types` 无法定型 → H008。
- **B4**：**CALL 语句**的 keyword 已被 parser 记进 `Call.keyword_args`（`parse_call`），
  但消费端 `src/hir/call_args.py:112-132 call_actual_dummies` 只做位置关联、忽略它。
**B4 仍在**（未被本轮的 parser 侧修复覆盖）。

**另一条独立实测（本案例注释自述，未复核）**：单具体时 keyword 名不丢但**顺序丢**——
`r = add(b = 2, a = 1)` 对普通模块函数 `add(a, b)` 生成 `add(2, 1)` = **静默错答**而非门失败。
语料同形（`json_core` 泛型只含一个具体 `initialize_json_core`）。

### run#1 · 第9轮（`gap_generic_function_keyword_actual`，17:40 PASS；fixer 起 16:04，~96 min；提交待落）

**正面（截至目前质量最高的一轮，记为基线）**
- **权威落点正确**：关键字关联的权威是**源码语法**（parser）。新增 `_expr_mixin._try_consume_keyword_arg`，
  与 `parse_call` **同一判据**（NAME 紧跟裸 `=`）；关联以 `(name_lower, actual_index)` 挂在
  AST `FunctionCall.keyword_args` → HIR `HirFunctionCall.keyword_args`（type-bound 表达式另经
  `HirMemberAccess.keyword_args`）。**消费端复用既有权威** `src/hir/keyword_args.associate_actuals`
  （现被 5 处调用：`hir/bindings.py:300`、`lowering/call_hir.py:643`、`passes/call_abi_classifier.py:298`、
  `passes/generic_interface_resolve.py:409`）——**未新建 sidecar**（AGENTS §8）。
- **删除平行路径**：diff 里删掉 **6 处** `op=="=" && left is HirVariable` 的**重复形状判据**
  （此前四处各写一份的关键字推断）。✓
- **主动拒绝代理 + 自建杀招**（审计轴④⑤的理想形态）：报告明写"把 `BinaryOp("=")` 当关键字并沿用
  位置匹配器，本算例仍通过（`kv_int_real(7,2.0)=72 == kv_real_int(2.0,7)=72`，**两值对称**）——
  这正是明显的代理修法"，故新增 `gap_generic_function_keyword_actual_variant.f90`，内含**三条杀招**：
  ① 逆序非对称 `kv(r=2.0, i=3)`；② 位置+关键字混合 `kv(5, r=1.0)`；③ **type-bound 表达式** `o%add(b=2,a=1)`。✓
- **回归闭环**：暴露老算例 `gap_local_derived_type_parameter_variant`（DIFF）后，用 git 历史判定
  "不是新改破坏老行为，而是老算例此前依赖被淘汰的形状推断"，在该算例语义框架内闭环（把关联接入
  常量折叠路径）。✓
- **code-review 后补修 5 条**（A–E），均为本次改动引入/平行的**关联丢失路径**，含"重排读未解析
  `expr.name` 拿错签名→改用 `resolve_rename` 后原名"、"中洞 placeholder 发裸 `nullptr`"、
  "struct ctor 被应用两次关联"、"call_abi_classifier 按实参位置取声明形参→改按 DUMMY 位置"。
  每条附最小复现。✓

**新增条目**
- **D-a [低｜措辞]** 报告称四处形状判据"**全部删除**"，但 `op=="="` 判据在 **3 处存活**
  （`hir/validation.py:242` 遍历跳过 `=` 左侧；`lowering/expr_hir.py:2591` 取 RHS；
  `passes/expr_type_resolution.py:813 _binary_type` 给关键字实参定型）。经读码：三者均为**不同用途**，
  非漏删。但措辞会让后来者以为"关键字形状推断已绝迹"——**不精确**。
- **D-b [中｜残余平行路径]** 报告自列"**不修**"项②：**内建函数**的关键字实参**仍按源序发出**
  （`index(substring=..., string=...)`），支撑它的是 `_binary_type` 的 `op=="="` 形状判据。
  ⇒ 关键字关联存在**第二条路径**（内建用形状、用户过程用 parser 通道），需一张「内建哑元名」权威表
  才能归一。**与 B4 同族**，尚未修。
- **D-c [低-中｜未测]** `src/hir/call_args.py::call_actual_dummies`（B4 原址）**未改**，仍按**书写位置**
  键，且仍在 `passes/expr_type_resolution.py:370,464` 以 `zip(args, ...)` 被消费（`_mark_procedure_actual`
  / `_collect_call_arg_exprs`）。修复者论证"这是谓词、非重排，故按位置键成立"——论证**可信但未证**：
  关键字重排后，写在位置 i 的裸名实参对应的**哑元**可能不同，谓词仍可能误答。**建议补一个判别变体**
  （`call p(handler = my_proc)` 形式）钉住。

**第9轮修复的语料效果（17:45 重扫，✓ 核实）**：提交 `7b20cc91` 落地（13 文件 +423/−77）。
**但语料 stem `jf_test_34` 仍无 .cpp**，且仍是**同一错误类**：
```
[WARN] jf_test_34.F90: HIR gate: unit 'TEST_34' contains an untyped expression
       (HirFunctionCall): ExprTypeResolutionPass left cpp_type=None
```
⇒ **提取出的 gap 通过了，被抽取的那个 stem 却没通过**。这不是流程故障（stem 留 WIP 待下轮重扫，
多机制 stem 本就如此——见 [[symptom-count-hides-root-cause-count]]），但**值得记录的是假设**：
- 语料调用点是 `json = json_core(escape_solidus=.true., stop_on_error=.true.)`，
  而 `initialize_json_core` 的**哑元表本身来自 `#include "json_initialize_dummy_arguments.inc"`**
  （include 就写在函数形参表内部，多行）；**提取出的 gap 把哑元内联了、无任何 include**。
- **假设（未证，§6 纪律）**：语料 stem 的残余机制与**哑元表内的 include 展开**有关——
  预处理发生在**声明内部**这一形态，gap 没有复现。已确认 `--include-dir` 已含 `.inc` 所在目录，
  故不是"找不到 include 文件"。
- **验证时机**：EDD 循环回访 `jf_test_34`（现列 WIP）时，其 error-to-test 若提取出**新** gap，
  即证本假设；若提取出的还是 keyword 类，则假设为假。

**F2C_FAIL 队列现状**：6 个（`src/json_file_module`、`src/json_value_module`、`jf_test_02`、
`jf_test_11`、`jf_test_12`、`jf_test_34`）。其中 `jf_test_12` 也是 H008 但为 `HirMemberAccess`
（与 34 的 `HirFunctionCall` 不同类）。run 正处理 `jf_test_39`。

### run#1 · 第10轮（`gap_intrinsic_array_actual`，18:37 PASS，`65039124`）

**正面（至今最干净的权威落点，列为基线）**
- **权威落点正确且按"族"而非"名"**：`src/intrinsics.py` 新增两张**标准的陈述**（非名字清单）——
  `ARRAY_SCALAR_INQUIRY_INTRINSICS = {SIZE, COUNT}`（结果 INTEGER 标量族）与
  `ARRAY_TRANSFORM_INTRINSICS`（名→**结果秩规则**：`int`=标准定秩 / `("arg",i)`=第 i 实参的秩 /
  `("len",i)`=第 i 实参长度；如 `RESHAPE:("len",1)`）。docstring 明写"族成员是**标准的陈述**，不是
  碰巧与今天测试相符的名字清单"，且**显式排除** MATMUL（秩是两操作数的函数）与 SHAPE（元素类型是
  INTEGER 而非实参的）**并给出理由**。
- **键是 Fortran 大写名（铁律 6c）**：消费端 `expr_type_resolution._array_intrinsic_type` 键在
  `expr.name.upper()`，从 `src.intrinsics` 读权威族表——**非 C++ 运行期名**。
- **无任何代理形态** ✓（diff grep `c_name` / `.render()` / `startswith("_f2c` / 硬编码
  `f2c_integer|f2c_real` / `#nosec` **全空**）。
- **判别变体钉住族内两支** ✓：`gap_intrinsic_array_actual_variant.f90` 同时压 SIZE（inquiry→标量）
  与 RESHAPE（transform→数组）——**只写死一支的代理修法在另一支当场死**。
- **结论干净**：一个未收录内建 ⇒ 无类型 ⇒ 泛型派发拿 `None` 比哑元类型（`_params_match` 视
  `None` 为"不能证明相等"）⇒ 零候选 ⇒ H008。这是**族表收录缺失**，不是某分支漏赋值。

**本轮解决了 `jf_test_12` 起的 H008-HirMemberAccess 簇**：gap 自述覆盖 `jf_test_12/39/46/53`
同族形状（`json%add(..., reshape(...))`）。**待下一轮重扫确认这 4 个 stem 是否转出 .cpp**
（gap 通过 ≠ 语料 stem 通过，见第9轮教训）。

**新增条目**
- **D-d [低｜提示]** `ARRAY_VALUED_INTRINSICS`（既有）与新增 `ARRAY_TRANSFORM_INTRINSICS` 名字相近、
  语义不同（前者仅"结果是数组"的集合，后者带秩规则）。将来读者易混。建议 docstring 互指（本轮已写
  "A name absent here stays untyped"，但两集合关系未一句点破）。

**第10轮语料效果（19:16 重扫，✓ 名单差分核实）**：`F2C INCOMPLETE` **6 → 5**，
`Converted: 54/59`。**`test/jf_test_12` 从 `pipeline_failed.txt` 中消失**（17:45 名单含 12，
19:16 不含），即**第10轮的 intrinsics 族表收录真的把 `jf_test_12` 转出了 `.cpp`** ——
与第9轮的教训相反，这一轮 gap 通过 **且** 语料 stem 通过。
四个 H008-`HirMemberAccess` 簇成员（12/39/46/53）现均有 `.cpp`。
**注**：`.cpp` mtime 全为 `19:16:51`（`--force` 全量重写），**不能据此判新旧**——
判"某 stem 是否本轮新转"必须用 `pipeline_failed.txt` 的**名单差分**。
**剩余 5 个 F2C_FAIL**：`json_file_module`、`json_value_module`、`jf_test_02`、`jf_test_11`、`jf_test_34`。
其中 02/11 是"变量解析不到符号"类，34 是 H008-`HirFunctionCall` 类（第9轮 gap 未覆盖的那支）。

### run#1 · 第11轮（`gap_preproc_inactive_branch_procedure`，20:13 PASS；来自 `jf_test_46` 的提取）

**正面（M3 线的权威落点，正解）**
- **根因**：条件编译的**分支作用域**权威 `src/hir/branch_scope.py` 早已是唯一真源（作者裁决：一个 CPP 条件组=一个作用域），但它给**语句**打了 `HirStmt.compiled`，**没覆盖"程序单元"本身**。落在未激活分支里的过程仍被 `ast_to_hir` 转换，其局部声明被符号表的 branch_scope 守卫挡在表外 ⇒ 过程内每次引用局部名都悬空 ⇒ H007+H008 ⇒ 整文件不产 `.cpp`。
- **三层各一处的改动，且复用既有权威** ✓：
  1. `parser.py` 新增 `_unit_line()`，在每个单元头解析点把行号写进 `ASTNode.line`（源码语法层，权威）；
  2. `ast_to_hir._convert_unit` 用**既有的** `_line_compiled(单元行)` 问**既有的**分支作用域权威，为 False 则不产出该单元（与"死分支 COMMON 不参与布局"同一规则）；
  3. 回归修补：丢弃单元会连带丢掉它携带的 cpp 指令 ⇒ 后面的 `#endif` 成孤儿（`.cpp` 报 `'#endif' without '#if'`，PRE 可编 POST 不可编）⇒ 把被丢弃单元携带的指令**交给下一个被转换的单元**（与 `Parser._flush_directives` 同一约定），作为 `leading` 前置，**不改 `hir.body`**（避开"多分支构造须走全"的守卫）。
- **无代理形态** ✓（diff grep 的 `c_name`/`.render()`/前缀/硬编码类型/`#nosec` 匹配全为误报 `bind_c_name=`/`polymorphic_names`）。
- **鉴别出的代理修法被否** ✓：把死分支过程的局部声明照旧注册（消 H007/H008 症状）或放宽 H008 门——都会保留该死单元的发射，导致 `#ifdef`/`#endif` 失配，或（更直接）死分支过程与活动分支**同名**时发射两个同名函数 ⇒ C++ 重定义。已用 `_variant.F90`（关掉分支作用域即实测两个同名 lambda）钉死。
- **未改的两处审计疑点（如实披露）**：(a) **语句级**死分支另有独立根因（`HirVariable.cpp_type=None`，由 `symbol_collector._collect_regular_decl` 类型回填缺口导致，非分支作用域问题），不在本条目范围；(b) `_branch_scope_of` 未传 `is_fixed` 是既有契约不一致，实测无影响，按外科手术原则不改。
- **语料效果（报告自述，待下轮重扫确认）**：016 的 `JSON_FILE_LOAD` 单元（在 `src/json_file_module.F90`，正是 5 个 F2C_FAIL 之一）因本修复不再报 H008。

**第11轮语料效果（20:18 重扫，✓ 单元级核实）**：`F2C INCOMPLETE` 仍 **5**、名单不变
（`json_file_module`、`json_value_module`、`jf_test_02`、`jf_test_11`、`jf_test_34`）。
**但报告的单元级声明为真**：`grep -c 'JSON_FILE_LOAD' pipeline.log` = **0** —— 该单元的 H008
确被本轮修复消除。文件仍失败是因为它**还有别的失败单元**：
`json_file_module.F90` 现报 `wrap_json_file_valid_path_op`（H008 `HirBinaryOp`）+
另一类告警（`to_uni_vec` 数组值函数的结果 extent 非编译期常量）；
`json_value_module.F90` 报 `RESIZE_STACK`（HirBinaryOp）/`CREATE`（HirMemberAccess）。

⇒ **教训：文件级 F2C_FAIL 计数会掩盖单元级进展。** 一个文件含多个失败单元时，修好一个
不会让计数动——判"某修复对语料是否有效"要看**具体单元的错误是否消失**（`pipeline.log` 的
单元名），不能只看文件级计数。这与 [[symptom-count-hides-root-cause-count]] 同族。
（对照：第10轮 intrinsics 修复让 `jf_test_12` **整个文件**转出，故计数 6→5；本轮修好的是
文件内的**一个单元**，故计数不动。）

### run#1 · 第12轮（`gap_preproc_inactive_branch_local_var`，21:24 PASS；来自 `jf_test_53` 的提取，12 文件）

**正面（两个独立根因，各自落在自己的权威层）**
- **(1) 语句级死分支（第11轮单元级修复的兄弟）**：pre-lowering gate（`src/hir/validation.py`）走**整个 body**，
  把未激活分支的引用报成 H007（`clone`/`unicode_file`）、表达式报成 H008 —— 那是"本次不构建的程序"的事实。
  权威仍是 `branch_scope` 作用在**已盖的 `HirStmt.compiled`** 上；修法 = 在两个 walker
  （`_iter_var_refs` 供 H007 / `_iter_hir_exprs` 供 H008）**头部加同一谓词** `_outside_this_build`。
  **拒绝的三个代理** ✓：① "照旧注册死分支声明" —— 会**重现 `json_kinds` IK bug**（首分支 int8 压过构建的 int32），
  即 branch_scope 存在的理由，且只是删症状；② "放宽 H007/H008" —— 违反本案例自述期望与编译器不变量 8；
  ③ 只修 gate 报的那几个单元。
- **(2) 与 libc 的 C tag/typedef 命名空间撞名**（`struct file_handle` 重定义）：
  `file_handle` 被 `<fcntl.h>`（经 `runtime/common.h → unit_manager.h` 传递引入）声明为 struct TAG，
  Fortran 不保留该名（F2018 6.3.2），**C++ 译文保留**。修法 = `src/abi/target.py` 新增
  `AbiTarget.derived_type_name`（`abi.mangle.derived_type_name` 暴露），**一个方法**统一 struct 定义与
  所有 `TYPE(x)` 引用的 C++ 拼写。**报告用"去掉两条指令后 H007/H008 不变、`redefinition` 仍在"证明
  缺陷 (2) 独立于 (1)** ✓。

**(2) 的 §8 合规性（重点核验 ✓）**：保留名集 `_CLIB_TAG_NAMES` 是**实测闭包**（生成代码 include 链里
每个可达标识符重试为 `struct <id>`，g++ 拒绝 143 个），注释明写与既有 `CLIB_GLOBAL_FUNCTION_NAMES`
**同一探针纪律**；`_DERIVED_TYPE_RESERVED = _CLIB_TAG_NAMES | lowercased(_CLIB_TYPES)`；
逃逸规则一条（命中→`name+"_"`，否则 `safe_ident`）。**`grep file_handle` 命中的是集合成员与注释，
不是 `if name == 'file_handle'` 特判** —— 属"固定外部接口表"，与 `intrinsics.py` 族表同类，**合规**。
**如实披露非单射局限**：`file_handle` 与 `file_handle_` 都成 `file_handle_`，需命名空间才能根治，
须同一程序内同时出现 libc tag 名与其下划线孪生名；实测语料无此对。

**新增条目**
- **D-e [低｜提交卫生]** 本轮一个 `fix:` **捆两个独立机制**（语句级分支作用域 + C++ 类型名逃逸），
  报告自述"TWO independent defects, each a genuine root cause on its own authority layer"。
  与既有 D6/D-a 同族：one-commit-one-layer 的轻微违反。功能无碍，但使 `git log -S` 溯源变难。

**第12轮语料效果（21:29 重扫，✓ 名单差分核实）**：`F2C INCOMPLETE` **5 → 4**，`Converted: 55/59`。
**`test/jf_test_53` 从失败名单消失**。剩余 4：`src/json_file_module`、`src/json_value_module`、
`test/jf_test_02`、`test/jf_test_34`。run 转入 `src/json_file_module`（attempt 2）的提取。
**注**：第12轮的 C++ 类型名逃逸（`derived_type_name`）不只服务该 gap —— 对 `json_file_module`/
`json_value_module` 这类含现实类型名的模块同样生效，是通用能力。

### run#1 · 第13轮（`gap_defined_operator_generic_call_operand`，`8ea6e42c`，21:34 提取，修复中）

**⚠️ 重要：这是本台账 **C1** 的语料实证。** C1 记于 run#1 第1轮（`operator_overload_resolve`
排第 24 位却向类型权威索取答案）——语料从 `src/json_file_module.F90` 独立提取出**同一机制**：
`found = to_unicode(path) .in. me`（`to_unicode` 是泛型模块级接口，无自身签名）⇒ 操作数此刻仍是泛型名
⇒ 类型 None ⇒ 定义算子选不出具体 ⇒ H008。gap 自述"**根因是 pass 顺序，不是算子机制**"，并列判别对照
（直接具体名 `conv_i(3) .myop. 4` / 普通 RHS `r = conv(3)` / 内建算子 `conv(3) + 4` **全 PASS**；
只有"定义算子 + 泛型调用操作数"失败）。

**⇒ 对红测试生成的直接影响**：C1 正在被本 run 修复。**入树前必须重验"当前 alforce 是否仍失败"**——
已被 run 修掉的条目不再是红测试（第10轮/第12轮同样如此：它们的 gap 已入树，我的台账条目应改为
"已由 run 覆盖，不另建"）。**台账条目 → 红测试的映射必须逐条重验，不能照抄。**

**第13轮 attempt 1 = `not_fixed`（22:05，报告诚实，两个独立缺陷）**
- **(1) pass 顺序 = C1 的根因，已修**：`src/passes/pipeline_def.py` 把 `GenericInterfaceResolvePass`
  移到 `OperatorOverloadResolvePass` **之前**。**实测插桩证据**：pass 24 在两个文件上打印
  `left=HirFunctionCall(conv) lt=None` / `left=HirFunctionCall(to_uni) lt=None`。✓ 权威落点正确
  （改的是**流水线顺序**本身，不是给算子打特判）。
- **(2) 另一独立缺陷（未修，留条目 open）**：**assumed-shape CHARACTER 数组哑元**的 ABI ——
  `fstrs_view` 有 `size()/len()/capacity()` 但**无 `extent()`** ⇒ g++ `'const class f2c::fstrs_view'
  has no member named 'extent'`（`runtime/array_intrinsics_v2.h:143`）；且 CHARACTER 的 ABI 回退会构造
  **元素类型错误**的描述符（`fstring<0>`）。**最小复现与算子无关**：`subroutine show(s); character(len=*),
  intent(in) :: s(:); print *, size(s)`。报告指出"同文件非延迟形状实参"反而**正确编译运行**
  （gfortran dump：直接调用只传 char 缓冲 + 隐藏元素长度），故 CHARACTER 拿不到（1）修好后仍编译失败。
  这不是 pass 顺序，是**运行期/ABI 层**的独立缺口。

**⇒ 对红测试（任务#107）：C1 的 pass 顺序被本 run 修掉后，"定义算子 + 泛型操作数"不再红；
但 (2) 那个 CHARACTER ABI 缺口是**新的候选红测试**（`assumed-shape CHARACTER array dummy`），
本轮 run 尚未修。入树时逐条重验的老规矩照用。**

**第13轮 attempt 2 = `fixed`（22:33，报告纪律满分）**
- **权威落点正确**：改 **`src/passes/pipeline_def.py` 的 pass 顺序**（`GenericInterfaceResolvePass`
  移到 `OperatorOverloadResolvePass` 之前）——"pass 间依赖就该写在流水线定义里"，正是权威层。
  两 pass 接口不变（各 `produces={"hir_units"}`，就地写）。**无 sidecar、无特判分支**。✓
- **拒绝代理并 A/B 验证** ✓：代理是"从 `ctx.interface_map[name][0]` 取第一个 specific 当泛型类型"
  —— 对本条目不可见（INTEGER specific 恰列首位），但 `_variant.f90` 把**另一个类型的 specific 列首位**，
  代理会打印 7 而 Fortran 打印 34（DIFF）。变体在旧序下 H008 红、新序下绿。
- **作用域划分正确**：`_type_bound` 兄弟 = **独立 todo 条目**（`todo_v2.yml:5`），因
  **assumed-shape CHARACTER 数组 ABI** 独立缺陷仍 CPP_BUILD_FAIL；报告明写"reorder 既不引起、也修不了它"。
- **主动防过度声明（RESIDUAL 段，值得记为规范）**：记下一个**无任何已提交测试覆盖**的既有缺口 ——
  `GenericInterfaceResolvePass` 只在实参是变量/字面量时改写泛型引用，且**零实参泛型**永不改写
  （`generic_interface_resolve._get_arg_types` 对复杂表达式返回 None；`if not arg_types: return` 把
  "无法解析"与"空"混为一谈，line 286）。原文："recorded so 'the class is fixed' is not overclaimed"。

**⇒ 红测试映射更新**：C1（pass 顺序）**已被本 run 修掉** → 不作红测试。
新候选：**(a)** CHARACTER assumed-shape 数组 ABI（现为独立 live 条目，run 会修，不作红测试）；
**(b)** 上条 RESIDUAL —— **零实参泛型 / 复杂表达式实参的泛型改写缺口**（无测试覆盖，是**真候选红测试**）。

### run#1 · 第14轮（`gap_defined_operator_generic_call_operand_type_bound`，00:22 PASS；**105 分钟，本会话最重**）

**正面（本会话最有价值的一修，记为最高基线）**
- **权威判据 = 参考编译器自己的 ABI**：用 `gfortran -fdump-tree-original` 读出四种形状的差别
  （`len=* :: s(4)` 平铺缓冲+隐藏元素长度；`len=* :: s(:)` 数组**描述符**+隐藏长度；`len=4 :: s(:)`
  同描述符；`len=4 :: s(4)` 平铺），据此判定"延迟形状 CHARACTER 数组哑元绑错了 ABI"。
- **找到更深根因（并纠一个既有静默错值）**：`fstrs_view` 只带**一个数**（元素长度），却同时喂 `LEN` 和
  `SIZE`，而 `f2c::size` 泛型读 `capacity()` ⇒ **实测 `CHARACTER(5) :: v(3)` 的 SIZE 报 5（应为 3）**。
  报告原文："a SHAPE is a property of the array, not of one element" ⇒ 两个数必须先分开。**同时修掉了
  `character(len=3) :: v(4)` 报 3 这个既有静默错值** —— 这是**超出本条 gap 的真缺陷修复**。
- **AGENTS #8 正面样板** ✓：ABI 判据收进 `src/abi/calling.py` **一处**（`is_runtime_len_char_array` /
  `is_deferred_char_array` / `char_array_runtime_elem_len` / `is_assumed_shape_char_array` /
  `char_array_elem_len`），**取代三份漂移的副本**（报告明引规则 #8），`expr_hir._is_assumed_char_elem_array`
  与 `farrs_view_spec` 改为**委托**权威。
- **一处一规则** ✓：调用侧 `abi.call_lowering.descriptor_arg_parts`（描述符元素类型+缓冲的唯一规则）与
  `char_array_hidden_len`（隐藏长度槽的唯一规则），**两种调用形式共用** ⇒ 不可能各说各话。
- **落点覆盖四层**：runtime（`fortran_string.h` 拆出 extent/count + `fortran_descriptor.h` 的
  `set_elem_len`）、abi（`calling`/`call_lowering`/`names`）、lowering（`call_hir`/`expr_hir`/`stmt_hir`/
  `unit_hir`）—— 正是"ABI 决策属于 abi + runtime 头"该有的形态。

**⇒ 对红测试（任务#107）**：本条**已由 run 修掉**，不作红测试。
**新候选（真）**：上轮 RESIDUAL 那条 —— **零实参泛型 / 复杂表达式实参的泛型改写缺口**
（`generic_interface_resolve._get_arg_types` 对复杂表达式返回 None；`if not arg_types: return` 把
"无法解析"与"空"混为一谈）—— **无任何已提交测试覆盖**，是明确的红测试候选。

**第14轮语料效果（00:31，✓）**：`F2C INCOMPLETE` 仍 **4**、名单不变。该修复解开的是 gap 与部分单元，
`json_file_module`/`json_value_module` 仍有多单元待解（同第11轮的文件级 vs 单元级关系）。
run 转入 `string_array_declarations`（既有 todo 条目，非 gap_ 前缀）。

### run#1 · 第15轮（`string_array_declarations`，00:58 PASS，`5e18dede`；**既有测试**，非 gap）

**正面**：这是第14轮那个更深根因的**收敛**。根因 = `f2c::fstrs_view` 用**唯一一个计数**回答所有形状
问题 —— `extent(dim)` 对**每个维度**都返回总数（第14轮修的是"len vs count 混为一谈"，本轮修的是
"count vs per-dim shape 混为一谈"）。原文："**形状被建模成视图上的一个派生标量，而不是数组自身的
逐维形状**"。落点在 `src/runtime/fortran_string.h`（视图权威）+ `src/abi/calling.py::_emit_assumed_char_derefs`
（唯一 callee 侧生产点）+ 删掉 `unit_hir.py` 的 16 行旧绕法。
- **拒绝四个代理** ✓：① 保留单计数、只让 `extent(dim)` 返回计数（`SIZE(s)` 对而 `SIZE(s,dim)` 仍错）；
  ② 只加 `extent()` 不做逐维存储（同一件事）；③ 按名/文件/形状特判 rank 2（§8）；④ rank-2 下标另走
  `f2c::arr`（平行路线）。
- **判别变体有效** ✓：`gap_string_array_declarations_variant.f90`（新增，未改任何既有测试）——代理修法打
  `6 6 6 4` 而 gfortran 是 `6 2 3 4`；该变体在 **HEAD 上根本编不过**（`no match for call to
  '(f2c::fstrs_view)(int,int)'`）。
- **意义**：第14+15轮合起来把 CHARACTER 数组的 ABI 形状模型**从"一个标量"扶正为"逐维形状"**，
  且顺带纠了既有静默错值（`SIZE` 报元素长度）。这两轮是**同一更深根因的两次收敛**，方向一致。

**⇒ 对红测试（任务#107）**：本条**已由 run 修掉**，不作红测试。

### 观测口径更正（2026-10-10 01:08，用户质疑触发）

**问题**：我汇报"`F2C_FAIL` 归零"又同时说"4 个文件未转出"，被问"无 F2C_FAIL 但依然有文件未转出？"

**答案：两本不同的账，`F2C_FAIL` 不是转换进度表。**
- `pipeline_failed.txt` = **转换器判定**（alforce 本次有无产出 `.cpp`）——**"未转出"的真值**，现 4 个。
- `f2c_state.json` stem 状态 = **EDD 逐 stem 替换流程的状态机**。`F2C_FAIL` 是**瞬态**：每次重扫
  `Marked N pipeline-failed files as F2C_FAIL`，紧接着 `--fix` 批处理把每个 stem 拉进修复子流程设为
  **WIP**（`stem_keep_wip`："kept as WIP for re-verification"）。实测：01:03:47 标 4 个 F2C_FAIL，
  同一秒 `json_file_module` 已 WIP、`json_value_module` 进 fix；01:08 读表 → **四个全 WIP、F2C_FAIL=0**。
- ⇒ **快照里的 `F2C_FAIL` 计数只说明"此刻有没有 stem 停在终态"**，与"多少文件没转出"无关。

**纪律**：汇报进度只许用 `Converted: N/M` 与 `pipeline_failed.txt` 的条数。
**禁止**把 stem 状态机里的 `F2C_FAIL` 当进度指标（我先前把 "F2C_FAIL 0（终态）" 与 "Converted 55/59"
并列，是会误导的表述，已更正）。同族教训：[[a-state-table-is-an-input-not-a-promise]]、
[[symptom-count-hides-root-cause-count]]。

### G2 [高｜流程契约违反] 转换阶段把 stem 翻成 `WIP` —— 阶段边界被抹掉

**用户裁定的设计契约（2026-10-10，逐字）**：
> F2C_FAIL 就不应该有翻成 WIP 的概念。每次都是全量 fortran 转 cpp，失败了就解决问题然后重新全量转。

⇒ 转换阶段 = 全量转 → 失败就修 → **重新全量转**，闭环；`F2C_FAIL` 是其终态。**`WIP` 属于全量转成功
之后的运行阶段，转换阶段不该产生它。**

**违反点（已核实 ✓）**：`src/../scripts_v2/edd/modules/error_to_test_mods.py::stem_keep_wip` 是
**共享** `fix_flow` 的最后一步：
```python
def stem_keep_wip(ctx):
    """Keep the stem as WIP (fixed or retry) for re-verification next cycle."""
    ctx.stem_status[ctx.key] = st.STATE_WIP     # ← 无条件翻 WIP
```
`fix_flow` 被**两条路径共用**：① F2C 修复（`edd_fix_f2c_failures` → `_run_fix`）；② 运行期逐 stem
（`stem_apply_fail`）。WIP 对②是对的，对①是**契约违反**。

**实测后果（01:03:47→01:08，016）**：
```
01:03:47  Marked 4 pipeline-failed files as F2C_FAIL          ← 转换阶段标 4 个 F2C_FAIL
01:03:47  Stem src/json_file_module.F90 kept as WIP ...        ← 同一秒被 fix_flow 翻成 WIP
01:03:47  Entrying fix sub-process — src/json_value_module ... (StemState.F2C_FAIL)
01:08    读表: F2C_FAIL = 0, json_file_module/value_module/jf_test_02/34 全是 WIP 且**无 .cpp**
```
⇒ **`F2C_FAIL = 0` 在任何中间时刻都可能只是"失败 stem 被翻进了 WIP"**，与"转换完成、所有 .cpp 到位"
无关。`edd_fix_f2c_failures` 的 docstring 自己写着这条契约：
> A stem the fix did not convert is **put back to F2C_FAIL** … promoting an unconverted stem to WIP
> would hand the EDD loop a consumer that will silently fall back to Fortran.

**流程自证的证据**：`conversion repair: N of M stem(s) now have a .cpp, K left F2C_FAIL` 这行——
该阶段**唯一的收尾日志**——从 17:55:14（首次 `16 stem(s) have no .cpp … entering the fix sub-process`）
**至今 31 小时一次都没出现** ⇒ `edd_fix_f2c_failures` 的 while 循环**从未退出**，表被 `stem_keep_wip`
持续污染，`restored = [k for k in failed if not _translated(ctx, k)]`（把未转出的放回 F2C_FAIL 的收尾块）
**从未执行**。

**修法方向（待功能窗口，不在本 run 内动手）**：让 F2C 路径不再落 `WIP` —— 二选一：
① `stem_keep_wip` 条件化（`ctx.fail_status == F2C_FAIL` 时保持 `F2C_FAIL`）；
② F2C 路径不复用共享 `fix_flow` 的收尾，改为"修完→重跑全量转→按 `_translated` 重标"。
**判据**：转换阶段结束时，表里不应有任何非 `F2C_FAIL`/非终态的失败 stem；`F2C_FAIL=0` 必须蕴含
`Converted == 总数`。

**G2 更正（用户逐步收窄后，2026-10-10）**：**`F2C_FAIL` 本身是正当状态** —— 它属于**无 `--fix`** 的
一次性转换：全量转一遍，失败文件记 `F2C_FAIL`（终态），流程停（缺 `.cpp` 后构建必挂）。用户的四句：
> F2C_FAIL 就不应该有翻成 WIP 的概念…全量转，失败了就解决问题然后重新全量转。
> F2c 阶段就没有状态表，只有两个状态，失败和 pass。
> 运行期怎么会有 F2C_FAIL？跑到运行期了说明 f2c 阶段通过了。
> 哦我明白了，不用 --fix 的情况下是会有 f2c_fail 的。

⇒ **bug 不在 `F2C_FAIL`，在于 `--fix` 的转换修复循环产出了 `WIP`（一个运行期状态）。**
不变量：`F2C_FAIL = 0` ⟺ `Converted == 总数`（有 `--fix` 时）。
**未定性（待议，勿当结论）**：`decision.unconvertible_producers` 在运行期写 `F2C_FAIL`
（"模块生产者等不到消费者、只能留 Fortran"），若"运行期不该有 F2C_FAIL"成立则是一处借用错名。

**G2 定稿规格（用户 2026-10-10 六句收敛，逐字末句）**：
> f2c 不需要任何状态，--fix 的结果必定是全 pass，无 --fix 的结果一次性给出哪些 stem 是 f2c_fail 即可。

```
F2C 阶段: 不维护过渡状态(无 WIP/DIFF/BUILD_FAIL/…)。
  无 --fix : 一次全量转 → 未转出的 stem 全标 F2C_FAIL(一次性结果) → 停。
  有 --fix : 全量转 → 未转出的抽 gap+TDD 修 → 重新全量转 → 重复到全部转出。
  不变量  : 阶段结束时 —— 有 .cpp 的 stem 不带 F2C_FAIL;无 .cpp 的 stem 是 F2C_FAIL;
            绝不出现 WIP(或任何运行期状态)。
```
**改点（已核实，均属共享 `fix_flow`，被 F2C 路径与运行期路径共用）**：
- `error_to_test_mods.py:388` `et_check_extracted` 置 `WIP`
- `error_to_test_mods.py:465` `stem_keep_wip` 置 `WIP`（无条件）
- `f2c.py` 从不**清** `F2C_FAIL` ⇒ 转出的 stem 带陈旧 `F2C_FAIL`（`_translated` 的 docstring 自承），
  须在收尾按 `_translated` 重算：有 .cpp → 清；无 .cpp → `F2C_FAIL`。
**运行期路径（`fail_status != F2C_FAIL`）行为不变。**

### G2 修复（subagent 实现，监督者独立复核 ✓，未提交）

**改法**（最小，在既有结构上）：
1. `error_to_test_mods.py` 新增 `_landing_status(ctx)`：`ctx.fail_status == F2C_FAIL` → `F2C_FAIL`，
   否则 `WIP`。两个写 WIP 的站点（`et_check_extracted:388`、`stem_keep_wip:465`）改用它。
2. `edd_mods.py::edd_fix_f2c_failures` 收尾：对循环触碰过的每个 stem，按 `_translated`（`.cpp` 存在性）
   **重算**标记（转出→WIP、未转出→F2C_FAIL），仅在有变化时写表；`restored`/`n_fixed` 由同一 marks 导出。
**判据落点**：`_landing_status` 键在 `ctx.fail_status`（相判别字段），**非名字/形状代理** ✓；一处集中
"相 → 落点状态"规则，**无平行路线** ✓；运行期路径（`fail_status != F2C_FAIL`）逻辑不变 ✓。

**独立复核**：
- 新测试 `scripts_v2/tests/test_f2c_repair_never_leaves_a_runtime_state.py` 我复跑 **4 passed**；
  flow/f2c/bisect/tdd/sweep 相关 **71 passed**（无回归）。
- 测试**真鉴别** ✓：`_landing_run` 调**真的** `stem_keep_wip` 并记录它**写出**的状态（非"后续模块纠正后的
  结果"）；覆盖两个 WIP 站点 + 终态不变量 + 运行期路径。修复前 `stem_keep_wip` 无条件写 WIP ⇒ 必红。

**残留（subagent 自报 + 我确认，未修 —— 属不同群体/不同写入点）**：
- **R1** `f2c.run` 的标记遍历跳过已 `PASS` 的键（`state not in (PASS, F2C_FAIL)`）⇒ 一个曾 PASS 的 stem
  在 fix 触发的 reconvert 里 `.cpp` 消失后**永不被重标 F2C_FAIL**。同一不变量的**另一个洞**。
- **R2** 收尾只重算 `failed`（进入循环时的 F2C_FAIL 快照）；若循环中 reconvert **新增**的 F2C_FAIL stem
  不在快照里，本轮不被重算（下一轮会捡到）。低。

**待用户拍板（判断点）**：subagent 把**已转出**的 stem 落成 **WIP**（"交回运行期待验"，与既有
`test_f2c_fail_fix_loop`/`test_bisect_f2c_fail_sweep` 的断言一致）。严格按"f2c 不需要任何状态"可改为
`TODO`（则须改那两个既有测试的 3 处断言）。**核心 bug（未转出→WIP）已修**；此为细化。

## 暂停/待办（用户 2026-10-10 指示：先处理 run，这些以后再说）

### P1 [待办｜流程通用能力] `.mod` 污染仓库根 —— 守卫对 gitignore 的产物是瞎的
**真因（已按证据归因，非 tests 造成）**：fix/extraction 的 agent 在**仓库根**直接跑 `gfortran`
（`scripts_v2/edd/agent.py:48 run_agent(..., cwd=root)`）验证参考程序/编译探针，编译器默认把 `.mod`
写进进程 CWD=仓库根。证据：`find build_test_v2_* -name '*.mod'` = **0**（cmake 测试系统一个都没落，
用 `Fortran_MODULE_DIRECTORY`）；20 个根 `.mod` 里 **14 个的 module 仓库里无任何源定义**（临时探针，
源已删）。现累积 123 个。
**为什么没人发现**：`scripts_v2/util/check_no_scratch_debris.py` **明确列了 `.mod`**（`BAD_SUFFIXES`）
要抓，但它**只扫 git 未跟踪清单**，而 `*.mod` 在 `.gitignore:119` 被忽略 ⇒ git 不列 ⇒ **该规则从未生效**。
**修法**：让守卫对 `BAD_SUFFIXES` **直接扫文件系统**（不只读 git 未跟踪清单）⇒ 被 gitignore 的构建
残渣也会被抓住。次：`test_perf.py:150` 直调 gfortran 补 `-J`。清理：根目录 123 个 `.mod`（run 停后）。

### P2 [观察｜流程代价] fixer 跑完不写报告 ⇒ 整轮白跑
016/`gap_array_function_char_result_extent`：agent rc=0（05:16→05:39，**23 分钟**），但
`[FAIL] report file missing: tdd_log/..._report.json` ⇒ 判失败重开。工作**既不提交也不留存**。
流程行为正确（重试），代价真实。与 [[a-non-hook-clean-fix-silently-blocks-every-commit]] 同族。

### P2b [缺陷｜重试非幂等] 报告缺失的重试**不清算 src/**，下一轮继承半成品编辑
接 P2 复查：第 1 次尝试（05:16:20–05:39:20）退出后，它的 `src/` 改动**仍在盘上**。
实测证据（本 run 第 2 次尝试进行中时采样）：
- `src/passes/char_len.py` mtime **05:38:47** —— 落在第 1 次尝试窗口内、**早于第 2 次启动的 05:39:21**；
- 未提交 diff `40 insertions(+), 9 deletions(-)`，内容与第 1 次日志自述的三处编辑逐字对应
  （`:39/:42 set_current_unit`、`:82 def _scan_units`、`:102 _scan_return`）。

⇒ **第 2 次尝试不是从干净树起步，而是接着前任未验证的编辑干。**
`focus_loop` 重试路径与 `report.py` 内均无 `git checkout/restore/stash`（grep 零命中）——
报告缺失只重开条目，不清算工作树。**当前重试语义非幂等。**
危害：试错叠加（后继者无法区分"我的改动"与"前任残留"），且前任的半成品可能正是第 2 次
失败/跑偏的诱因。修法方向（未实施，待裁定）：重试入口处对 `src/` 做一次工作树清算（回到
attempt 起点），使每次尝试严格从同一基点出发。**注意**：这与"提交前失败要回滚 src/"是同一
不变量的两条路径，需一并核对 EDD 的 clean-transaction 图（§EDD 循环 ⑥）。

### P3 [流程缺陷｜空转] F2C 修复循环:归约对齐的是"症状"不是"成因",语料零推进
016 allcpp --fix,三个 F2C_FAIL stem 之一 `json_value_module.F90` 的堵点是 **`unit 'CREATE'` 的
`HirMemberAccess` 未类型化(H008)**。error-to-test 连续抽出三个案例,修复三次、各自 4 配置 PASS +
全量回归绿 + 均提交:
| 轮 | gap 案例 | 提交 |
|---|---|---|
| 1 | `gap_char_elem_substr_tbg`(json%add type-bound 泛型) | 65d7c4f4 |
| 2 | `gap_use_rename_alias_in_contained_subroutine`(锚 jf_test_02.F90:165 的 json%add) | 7e70d25e |
| 3 | `gap_generic_interface_transitive_use`(泛型接口 + 传递性 USE) | fedca89e |

**每次重转后 `json_value_module.F90` 的失败原文逐字不变**(`unit 'CREATE' contains an untyped
expression (HirMemberAccess)`,09:12 与 12:28 相同),计数**冻结 56/3 约 3h**,`json_value_module`
已进入 attempt 2。**三个案例都不是 `CREATE` 单元** ⇒ 归约复现的是同一种**症状**(H008 未类型化),
不是同一个**成因**。修的是症状的另一个实例,语料真堵点原封不动。

代价:每轮 agent 1–1.8h + 回归 ~5min,**~4h 换零语料进展**,且可无限重抽。
同族:[[symptom-count-hides-root-cause-count]]、[[fixing-the-reported-function-is-not-fixing-the-set-that-meets-the-shape]]。

**修法方向(未实施,待裁定)**:
- **A**:error-to-test 的成功判据从"同样报 H008"改为"以同一 `unit` 名 + 同一表达式种类 + 同一源码行失败";
- **B**:F2C 修复循环加"语料层无进展"守卫——某轮无任何 stem 转出即停交人工(现按 attempt 预算继续重抽)。

### P4 [流程缺陷｜性能] runner 自设内存墙尺寸算错 → 每次全量回归都白付一整遍构建
**现象**:016 全量回归日志里 `build target f2c_<t>_cpp failed in the batch — re-running it alone`
**单次回归内 4732 次、覆盖 1488/1493 个目标**(几乎每个测试),每个 ~4 次(每配置一次)。

**误判**:初看像"到处 OOM"。**实测不是机器内存不足**(机器 57GB、MemAvailable 27.9GB)。

**真因(journal 铁证)**:
`systemd[2071]: run-p1440886-….scope: The kernel OOM killer killed some processes in this unit.
                   …: Failed with result 'oom-kill'.` — 本 run 期间大量出现。
机制:runner 给**每个配置**套了 `systemd-run --scope -p MemoryMax=…`
(`runner.py:_mem_capped`),墙值 `_mem_budget_bytes()` = `0.8 × MemAvailable / 配置数`
≈ 0.8×27.9G/4 = **5.6GB/配置**。构建在该墙内跑 `ninja -k 0 -j 24`(4 配置各 6 并行),
**并行编译的聚合内存顶破 5.6GB → 内核 OOM killer 在 scope 内开枪 → scope `oom-kill` 失败**
→ ninja 打印 `build stopped: interrupted by user`(`cmake_build.log:513`,批共 **4055 步**、死在第 **512** 步)
→ 后面 ~1488 目标无产物 → 全判失败 → **逐个单独重跑**(jobs=1,峰值 ~380MB,轻松过墙)→ 成功。

**证据链**:① `cmake_build.log` 里 **0** 个编译错误、**0** 个 `Killed`/`out of memory` 字样
(grep 命中的两条 "error" 是 gap 测试名 `gap_h007_error_unit`);② `^FAILED:` 0 行;
③ 批在第 512/4055 步被信号打断;④ journal 多次 `oom-kill`;⑤ 重跑 scope 峰值仅 ~380MB 且成功。

**结论**:**不是"内存不足",是墙的尺寸与 `-j` 配比错**——`-j` 并行度高于墙允许的量,于是
**每次全量回归都触发**、批被整段丢弃再逐个重建。后果:每次回归白付一整遍构建,回归从
"缓存命中的 ~5min"变成 "40min+"。代码注释自称"A healthy build pays nothing … only its
failures are re-run"——**该前提在 -j 与墙不匹配时不成立**。

**修法方向(未实施,待裁定)**:① 调大墙(不再除以配置数 / 提高比例);② 调低 `-j` 使之装进墙;
③ 重跑只针对真正失败目标。**待用户定。**

### P5 [红测试产出｜实测校正] 三条草稿只有 2 条合格;B2「定义算子优先级」不是活缺陷
按台账生成的三条红测试,跑 `test.py run <名>`(i4/gfortran)实测:

| 案例 | Fortran 参考 | alforce | 判定 |
|---|---|---|---|
| `gap_rename_reexport_declared_name`(A1) | w=42 / w=7 ✓ | **CPP_BUILD_FAIL** | 合格 → 提交 `47ed6627` |
| `gap_named_generic_same_as_specific`(C2) | foo(41)=42 ✓ | **CPP_BUILD_FAIL** | 合格 → 提交 `bea1824c` |
| `gap_defined_operator_precedence`(B2) | A=303 / B=10203 ✓ | **PASS** | **不合格 → 删除** |

**B2 结论**:alforce **已经正确处理**定义算子的优先级(比内建算子更松、左结合)——该案例
alforce 输出与 Fortran 参考**逐字节相同**(diff PASS),并生成了 `.cpp`。故 B2 那条"当前
alforce 把 `.join.` 当内建算子解析"的诊断**不是活缺陷**(或已修复,或原分析有误)。此案例
按判据「alforce 必须失败」**不合法**,已从 `tests/` 移除,不入树。

**Fortran 参考侧三例均本机实测通过**(`gfortran -std=f2018 -pedantic-errors`,2026-10-10)。

### P3 [撤回｜经复核为正确行为] 循环"零推进"不是缺陷
**用户裁定(2026-10-11)**:「每次都是合法红测试并且每次都修在根因 bug 上,就可以了。P3 不是问题。」

复核结论:那 7 个修复**逐个读了实际 hunk**,**全部是规则级根因修复**——
`57b671a1`(数组结果 ABI 主线)、`e2ff2d3d`(名字解析次序改为 F2018 19.3,并与符号表 `lookup` 一致)、
`65d7c4f4`(`v(i)(1:n)` 取元素 ⇒ 元素类型,F2018 15.5.2.4)、`7e70d25e`(USE 重命名别名的常量查找)、
`fedca89e`(新建 `src/hir/use_visibility.py`,USE 关联单一真源,F2018 11.2.2)、
`f4058a63`(宿主身份 = 作用域键 `(file_id,unit_name)` 而非名字)、
`gap_char_actual_intrinsic`(CHARACTER 内建结果 LEN 规则)。
**无一例 §8 禁止的按名字/形状特判。**

⇒ 原 P3 的表述(**"归约对齐症状非成因、修的不是堵点"**)作废:它把**语料的症状**当成了根因判据。
按用户裁定:**根因一律指转译器内部权威结构上的 bug**;语料症状是否消失与之无关。
3 个文件转不出来是**一组独立缺陷**共同造成的,每轮只清掉**一个**——这不是"修错",是"修在根因上,但还不是那一个"。
**遗留的真实观察(非缺陷)**:循环没有"是否在向该语料收敛"的信号——但这属**正常**,不修。

### P6 [已修｜实测] 调用值 CHARACTER 实参的隐藏长度 + CHARACTER KIND 类型参数（016 json-fortran 最大错误类）
**提交**:`9e5e7aeb`(gap, 判别变体 1 文件) + `e6cc51f5`(fix, 15 文件 479+/95-)。
**审查方**:主对话（调度者）；**非** agent 自述采信，逐 hunk 复核 + 独立实测。

**需求来源(PDD)**:`benchmark/016-json-fortran` 的 BUILD_FAIL —— `json_value_module.cpp`
全库最大错误类 `error: '_f2c_retbuf_ucs4_join_default' was not declared in this scope`(355 处)。

**根因(读 hunk，均为转译器内部权威上的 bug，非语料症状)**:
1. **调用值 CHARACTER 实参的隐藏长度**（`lowering/expr_hir.py`、`passes/call_abi_classifier.py`）
   —— 被调方返回 `CHARACTER*(*)` 时结果宽度是**运行期事实**，节点 `cpp_type` 上是**被调方声明的元素宽度**
   （假定长度 ⇒ 1）。旧码据此报长度 1，外层调用遂回退到一条**从未声明**的 `_f2c_retbuf_<名>`。
   权威 = 被调方的假定长度返回（`ctx.assumed_char_returns`, CharLenPass）；新码取**结果缓冲自身的 `.size()`**，
   并先经 USE 重命名别名解析到**定义名**（否则查到的是本地拼写）。
2. **CHARACTER 的 KIND 是独立类型参数**（F2018 7.4.4.2，`kind_defaults.py`/`type_mapping.py`/
   `cpp_ir/cpp_types.py`/`hir/type_identity.py`/`parser/parser.py` 等）—— `selected_char_kind('ISO_10646')`
   旧码答 `-2`（不可用），混合种类泛型的两个 specific 遂**不可区分**；新码答 `4`，KIND 随 `char_kind`
   进 `CppStringType` 与 `cpp_type_identity`，`operator(//)` over `ck`/`cdk` 才能选对 specific。
   凡为别的原因重建 `CppStringType` 的 pass 一律经**唯一访问器** `char_kind_of()` 携带 kind（§8 单一真源）。
   **次生坑**（同轮）：`KindResolutionPass` 重建类型时丢 `deferred` 标志 → `CHARACTER(LEN=:),ALLOCATABLE`
   退化成 `fstring<1>`（实测 `s='ok'` 只印 `o`）；`CharLenPass._conflicting` 记录"已撤回"的冲突键
   （被删的键与从没见过的键不可区分，故不是可有可无的 sidecar）。

**红测试(§10 四条件，全部实测)**:
- 参考侧 **4/4 配置 PASS**（gfortran i4/i8 + ifort i4/i8）；变体**不含 KIND** ⇒ **ifort-portable**
  —— 这正是它与 base 的区别（base 用 `selected_char_kind('ISO_10646')`，ifort 返回 -1 ⇒ 参考本身编不过）。
- 自检走 stdout（`PASS [xyz] len=3` / `FAIL` + `call exit(1)`，`call exit` 是仓内既有模式）。
- **HEAD 红（直测）**:`error: '_f2c_retbuf_catjoin' was not declared in this scope`；
  生成物 `F2C_ABI_MODULE(...catjoin)(_f2c_retbuf_catjoin, 0, _f2c_retbuf_catjoin_0.data(), ...)`。
- **WIP 绿（门禁判词）**:变体 4/4 配置 PASS；生成物 `_f2c_retbuf_catjoin_1 = retbuf(len(x)+len(y)+len(z))`，长度传 `.size()`。

**判别力**:变体的红宽 ⊂ base 的红宽（base 有转译器红 + 参考红两种，变体只有转译器红）。
它拒绝按 `//` 算子拼写、按 CHARACTER KIND、按"实参是变量"判别的**代理修**。
⚠️ **诚实的边界**:上表"代理修 × 变体红"是**读码推断**，未真的实现三种代理修去跑；已实测只有
"HEAD 红 / 权威修绿"两行。

**回归门（WIP 在树，全量 test.py run）**:Test 1754 / PASS 1722 / **DIFF 0** / FAIL 3 / Skip 29；
Convert 64/64；Unit 142/142。3 个 FAIL **全部**来自 HEAD 的 `gap:` 提交 `10c1ba50` 里三个无 fix 的红测试
（`module_type_component_missing_header`、`preproc_trailing_endif_dropped`，以及本 stem 自身的 ifort 参考失败），
**非 WIP 引入**。即 WIP **零新增失败、零变更 DIFF**，并把 base 从"gfortran 也红"推成"gfortran 绿"。

**钩子**:pre-commit 全过（scratch-debris、ruff、vulture、bandit、import-linter 4 kept、mypy 117 files 无问题、TYPE_CHECKING）。
**遗留（非本提交缺陷，已记录待裁）**:`check_no_scratch_debris.py` 的后缀表不含 `.i90` —— 根级 cpp 预处理产物
（`gap_char_nested_concat_result_buffer.i90`）逃过第 0 关。已手工删除；**是否补进后缀表待用户定**。

### P7 [审计｜测试迁移] unit 阶段按"断言"重新分类 —— 142→110 文件，108s→30s
**性质**:测试分类纠正,非 src/ 改动。判据是**最后一条断言在断言什么**,不是机制、不是目录。
**执行**:3 批(严格按耗时降序),每批独立复核 + 全量门禁。

**结果**:
- `tests/unit` **142 → 110 文件**;unit 阶段窗口 **≈108.8s → ≈30s**(其中跑转译器的仅 18.6s,其余为纯 py + 每文件进程开销)。
- 迁移去向:断言生成文本 → `codegen_check(_multi)`;断言运行输出 → `e2e_single/multi`;断言脚手架 → `scripts_v2/tests/`。
- 删除 5 个已被更强测试完全覆盖的 unit 文件(如 `test_use_rename_alias_is_not_shadowed`,断言已在 ccm×2 + e2e_multi)。
- 全量门禁 3 次,均 **0 DIFF、零新增失败**。

**两条"计划前提已过期"(读断言纠正,非执行疏漏)**:
- `test_generic_max_min_by_type`:`35bdc078` 已把判定迁成**值**型 e2e(更强),断言原文里已无生成文本;
- `test_module_param_model_inquiry_inlined`:`0ccc9bdc` 已迁 `e2e_multi/module_param_model_inquiry_inlined/`,残留是 `ctx` 内部断言。
⇒ **这两条说明"按机制/按目录"的清单会过期,必须每次重读断言。**

**保留在 unit 的硬阻断(目标类表达不了)**:
- `test_codegen_determinism`(跨 `PYTHONHASHSEED` 字节比对,四类皆无)、`test_efficiency_guards`(**Python** 性能计数,`tests/perf/` 只收 Fortran 探针)、
- `test_decl_kind_selector_not_a_variable`(判词在**诊断列表**,生成文本字节不变 ⇒ codegen_check 会变成"不能失败的检查")、
- `test_dummy_name_is_not_a_procedure`(夹具需**子目录**,runner 判转换成功的 glob 非递归)、`test_local_kind_parameter_shadows`(`--multi` 合并丢失 per-file 边界)、
- `test_read_star_unit_is_input_unit`(e2e 把 stdin 设 `DEVNULL`)、`test_gap_etime_function_form`(参考在 i8 编不过,gfortran `ETIME` 要 kind-4 vs `-fdefault-real-8`)、
- `test_same_named_unit_scope` / `test_fwd_decl_no_default_arg`(两个同名**顶层**单元,链接必然 `multiple definition`)、`test_common_block_and_procedure_may_share_a_name`(gfortran 参考链接后**运行 SIGSEGV**,rc=139,无 golden)、`test_list_directed_d_exponent`(gfortran 对坏整数**直接 abort**,无 golden)。

**新发现的潜伏缺陷(未修,`src/` 本轮禁改;列为 `gap:` 候选)**:
一个单元**同时 `USE` 那个同名模块**且把该名声明为 `EXTERNAL` 时,生成的 `caller.cpp` 取到**错误的头**
(`#include "laxisnanx.h"` 模块头,而调用写作 `F2C_ABI_PROC(sisnanx)(…)` ⇒ `'sisnanx_' was not declared`)。
最小复现 3 文件(caller `USE LA_XISNANX, ONLY: LA_ISNAN` + `EXTERNAL SISNANX`;模块侧返回 `.TRUE.`;顶层同名返回 `.FALSE.`;
gfortran 接受并跑出 `EXT=F`)。无 `USE` 时 include 正确。**待下一批 `gap:` 提案例。**

### P8 [gap 提取｜已提交 0c78b9da] USE + EXTERNAL 同名 ⇒ 取错头
**缺陷(转译器内部权威上的 bug)**:一个单元**同时** `USE` 某模块**且**把同名物声明为 `EXTERNAL` 时,
`caller.cpp` 取到**模块的头**(`#include "laxisnanx.h"`),而调用发成 `F2C_ABI_PROC(sisnanx)(…)`
⇒ `'sisnanx_' was not declared in this scope`。无 `USE` 时 include 正确。
**夹具**:`tests/e2e_multi/use_and_external_reaches_the_external_header/`(caller 带 `USE ... ONLY: LA_ISNAN` + `EXTERNAL SISNANX`,
模块同名过程返回 `.TRUE.`/mangled,顶层同名返回 `.FALSE.`/`sisnanx_`)。
**实测**:参考 4/4 配置 PASS(`EXT=F` `MOD=F`,证明绑到顶层);alforce 4/4 配置 **CPP_BUILD_FAIL**;
**对照**(`external_declaration_reaches_the_top_level_proc`,同形状但**无 `USE`**)**PASS** ⇒ 判别轴 = 那句 `USE`。
**门禁**:FAIL 3→4(即此新红测试),**0 DIFF**,unit 118/118,convert 74/74。

### P8a [否证｜不可提交] gap_etime 不能作为合法红测试
**曾被列为候选,实测两条硬阻断:**
1. **参考在 i8 编不过**:i8 配置**也开 `-fdefault-real-8`**(`runner.py:560` `if int8: -DREAL8=ON`),
   夹具 `REAL TARRAY(2)` 变 8 字节,而 gfortran `ETIME` 内建**要实参 kind-4** ⇒
   `Generic function 'etime' is not consistent with a specific intrinsic interface`。(写 `REAL(4)` 可修编译。)
2. **运行期不变量在 harness 的 `-O3` 下失败**:**不是时钟粒度** —— 汇编实测编译器把**读 `TARRAY` 重排到
   `call _gfortran_etime` 之前**(`-O0` 相反);`ETIME` 实参无 `INTENT(OUT)`,别名分析看不到它会写实参,
   `-finit-local-zero` 把那次未初始化读钉成 `0` ⇒ `T1 ≠ TARRAY(1)+TARRAY(2)`。**加 `volatile` 即恢复**。
   ⇒ 该夹具依赖**实现约定**,`-O3` 下不被尊重 ⇒ 参考**不满足自己的断言** ⇒ §10 不满足。
**诚实边界**:重排与 volatile 两条为实测;**为何恰是"`-O3`+这组 flag"触发**未追到别名分析层,不宣称已完全解释。
**结论**:gap_etime 留 unit(裸 `gfortran`,≈`-O0`,不重排),**不提交**。

### P9 [审计｜只读] 本轮 --fix 的 10 个 fix 提交根因审计 —— 10/10 权威,无一代理

**范围**:`e8dd7f51..HEAD` 的 10 个 `fix:` 提交(本轮 `--fix` 连续产出)。
**方式**:3 个只读子代理各读 `git show <sha>` 全 diff + 对应 `tdd_log` 根因段 + 周边权威/消费端代码;
监督者对**可廉价复核的事实**做了独立复核(下表 `✓`)。**未复跑任何测试**(子代理被禁;与并发门禁纪律一致)。

**总判词:10 条落点全部在语义权威,无一是代理/症状修复。** 无 `if name == "..."`、无 `.render()` 判等/包含、
无 ABI 名前缀匹配、无裸运行期类型名、无新建 sidecar 重建符号表已知事实(#8)。每条都配了入库的
`*_variant` 判别测试(否证该案例"最显然的代理修法")。

| sha | 案例 | 权威判定 | 依据(权威结构) | 复核 |
|---|---|---|---|---|
| `ffd44c54` | gap_keyword_dummy_name_unescaped_in_extent | ROOT-CAUSE ×2 | ①拼写=符号表 `cpp_name`;②数组表示=`owning_descriptor` 落在 `_wrap_array_types`(声明层) | audit |
| `6c461741` | gap_module_type_component_missing_header | ROOT-CAUSE | `collect_named_type_names` 补 `CppTemplateType/Pointer/Reference` 的结构化字段;include 规则补结构体成员 | ✓半 |
| `bc394121` | gap_preproc_trailing_endif_dropped | ROOT-CAUSE | parser 顶层指令"附着于后继单元"规则缺**尾端点**,补 `_flush_trailing_directives` | audit |
| `9ec6dd84` | use_and_external_reaches_the_external_header | ROOT-CAUSE | include 改读**与发射点同一权威**:符号表 `is_external`(键控 `lookup_in_key`) | audit |
| `2597087c` | gap_pointer_dummy_merged_scope_shadow | ROOT-CAUSE | `_wrap_f90_pointer_types` 由 `gs.items()`(合并视图)改 `items_each_scope()`(逐单元) | audit |
| `e6d4b5c3` | gap_char_result_buffer_undeclared | ROOT-CAUSE | 读**既有** `CHARACTER_RESULT_INTRINSICS` 权威;`_hir_is_call_free`→`_hir_is_repeatable` 改名彻底 | ✓ |
| `372ed64b` | gap_intrinsic_module_constant_arg_by_ref | ROOT-CAUSE | 三个单元常量**移入既有** `INTRINSIC_MODULE_CONSTANT_VALUES`;删 io_hir 硬编码 `"5"/"6"` | ✓半 |
| `dce1b007` | gap_component_pointer_target_raw | ROOT-CAUSE | 形状谓词→语义谓词:读派生类型**成员声明表** `cpp_type` + 符号表(经 `KIND_SCALAR_PTR`);runtime 分 `=>`/`=` | audit |
| `529b675b` | gap_pointer_component_assign | ROOT-CAUSE | 补标准允许的指针-指针对重载进**定义 `associated` 含义的重载集** | ✓半 |
| `4b71abad` | gap_select_case_temp_crosses_label | ROOT-CAUSE ×2 | C++ 花括号规则在 emitter(**唯一** `case N:` 输出点 `emitter.py:455` ✓);write.h 消费**既有** trait 集 | ✓ |

**监督者独立复核通过的事实**(与子代理结论一致):`_hir_is_call_free` 全 `src/` 零命中(改名彻底);
`decl_resolution.py` 多处已用 `items_each_scope`(改动与既有约定同向);`emitter.py:455` 是唯一 `case` 发射点;
`write.h:1630-1635` `is_fstring_dyn` 对 `fstring_dyn` **与** `fortran_char` 皆真(故 C 的"注释低估覆盖"成立);
`module_use_pass.py:1394 _collect_member_structs` 确实仍只下钻 `CppNamedType+CppArrayType`(A 的平行落点成立);
`cross_file.py:288` 确实消费被加宽的 `collect_named_type_names`(且该文件不在 `6c461741` 的改动内);
`io.h:42-44` 的 `error_unit/output_unit/input_unit` 现在**只剩注释提及**(B 的孤儿成立)。

#### 遗留/待跟进(子代理提出,按是否可作红测试候选排序)

- **L1 [中｜平行落点未同步]** `src/passes/module_use_pass.py:1394 _collect_member_structs` 是
  `collect_named_type_names` 的**私有镜像**,仍只认 `CppNamedType+CppArrayType` ⇒ native(未转换)侧
  "缺席模块派生类型成员" 的同一缺陷仍在(`6c461741` 只修了转换侧)。**同根因第二发射点** ⇒ 建议补判别变体
  (native 模块 struct 含 `allocatable type(ta) :: x` 成员)。✓已复核镜像确实更窄。
- **L2 [中｜同语句第二拼写]** `dce1b007` 保留了 `_lower_data_ptr_assign` 里 `tsym.is_f90_pointer: p = q` 分支;
  注释称它是"本规则不认领的形状",但若将来有标量形状落到此,会复活修复前 `p = q`(拷贝)语义 —— 同一条
  Fortran 语句的**第二条拼写**。建议钉死不可达(断言)或并入 `bind_ptr`。
- **L3 [中｜判据完整性无强制]** `4b71abad` 的 `_case_body_declares` 只看 CASE 体**顶层**语句,完备性依赖
  一条**无机制强制**的不变量("会嵌套 body 的语句都自带花括号");`_emit_where_chain`(`emitter.py:988`)
  疑似有一条**不加花括号**的 else 路径 ⇒ 将来新增不带括号的嵌套语句时判据会**静默失效**。(该 else 路径
  未逐行复核,列为待验。)
- **L4 [中｜消费者会踩]** `HirExpr.cpp_type`(`src/hir/nodes.py:1035` 文档称"Fortran 语义类型,不编码
  emission-form")与成员访问实际记录的 **C++ 表示类型**(`scalar_ptr<...>`/procedure designator)**不一致**;
  `dce1b007` 读的是实际持有答案的字段,但下一个消费者会按文档误判。
- **L5 [中｜未覆盖的对称性洞]** `e6d4b5c3` 的 `_is_char_intrinsic_value` **不排除数组实参**,而其兄弟读者
  `expr_type_resolution._character_intrinsic_type` 特意拒绝数组实参(避免秩-1 结果按单字符定宽)。可达性未验。
- **L6 [低｜本改动孤儿]** `372ed64b` 后 `src/runtime/io.h:42-44` 三个 `constexpr` 已无引用者(✓已复核);
  按 §3"清理自己造成的孤儿"应移除,或明确其唯一去向。
- **L7 [低｜重复推导]** "module 变量→名字集"(`_module_var_names`)在 `decl_resolution.py` 出现两份;
  "value 先 ref 后"的两段式在 `io_hir`(新)与 `expr_hir:1444`(旧)各一份;均属同一推导两处复制,可提 helper。
- **L8 [低｜注释与代码不符]** `cross_file.py:309-312` 注释称 `sc.used_modules` "累积宿主模块",代码
  却**按单元重赋值**;`write.h` 新注释把 `is_fstring_dyn` 只描述成 `retbuf`(实际含 `fortran_char`);
  `529b675b` 的 fixture 头注释仍声称覆盖两个缺陷(其一半已由 `dce1b007` 修)。
- **L9 [范围诚实｜提示读者]** `ffd44c54` 标题像"名字转义"(DIFF),实含**表示统一 + runtime 接口**;
  `owning_descriptor` 仅对**内建元素类型**生效(CHARACTER/派生类型局部可分配仍 `f2c::arr`)——是"部分规则"。
  `372ed64b` 只修了内建模块常量的一半,`IEEE_QUIET_NAN` 等同族仍是运行时对象(另一更大根因,未在条目内)。

**⇒ 对红测试(任务#107)**:L1 最明确(同根因第二发射点,可提 `gap:`);L2/L3 宜先写**钉死不可达/完备性**的
断言(非新缺陷);L5 需先实测可达性。**本批 10 条 fix 本身已由 run 修掉,不作红测试。**

### P10 [审计｜只读] `37a2e781` gap_char_func_result_name_in_body —— ROOT-CAUSE ×2

**范围**:`37a2e781`(fix,2 文件)+ `0b601773`(其判别变体)。**方式**:监督者读全 diff + `tdd_log`
根因段,并独立复核其中心论点(下表 `✓`)。**未复跑测试**(与 P9 同纪律)。

**判词:ROOT-CAUSE(两半各自成立)** —— 与 P9 同形:把调用点"自行拼名"改成读**引用侧权威**。
- **半①`src/lowering/stmt_hir.py`**:结果缓冲区实参由 HIR 裸名 `stmt.target.name.lower()`(发 `res.data()`,
  而函数头声明 `_ret_quad_`)改为 `lower_expr(stmt.target)` 的答案 —— HIR 名→C++ 标识符的**唯一权威**
  是引用侧 `_lower_variable`(经 `_ret_var_name` 覆盖 RESULT/函数名/ENTRY,经符号表 `cpp_name` 覆盖普通变量)。
  同一语义两处拼法,只有引用侧是权威;调用点重抄一份映射即平行路线。`isinstance(tgt, CppVariableRef)`
  是**结构化**判据,非名字特判。✓
- **半②`src/lowering/expr_hir.py`**:运行期长度的 CHARACTER 实参(非本单元哑元,如假定长度结果视图)的
  隐藏长度槽由字面量 `0` 改为 `.size()`。**独立复核**:语句形式 `abi/call_lowering._wrap_char_star_lvalue`
  对同类实参确实发 `.size()`(数组元素走 `CppMethodCall(method="size")`,简单量走 `"<safe>.size"`)——
  两种调用形式的答案由此对齐(此前 `0` 使被调方按零宽绑定)。✓
- **红旗**:**none**。无 `==` 名特判、无 `.render()` 判等、无 ABI 前缀匹配、无裸运行期类型名、无新 sidecar。
- **变体**:`gap_char_func_result_name_in_body_variant.f90`(去掉 `result(res)` 子句⇒结果名==函数名,
  `ctx.result_name` 为空 ⇒ "只判 `lhs_name == result_name`" 的代理恒不命中;`pair = join2(pair,'')`
  使结果名**又是写目标又是读实参** ⇒ 单条规则修不了两侧)。✓

**遗留/待跟进**:
- **R1 [低｜两处构造同一答案]** 语句形式简单量分支发 `CppFunctionCall(name="<safe>.size")`,表达式形式
  新分支发 `CppMethodCall(method="size")` —— 文本同一,节点构造两种;因分处 abi 与 lowering 两模块,
  不可共享 helper,属可接受。读者勿以为二者是同一条路。
- **R2 [低｜范围外保留]** `stmt_hir` 的 `else` 分支对**非** `CppVariableRef` 目标(OPTIONAL 数组哑元的
  `CppPtrDeref`)保持历史拼写 —— 日志实测:`lower_expr` 取 `None` 会把原本**大声失败**(`result_slot`
  无匹配重载)变成**静默 SIGSEGV**,故保留。OPTIONAL 场景超出本条,未处理,属诚实留边界。
- **R3 [低｜形式对称]** `.size()` 分支现在覆盖该类**全部**运行期长度非哑元实参;已由 base(嵌套调用)+
  variant(结果名轴)两轴覆盖,无第三轴变体。

**⇒ 对红测试(任务#107)**:本条**已由 run 修掉,不作红测试**。

### P11 [审计｜只读] `f11edcc1` gap_local_char_param_concat_undeclared —— ROOT-CAUSE(8 文件全域)

**范围**:`f11edcc1`(fix,8 文件/687 插入)+ `e34542c9`(判别变体)。**方式**:只读子代理读全 diff + `tdd_log` 根因段
+ 上下游权威代码;监督者独立复核**可廉价核实**的关键事实(下表 `✓`)。**未复跑测试**(与 P9/P10 同纪律)。

**判词:ROOT-CAUSE** —— 根因是**权威缺域**,不是判据偏移:CHARACTER 常量表达式是合法 Fortran 常量
(F2018 10.1.12),而常量权威 `hir/const_expr.py` 只实现 INTEGER 域、渲染权威 `param_expr.py` 覆盖
INTEGER/REAL/LOGICAL/COMPLEX/HOLLERITH —— **合法输入无规则可答**,`//` 落到整数算子集外返 None ⇒
折叠失败 ⇒ PARAMETER 不物化 ⇒ 使用点悬空。修的是"缺的那条规则"。

**落点(全部在定义该行为的结构上)**:
- `hir/const_expr.py`(HIR 常量权威):新增 CHARACTER 域 `character_constant_value`;抽出**唯一**名字解析
  `bind_named_constant` 两域共用(同一 rename 解引用 / 同一环检测 / 同一 innermost-first);`CHAR·ACHAR`
  键在 **Fortran 内建名**(`CHARACTER_RESULT_INTRINSICS.get(name.upper())`)—— 避开铁律①(不键在 C++ 运行期名)✓。
- `param_expr.py`(渲染权威):`//`/CHAR/ACHAR/字面量三处**委托** `hir.const_expr`,无第二份折叠;`_DictScope`
  是既有 `param_values` 的只读视图(非新 sidecar)。
- `type_mapping.py`(字面量拼写权威):一份转义器 + 逆读器,生产方与逆读器同规则;控制字节走三位八进制。
- `runtime/fortran_string.h`(SCAN 语义定义处):同宽单模板重载(N 绑两操作数)改 (ptr,len) 归一化 ——
  与紧邻 INDEX 既有做法一致。
- `hir/params.py` 抽 `is_parameter_decl`;`passes/{ast_to_hir,char_len_resolution,lower_to_cppir}.py` 消费同一权威。
- `ConstantScope` Protocol **未削弱** pass 门禁(门禁扫 `ctx.X`;Protocol 只放宽 mypy 形参类型);新读的
  `module_rename_map` 已进 `requires`,键 `(file_id, unit)` 与生产键逐位一致 ✓。

**红旗**:**none**(四项代理形态逐条核对为空;无新 ctx 字段/sidecar)。

**遗留/待跟进(已复核者标 ✓)**:
- **S1 [中｜越界语义顺带改 + 无测试 + 注释自相矛盾 + 兄弟不一致]** SCAN 的 set 语义由 `len_trim()` 改为
  **完整声明长度**(`_slen(fstring<N>)=N` ✓),据 F2018 16.9.168 这是**对的**(基线使 `SCAN('ab cd',' ')` 错答 0);
  但 (a) 本 gap 与变体的 set 均无尾空白 ⇒ **不被任何测试覆盖**;(b) 同一 hunk 新增模板注释称"set is taken
  TRIMMED"与 `_scan_n` 注释自相矛盾;(c) **兄弟内建 `verify`(2389 行)仍 `set.len_trim()`** ✓ ——
  SCAN 与 VERIFY 从此对"set 是否去尾空白"**不一致**。建议:修矛盾注释;VERIFY 同族缺陷另立条目。
- **S2 [中｜文本中介伪造符号,设计最脆环]** `_DictScope._symbol` 把 `param_values` 里的**渲染后 C++ 文本**经
  `cpp_literal_payload` 读回再 `fortran_literal_text` 重拼成 Fortran 字面量交回求值器;读写对无损(故结论正确),
  但任何一位转义器改动都会同时影响它。
- **S3 [中｜静默错宽类未关闭]** 折叠失败仍静默:声明落 `f2c::fstring<0>`(存不住/印不出)而非报错。作者已披露
  `character(len=*), parameter :: c = achar(233)` 修复前后**都**产 `fstring<0>`(`_is_default_char_code` 上界挡在
  通道外);同处 doc(2186-2198)自称正是它阻止 `fstring<0>`,与该残留**直接冲突**。
- **S4 [低｜环引用与未命中被合并]** `bind_named_constant` 用 `return name, None` 同时表示两者;一个名为
  `int64/real64` 的**局部** PARAMETER 若被环引用,现在会解析成 ISO_FORTRAN_ENV kind 值而非 None(极窄行为变化)。
- **S5 [低｜消费者侧调用而非唯一生产方]** `_param_init_text` 规则在 type_mapping(对),却在 lowering 三处逐点调;
  理由之一是既有 `lower_to_cppir._fortran_to_cpp_string`(419 行,局部转义器**不**转义控制字节 = raw 字节真源)未被收编。
- **S6 [低｜文档/常量小疵]** `const_expr.py:156` 写"0..255"而 `:232/:241` 写"127" ✓(同文件两处 docstring 互相打脸);
  `is_parameter_decl` 仅 2 处采用,`param_collect/save_param/module_use/kind_resolution/symbol_collector/ast_to_hir`
  仍各自拼写该判据(部分统一)。

**⇒ 对红测试(任务#107)**:S1 最明确 —— SCAN 的 set-不修剪语义**改了却无测试**,且兄弟 `verify` 不一致,
可提一个 `gap:`(VERIFY 家族)钉住"set 含尾空白时 VERIFY 也应视其为成员"。**本条 fix 已由 run 修掉,不作红测试。**
