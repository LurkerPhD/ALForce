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
