> **STATUS: v1-era reference document.**
> Recovered from branch `module_unify` (it is not on this branch). Written against
> R18 `435bec23`; the code it describes (`src/passes/module_use_pass.py`) is
> byte-identical to this branch's, so its line numbers were **re-verified against
> `module_unify_v2` on 2026-09-12** and still hold.
> Fact base for the module-metadata dual-implementation (Path A vs Path B).
> Still accurate; use D1–D12 / ABI-1..ABI-6 as the divergence inventory.

# Phase 1.1 测绘：module 元数据双实现（唯一真源根因）

> 只读测绘结论，基于 R18 `all_pass`（435bec23）。主文件 `src/passes/module_use_pass.py`（1714 行）。
> 目的：为"合并为单一权威"提供事实边界。**只列事实与行号，不含修复方案。**

## 1. 两条路径

| | 路径 A（已转换 module） | 路径 B（保持原生 Fortran 的 module） |
|---|---|---|
| 入口 | `_collect_module_vars` 216–250 + `TypeDeclPass` | `_scan_module_file` 1095–1320 |
| 输入 | HIR（`hu.body` 的 `HirDeclaration`） | **重新 lex + 重新 parse 源文件**（1137–1139 `FortranLexer`/`FortranParser`） |
| 产出汇合点 | `_record_external_module_imports` 558–614（**唯一 schema 归一化器**） | 同左 |

关键更正：`_build_converted_module_exports`（1398–1504）**不是"形状桥接"**，而是**传递导出集遍历的第二套完整实现**（对应 B 侧 `_collect_external_module_vars._resolve` 702–780）。

## 2. 逐事实归属（同机制 / 重复实现）

| 事实 | A 推导 | B 推导 | 同机制？ |
|---|---|---|---|
| module 集合 | `run` 77–86（HIR） | `_index_roots` 671（文件系统遍历，first-wins） | 否 |
| 可见性 | `_var_visibility` @282 | `_var_visibility` @1212 | **是（唯一共享权威）** |
| 变量 `cpp_type` | `sym.cpp_type`（`ast_to_hir.py:1636`，按文件 flags） | `fortran_to_cpp_type(..., mixed_build=True)` 1232–1246 | 否 |
| kind 选择符 | `KindResolutionPass` + snapshot | **仅结构体成员**（`_ast_struct_kinds` 1353） | **分歧 D1** |
| CHARACTER 长度 | `CharLenResolutionPass` + snapshot | `_resolve_char_lengths` 790 | 否（两套求值器 D5） |
| 延迟形状 `(:)` | 标量**和**数组（314–331） | **仅数组**（1249–1264） | **分歧 D2** |
| PARAMETER 初值 | HIR 表达式 + 链式折叠表 1470 | AST 标量字面量+一元负（1523） | 否（B 更弱 D4） |
| 结构体 ABI 布局 | 仅 module_vars 可达者 `mixed_build=True` | **全部** `mixed_build=True` | 否（**有意 ABI-1**） |
| proc 签名 / INTERFACE / BIND(C) | `_collect_hir_interfaces` 306 | **缺失**（仅名字） | A-only |
| NAMELIST 组 | **两者皆无**（`namelist_resolve_pass` 只读 HIR） | 同左 | 都缺（D12） |
| 导出集传递性 | `_build_converted_module_exports` | `_collect_external_module_vars._resolve` | **否——重复遍历** |
| PRIVATE 导出过滤 | 1480 | 777–778 | 同谓词、重复代码 |

## 3. 手工对齐点

