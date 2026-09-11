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