1. `_var_visibility`（253）——自述"可见性唯一语义权威"，三处调用（282 A / 1212 B / 1311 B）。
2. `derived_type_member_to_cpp_member`（`type_mapping.py:819`）——docstring 点名两个调用方。
3. `_record_external_module_imports`（558–614）——**唯一 schema 归一化器**，A/B 都汇入（508/546 vs 425）。
4. `_build_converted_module_exports`（1398）——自述（1407）为"B 侧的已转换类比物"，须手工保持语义一致。
5. `module_type_snapshots.sync_module_type_snapshots`（41）——显式一致性同步协议；另有第三个变体 `decl_resolution._sync_module_var_types`（294，复制整个 gs 类型，非仅元素类型）。
6. `param_values` 折叠表——A 构建（1470）传给 `resolve_hir_param_expr`；B 无对应。
7. `own_module_vars`——`lower_to_cppir.py:1297–1302` 构建；定义半（1330）与引用半（`expr_hir.py:721,973`）分属两处。
8. `ctx.external_struct_defs`——`_collect_external_struct_defs`（1052）产出，被 `cross_file.py:162`、`expr_type_resolution.py:143`、`lower_to_cppir.py:812` 消费。
9. `check_pass_metadata.py:27–33`——**唯一自动检查，且仅 metadata 级**，无法检测语义漂移。

## 4. 分歧点（漂移风险）

- **D1**：原生 module 的 `REAL(DOUBLE) :: x`（module 作用域 kind 选择符）在 B 中**静默按默认宽度**（`_ast_struct_kinds` 只覆盖结构体成员）。**无测试**。
- **D2**：原生 module 中**派生类型**的延迟形状 `TYPE(t), ALLOCATABLE :: x(:)`——`fortran_to_cpp_type(mixed_build=True)` 返回裸 `CppNamedType`，B 的 `isinstance(CppArrayType)` 守卫（1255）失配，标记不施加。现有原生 ALLOCATABLE 测试**全是内建类型**。**无测试**。
- **D3**：两套 USE-import 谓词——导出侧 `_use_imports_name` 1507 vs 单元侧 `_use_imported_names` 1624（后者含 external fallback 1637–1644）。定义 module 缺席时导入集可能不同。
- **D4**：PARAMETER 初值渲染——A 接受 `CHAR(13)` 等内建调用并折叠链式定义；B 仅标量字面量+一元负、**无折叠表**。
- **D5**：两套长度/kind 求值器（`char_len_resolution.py:291–340` vs `_eval_export_len_expr` 1001–1049）。文中互为镜像，实为两实现。
- **D6**：**按文件编译 flags**——A 用 `flags_for_file`（尊重 per-file `-i`/`-r8`），B 用全局 `ctx.int_width/real_width`（1134）。**无注释背书，疑为疏漏**（对比 D7 有注释）。
- **D7**：结构体布局规则——A 仅 module_vars 可达者，B 无条件。**有意 ABI 分歧**（注释 714–721）。
- **D8**：环处理——A `visiting` 不 memo（1420）；B `memo` 同时缓存 in-stack 与 missing（706）。今日输出等价。
- **D9**：`owner` 盖章顺序——两条路径独立编码，均"自身优先"。
- **D10**：`_collect_external_module_vars` 标注 `-> Tuple[Dict, Dict]`（618）实返 3 元组（658, 788）。
- **D11**：per-var info dict schema 分歧，仅在 `_record_external_module_imports`（607–614）下游归一。

## 5. 有意 ABI 分歧（**不得统一**）

- **ABI-1**：原生 module 结构体无条件 `mixed_build=True`（1134–1135，理由 714–721）：外部 module 结构体布局须镜像 Fortran ABI，与 session 模式无关。
- **ABI-2**：PUBLIC module 变量用 Fortran 修饰符号 `F2C_ABI_MODULE(mod,var)` 定义，PRIVATE 用文件级 `static` 裸名（`lower_to_cppir.py:1279–1302`）。权威是**可见性**，非"module 是否被转换"。
- **ABI-3**：PARAMETER 取址非对称——同 TU module PARAMETER → 文件级 static（可寻址）；跨文件/原生 module PARAMETER → 内联字面量、**无链接符号**（`_scan_hir_use` 510–548 vs 464–509）。
- **ABI-4**：`_normalize_param_lit_type`（1604–1622）——以**声明存储类型**而非字面量自身 kind 决定内联常量宽度（`REAL*8, PARAMETER :: ONE = 1.0D0` → `f2c_r8`）。A/B 共同调用。
- **ABI-5**：延迟形状标记 = 描述符语义（`is_assumed_shape` 标记原生链接符号是数组描述符而非平坦存储）。
- **ABI-6**：PRIVATE 永不生成 extern（`lower_to_cppir.py:1250–1259`），语义源于 F2018 8.4.1.2。

## 6. 现有测试锚点

**单测**（直接）：`tests/unit/test_module_visibility.py`（可见性 9 例 + W040 环检测 + 全流水线 wiring）；`tests/unit/test_gap_use_module_var_no_extern.py`（钉住 D3 external fallback）。
**无单测**：`module_type_snapshots.py`、`_scan_module_file`、`_build_converted_module_exports`、`_collect_external_module_vars` —— 仅 e2e 覆盖。

**A/B 平价对（现存双路径 harness）**：
- `gap_char_len_inquiry`(B) vs `gap_char_len_inquiry_2`(A)
- `gap_derived_type_use_imported_kind`(B, 多文件) vs `gap_derived_type_use_imported_kind_variant`(A, 单文件)——后者头注释明言"只补外部快照代理修复不了本 CHECK"，且"A stdout diff 无法区分两路径，生成的结构体成员类型是唯一可观测量"。

**结构断言机制**：`.f90` 源内 `C CHECK: HAS|NOT <pattern>` 指令，由 `scripts_v2/util/f2c_check.py:30` 解析。这是验证合并的**结构性**工具（例：`gap_derived_type_use_imported_kind_variant.f90:17` 断言 `HAS f2c_r8 x`）。

**未覆盖**：D1（原生 module 作用域 kind 符号）、D2（原生 module 派生类型延迟形状）。

---

## 7. 合并落地记录（2026-09-12，分支 `module_unify_v2`）

§1–§6 是合并前的事实底稿。合并已落地，本节记录**实际解决了什么**、**什么没有解决**，
以及**哪些结论需要修正** —— 后续阶段请以本节为准。

### 7.1 做了什么

Path B 的手写 AST 推导器（`_scan_module_file` 的旧实现，约 400 行）与
`F2C_MODULE_SCAN` 开关一并删除。原生 module 现在走**唯一推导**：
两阶段索引（先 parse 建 module→file 表，再把所有获胜文件 lower 进**一个共享
HIR context**）→ `_collect_module_vars` + `KindResolutionPass` +
`CharLenResolutionPass` + `TypeDeclPass`，最后归一成原来的 7-key schema。

**关键认知（合并的真正障碍）**：障碍不是"Path B 推导不完整"，而是
**Path B 同时承载了跨文件解析**（`module_sources` + `_resolve`）。
一个 kind 选择符的值可能在**另一个文件**（`mod_b` 写 `REAL(dp)`，`dp` 在
`mod_kinds`），所以逐文件推导折不出来 —— 这正是"直接换 producer"会让 D1 回退的原因。
所以必须两阶段 + 单一共享 context。

### 7.2 分歧点处置

| 分歧 | 处置 | 依据 |
|---|---|---|
| **D1**（module 作用域 kind 选择符） | **已修**，共享 context 可跨文件解析 | 红测试 `gap_native_module_scope_kind` |
| **D2**（派生类型延迟形状） | **已修**（前序提交） | 红测试 `gap_native_module_deferred_derived` |
| **D4**（PARAMETER 链式折叠） | **已修**，声明序折叠表 | 红测试 `gap_native_module_chained_param` |
| **D5**（两套长度/kind 求值器） | **已消除** —— 原生路径复用 `CharLenResolutionPass` / `KindResolutionPass` | — |
| **D6**（per-file flags） | **有意选择 B 的方向，见 7.3** | — |
| **D10**（`-> Tuple[Dict, Dict]` 实返 3 元组） | 已修（类型标注） | — |
| **D11**（per-var schema 分歧 / `_record_external_module_imports`） | **已消除** —— 单一 producer | — |
| ABI-1..ABI-6 | **保持不变**（有意分歧，未统一） | §5 |

### 7.3 需要修正的结论：D6 不是"疏漏"，是**有意的方向选择**

§4 把 D6 记为"疑为疏漏"。合并后原生 module 的宽度取 **session 全局**
（`ctx.int_width/real_width`），与 Path B 原行为一致。

理由：`module_sources` 目前是**一个全局 module→file 表**，一个原生 module 会被
**多个**转换单元共享。若按"定义它的那个文件"的 per-file flags 派生，则同一 module
从不同 using 单元看会得到**不同宽度** —— 那是自相矛盾的。

**二者只能选一**：
1. 宽度 = module 的**定义文件** flags，且 module→file 表按 (module, using-file) 区分
   （需要重做索引结构，不是小改）；
2. 宽度 = session 全局（现状）。

**已知残余风险（真实但当前不可触发）**：若同一构建里两个文件的默认宽度不同，
且原生 module 按 session 宽度派生，则它与**原生 Fortran 侧实际的存储宽度**不一致。
现状之所以安全，是因为语料里带 per-file 宽度 flags 的文件（`gap_compile_commands_per_file`）
**都不定义 module**（已实测）。legacy 路径有同样性质，**不是合并引入的回归**。

若要收紧，应作为独立工作项：让原生 module 的宽度取**其定义文件**的有效 flags，
并把 module→file 表按 using-file 区分。

### 7.4 新发现并已修的缺陷（合并暴露）

1. **共享 context 未继承 session 宽度**：裸 `PassContext()` 默认 int_width=4 /
   real_width=8，于是 `-i8` 下 `INTEGER` 推成 4 字节、`-r4` 下 `REAL` 推成 8 字节。
   这是**派生事实**层的错误（`common_layout` / `equiv_hir` 把 fundamental 的
   `.size` 当权威）。端到端当前不可观测（发射按 `name` 拼写），所以在派生层断言：
   `tests/unit/test_native_module_session_widths.py`。

2. **module→file 表记录了过程名**：索引曾记录**每个** unit 的 `name`，而
   SUBROUTINE/FUNCTION/PROGRAM 也有名字。若某文件先被遍历且含
   `subroutine foo`，它会**抢注** `foo`，于是另一文件里真正的 `module foo`
   永远找不到、导出被**静默丢弃**（已实测：去掉守卫后该 module 及其变量整体消失）。
   现只记录 `NodeType.MODULE`。

### 7.5 验收与语料核对

- **全量 e2e**：1549 tests / **1520 PASS / 0 DIFF / 0 FAIL** / 29 skip
  （合并前基线 1547 tests / 1518 PASS；新增 5 个单测 + 1 个 e2e）。
  注意：中途曾有 3 个 DIFF（`gap_use_transitive_module_var(_2)`、
  `gap_module_var_subscript_ref`）—— 见 §7.6，那是共享 context 的范围缺陷。
- **语料核对**（`tests/e2e_multi` + `e2e_single`，779 文件 / 182 module）：
  **0 个 module 丢失**。唯一在"单文件入口 vs 索引"间有差异的 18 处，**全部**是
  **必须**跨文件解析才能得到的事实（D1 类 kind 选择符、对他 module CHARACTER 的
  `LEN()` 查询、`INTEGER(LONG)`）—— 即索引**新增**的能力。

### 7.6 合并暴露的第三个缺陷：共享 context 的范围（本次最重要）

**现象**：共享 context 的 phase 2 曾 lower **索引到的每一个文件**。而索引会跨到
**兄弟目录**（module 可以与被转换单元并列，不在其下），于是"每个文件"是几千个
**无关 module**。Path A 的全局 module 作用域是**先声明先得**：

```
b_mod:                  integer :: x = 7
<另一个测试目录>:        real(8) :: x(4)
```
→ `b_mod.x` 被推导成 `CppArrayType(f2c_r8, extents=['(0)-(0)+1'])` ——
**一个标量整数变成了 8 字节实型数组**，于是生成的
`extern f2c_r8 F2C_ABI_MODULE(b_mod, x)[]` 读到垃圾（Fortran 读 7）。
3 个 e2e 抓到：`gap_use_transitive_module_var(_2)`、`gap_module_var_subscript_ref`。

**为什么 legacy 没事**：legacy 虽然也全树**查找**路径，但它是**按需逐文件**推导，
无关文件从不同处一个 context。所以这是**新设计引入的**缺陷，不是继承的。

**修法**：phase 2 只 lower 从被引用 module 出发、经 USE **可达的闭包**
（`_closure_sources`）。这是**正确性边界，不是优化**：闭包恰好是"符号必须互相可见"
的集合（选择符的值可能在 used module 自己 USE 的 module 里），闭包之外不可能影响结果。
闭包未覆盖的 module 仍可按需单文件解析（已有 docstring 记录其局限）。

实测：ARPACK deck 上单文件回退调用 **0 次**，0.9s。

### 7.7 教训（本轮三次"看着对、其实没做"）

同一类错误犯了三次，都是**代码看起来做了这件事、实际没有**，且都被测试而非阅读发现：

1. `except Exception: pass` 吞掉 resolver 失败 → 静默产出默认宽度（§7.4 的 W048）
2. `native = self._build_indexed(...)` 紧随一个未使用的
   `native: Dict[...] = {}` 标注 → **遮蔽**了闭包结果，每次查找都退回单文件路径
3. `_index_native_sources` 记录**所有** unit 的 `name`（含 SUBROUTINE）→ 抢注 module 名

**结论**：这三处的共同点是"错误的默认行为不报错"。凡是降级路径，都必须
**显式报告 + 让结果为空**，而不是继续产出看起来正常的事实。

---

## 8. 宽度显式化（2026-09-12，接续 §7 的模块合并）

### 8.1 背景：用户的问题

> "对于转换的 cpp，转换时就可以确定类型宽度，但对于 runtime，是否依然需要一个
> f2c_int/f2c_real/f2c_complex/f2c_bool 来自动根据预编译来切换宽度？"

**结论：不需要，且不应有。** 三条理由：

1. **它是类型别名** → `f(f2c_int)` 与 `f(f2c_i8)` 成为**重定义**；重载集照样翻倍，
   只是把翻倍藏起来（本轮就撞上 `pow(f2c_i8,int)` vs `pow(f2c_i8,f2c_i4)`）。
2. **ODR**：alforce 支持 per-file flags（D6），同一头文件在不同 TU 含义不同 →
   ill-formed，链接期未定义行为。
3. **把生成代码重新绑回配置**——正是本轮拆掉的东西。

**正确做法**：
- 宽度**可推导** → 模板（消除翻倍的唯一手段）；
- Fortran **语义固定结果 kind**（`LEN`/`FLOOR`/`CEILING`/`NINT`/位运算/PARAMETER 折叠）
  → **调用点显式写出宽度**，由**生成器**提供（它知道 `ctx.int_width/real_width`），
  例如 `f2c::floor<f2c_i8>(x)`。

### 8.2 为什么删掉别名会引发大范围失败

旧架构下 `-i8` 时 `f2c_integer` **就是** `int64_t`，于是：
- 所有按 `f2c_integer` 写的 runtime 重载**自动**成为 8 字节版本；
- `INTEGER*8` 与默认 INTEGER 是**同一类型** → 混宽调用**不可能出现**。

别名一直在**掩盖整个重载集缺口**。所以这不是零星 bug，是系统性工程。

### 8.3 本轮修复清单（全部由显式宽度暴露）

**A. 我自己引入的**（4 类）：漏 `import`（3 处）、`_nest_slice_loops` 用了没有的
`ctx`、`{w}` 占位符泄漏进生成代码、`f2c_arg` 对 prvalue 的**错误归因**（见 8.4）。

**B. runtime 重载集缺口**：`iadd/isub/imul/pow` 混宽；`real/abs/nint/dble/ifix/
max/min/max0/min0/mod/modulo` 的 8 字节形式；`any/all/count` 的 `f2c_l8`；
`cshift/pack/unpack` 的默认 kind 参数；`vector_subscript` 的 i8 索引；
`common_ref<f2c_l8>` 逻辑运算；`bit_*`/`ishft` 模板化；`floor/ceiling`/`LEN`/
`NINT`/`ICHAR`/`INDEX`/`LEN_TRIM`/`SIZE`/`COUNT`/`MAXLOC`/`MINLOC`/`IARGC`/
`IDNINT` 的结果宽度。

**C. 宽度静默截断**（最隐蔽）：
- `iostat_var::assign` 缺 8 字节分支 → **IOSTAT 静默不写**，读回初始值 0
  （11 个 i8 DIFF 的根因：`open_status` 报 0 而 Fortran 报 2/17）；
- `idate` / `itime` 硬编码 `f2c_i4*` → i8 下每元素只写 4 字节，高半为 0；
- `date_and_time` 的 VALUES 数组同类；
- PARAMETER 里的位运算按**字面量**宽度折叠（`NOT(0)` 得 2^31-1 而非 2^63-1）；
- 泛型接口与**定义赋值**的匹配器把 REAL 字面量硬编码成 `f2c_r4` →
  `-i8` 下选不中特定过程，**定义赋值被静默丢弃**（`v = r` 不调用 `vec_assign_real`）。

**D. 既有 bug（非本轮引入，但被显式宽度暴露）**：
- `_sync_common_layout` 的调用**写在属性循环内、INTENT 分支之后** → 无属性的
  声明永远到不了它。`COMMON /X/ A(100)` 后跟 `character*4 A` 时成员类型永远
  停在隐含 INTEGER。i4 下 `arr<int>` 靠指针→int 转换**吞掉字符串初始化**，
  错得无声；i8 下才编译失败（`hollerith_repeat`）。

### 8.4 一次错误的归因（教训）

`gap_module_char_array_len_arg` 的 SIGSEGV，我**先**归因于 `f2c_arg` 对 prvalue
取址悬垂，并加了"轮转槽"——**两处都错**：

- 绑定到引用参数的临时量**生存到完整表达式结束**，而完整表达式就是这次调用，
  所以 `&val` 在调用期间**始终有效**；
- 轮转槽把 `FIB(15)` 从 610 变成 **26**（按类型的槽被同语句的下一个 prvalue、
  以及**递归重入**复用），**比原 bug 更糟**——1 个崩溃换成 38 个静默错值 DIFF。

真因是 **`LEN` 返回 `f2c_i4`**：Fortran 的 `LEN` 返回默认 INTEGER（i8 下 8 字节），
4 字节对象交给 `void*` 哑元后高半是栈垃圾 → 巨型元素长度 → memset 越界。

**教训**：疑似生命周期问题必须先写**直接 micro-repro**；以及"runtime 侧的槽
永远不是这类问题的答案"（已写进 `f2c_arg` 注释）。

### 8.5 验收

- **runtime 零配置宏**：不带任何 `-D` 可编译；带旧宏（`F2C_INTEGER_IS_I8` /
  `F2C_REAL_IS_DOUBLE`）也无害（已实测 4 种配置）。
- 生成代码里的类型名恒为显式宽度（`-i4 → f2c_i4`、`-i8 → f2c_i8`，实测）。
- 单测 1059 passed。
- e2e：CPP_BUILD_FAIL **1248 → 0**，PASS **1163 → 1510**。

### 8.6 收尾：一个"能编译但静默错"的例子

`gap_read_int_array_format`（NASTRAN EXIO 惯用法：把格式字符 Hollerith 打包进
INTEGER 数组，再 `READ(U,FRMT)`）。它长时间"能编译"，但运行给出 `READ-FAIL 0 0`
—— 目标变量**没被写入**，而非报错。三个叠加的缺陷：

1. **元素索引用了 1-based 的 `operator()` 却按 0 起算** → 跳过最后一个元素并越界读。
   `f2c::arr` 同时有 `operator[]`（0-based 平坦访问）与 `operator()`（1-based
   Fortran 语义），**两者不可混用**；WRITE 侧解码器用的是 `[]`，READ 侧必须一致。
2. **元素宽度 ≠ Hollerith 字符数**：`4H(I4,` 打包进 8 字节元素，剩余是**空格**，
   按整元素读会把填充空格混进格式串（`(I4,    1X,F    6.2,...`），格式就解析不出来了。
   扫描应**停在首个填充/NUL**，全空元素不贡献。
3. **解码缓冲是局部变量，而 `read_builder` 持有借来的 `const char* fmt`**
   —— 解析发生在语句条目被读取时（wrapper 已返回），指针悬垂 → 静默零。
   改为 `thread_local`（与旁边的 `fixed_arr` 重载一致）。

**教训**：这三个缺陷都**不影响编译**。它们靠"把测试真正跑起来看输出"才发现，
而不是看编译是否通过。这也解释了为什么本轮反复出现"转换/编译全绿但 e2e 有 DIFF"。

### 8.7 阶段 3 清单在当前树上的复核（2026-09-12）

| 编号 | 清单状态 | 当前树实测 | 结论 |
|---|---|---|---|
| F4 `decl_resolution` 快照刷新 | "已改，待验证" | `_sync_module_var_types` + `sync_module_type_snapshots` 各司其职（前者整体替换布局，后者只换元素类型并保留形状） | **已闭合** |
| F8 用正则折叠 PARAMETER | 开放 | 无 `_substitute_unit_params`；折叠走 `resolve_hir_param_expr` 节点权威 | **已闭合** |
| F9a namelist 长度不符回退裸名 | 开放 | 无对应代码 | **已不存在** |
| F9b `io_hir._unit_str` 默认 6 | 开放 | `return "6"` 是 Fortran 语义（`*`→stdout），非降级 | **非缺陷** |
| F11 ENTRY 单元 PARAMETER 双重发射 | 开放 | ENTRY + 参数化 PARAMETER 走不到发射（H008 未类型化表达式） | **不可达** |
| F12 PCH 两处 | 开放 | 构建脚本内，非转换器 | **非转换器缺陷** |
| F13 `f2c_check` 语法 vs cmake | 开放 | 同一 `scripts_v2/util/f2c_check.py` | **已闭合** |
| F14 派生类型数组成员符号上界 | 开放，需设计 | 已有测试与修复 | **已闭合**（见 8.10） |
| #55 NAMELIST 直接输出文本格式 | 开放（纯外观） | 未复核 | 纯外观，低优先 |
| #56 跨单元 NAMELIST 组解析 | "已修？待复核" | 5 处解析代码在位 | **已实现** |
| harness cache 指纹漏洞 | 开放 | 指纹 = 源码 md5 + 生成产物 md5 + **runtime 头内容** md5 + 编译器 id；`MISSING-ARTIFACTS` 永不匹配 | **已闭合** |

**F14 已闭合**（见 8.10）；本表至此无开放项。

### 8.8 验收结果（`91e14e8f`，全量 e2e）

```
1551 tests: 1522 PASS, 0 DIFF, 0 FAIL, 29 skip
```

对照本会话起点：**1163 PASS / 1248 CPP_BUILD_FAIL / 31 DIFF** → **全绿**。

本会话 42 个提交（宽度统一），`all_pass` 之上共 58 个。

### 8.9 五道守卫（全部静态、全部证明过能红）

| 守卫 | 抓什么 | 证明 |
|---|---|---|
| `check_width_threading.py` / 单测 | 函数读 `int_width`/`real_width` 未绑定 | 上线即抓出 `operator_overload_resolve` 两处 |
| 同上（`ctx` 变体） | 函数读 `ctx` 未绑定 | 抓出 `_nest_slice_loops`（批量替换把参数改成了 `ctx.int_width`） |
| 同上（arity 变体） | 调用带宽度 helper 少传 | 抓出 `_walk_body` / `_resolve_assignment` |
| `test_runtime_width_paths_compile.py` | 8 字节宽度下重载缺失 | 还原 `bit_ior` 刚性形式即报与 e2e 相同的错误 |
| `test_parameter_renderer_*` | PARAMETER 宽度替换两次／未解析就发射／嵌套未传递 | 三个变体各自证明能红 |

**为什么需要它们**：本会话的失败分布显示，同一类错误反复出现在**不同文件、不同调用层**
（4 次"少传/改写宽度"），而且只在 e2e（约 22 分钟一轮）才暴露。静态守卫把反馈周期
从分钟降到秒，且不依赖记忆。

### 8.10 F14 闭合：派生类型成员的符号上界折叠

`derived_type_member_to_cpp_member`（`src/type_mapping.py`）只在**两个** bound 都是
数值字面量时才构造 extent：

```python
if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
    extents.append(str(int(hi) - int(lo) + 1))
```

于是 `a(1:4)` → `f2c_r4 a[4]`，而 `a(1:n)`（n 为 INTEGER PARAMETER）**不匹配任何
分支**，`extents` 保持空，成员**静默降级为标量** `f2c_r4 a`，而使用点仍按数组
下标访问。结构体被发射到 header 里，那里 `n` 不在作用域内，后续 pass 无法补救。

**修法**：mapper 增加可选 `resolve_bound(name)` 回调，由 `TypeDeclPass` 用
`ctx.global_symbols` 提供；折叠复用既有常量权威
`src/hir/const_expr.eval_kind_constant`，**不手写** `init_value` 解析——PARAMETER 的
`init_value` 是 HIR 表达式节点而非 Python 标量（首次尝试即栽在这里）。

只折叠**有已知值的 INTEGER PARAMETER**，其余保留原符号行为而不臆造数值，与
F2018 8.5.8.2 对 specification expression 的限制一致。

**验证**：新增 `tests/e2e_single/gap_derived_member_symbolic_bound.f90`，
四配置 4/4 PASS；**把 resolver 停掉即复现失败**（红测试性质成立）。单元 1065 passed。

**范围说明**：本次只修**成员形状**。把整个结构体成员数组传给数组值 intrinsic
（`f2c::sum(v%a)`）是**另一个** lowering 缺口——普通数组路径会包
`f2c::arr<T,1>(...)` 而成员路径不会；测试因此只用逐元素读写，确保钉住的是 F14
本身而非那个无关缺口。

### 8.11 任务 #8 闭合：USE 重命名别名经外部模块文本载体

**现象（红测试 `5b20c94f`）**：`use m, only: unit_out => iount_out` 同时用于
WRITE 单元号与普通表达式时，转换直接失败：

```
error[H008]: unit 'GAP_WRITE_ALIAS_MSG' contains an untyped expression
(HirVariable): ExprTypeResolutionPass left cpp_type=None
```

无别名的兄弟用例 `gap_write_unit_module_var`（`only: err`）**通过**——所以触发条件
是**别名**，不是"外部模块变量"本身。这条隔离是靠兄弟用例做的，不是靠阅读。

**根因**：`external_module_use` 按**本地拼写**（USE 语句里写的那个名字）建键——
`external_module_var_info` 的 docstring 明说了这一点，`hir_validation.py:172` 也正是
按本地名探测的。`_symbol_type` 是**唯一**的例外：它把上文的别名解包结果 `low`
（= 原始模块名）拿来探这张表，于是查不中 → 表达式无类型 → H008。

**修法（`c9b5deab`）**：探 `external_module_use` 用**解包前**的拼写
（`ext.get((name or "").lower())`）。符号表查找仍用解包后的原始名——两者服务不同
权威，不能混用同一个变量。

**产物验证**（生成树，非阅读）：别名只存在于使用单元作用域，Fortran 只为**原始名**
发链接符号，所以两边都必须落到同一符号：

```cpp
extern f2c_i4 F2C_ABI_MODULE(gap_write_unit_alias_mod, iount_out);
auto &unit_out = F2C_ABI_MODULE(gap_write_unit_alias_mod, iount_out);
f2c::write(F2C_ABI_MODULE(gap_write_unit_alias_mod, iount_out)), "hello via alias";
```

**同类排查（防止只修一处的假闭合）**：枚举 `external_module_use` 的全部消费点。
lowering 侧（`stmt_hir`/`expr_hir`/`unit_hir`/`call_hir`）一律经权威
`external_module_var_info` 并传本地名；另两处直接探测
（`expr_hir.py:3540` 的 `_capture_name`、`module_use_pass.py:171`）也都用本地名。
**`_symbol_type` 是唯一按原始名探测的**，故此类已穷尽。
