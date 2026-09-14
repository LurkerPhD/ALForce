> **STATUS: v1-era reference document.**
> Recovered from branch `module_unify` (it is not on this branch). Written against
> R18 `435bec23`; the code it describes (`src/passes/module_use_pass.py`) is
> byte-identical to this branch's, so its line numbers were **re-verified against
> `module_unify_v2` on 2026-09-12** and still hold.
> Design sketch. Its four `[待验证]` items are answered at the bottom:
> #1 and #2 verified SATISFIED on 2026-09-12; #3 and #4 remain open.

# Phase 1.2 设计草图：module 元数据单一权威

> **状态：草图，待实验验证**（`docs/phase1_module_survey.md` 是事实基础）。
> 标 `[待验证]` 的条目必须先用最小实验确认，不得直接实施。

## 核心洞察

Path B（`_scan_module_file` 1095–1320）**本就 re-lex + re-parse 源文件**（1137–1139 用 `FortranLexer`/`FortranParser` 得到 **AST**），只是随后**手写了一套 AST→元数据 的推导**，与 Path A 的 HIR 推导平行重复。

因此"单一真源"**不需要新的前端**，只需把这段已产出的 AST 喂给 `ast_to_hir` 得到 **HIR**，然后复用 **Path A 的一套推导**（`_collect_module_vars` / `TypeDeclPass` / `_build_converted_module_exports`）。即：

```
目标：
  Path A（本文件已转换）  ─┐
                            ├─→ 同一套推导（HIR → module 元数据） ─→ `_record_external_module_imports`（唯一 schema）
  Path B（外部原生 module）─┘        ↑
                              输入 = ast_to_hir(foreign source)
```

**推导唯一、输入两源、发射各异**：原生 vs 已转换的差别只体现在**发射**（`F2C_ABI_MODULE` 修饰符号 vs 原生 extern），不体现在推导。

## 为什么这样切

- B 的重复代价正是测绘指出的：两套导出集遍历、两套长度/kind 求值器、两套 import 谓词、`param_values` 折叠表只有 A 有（D4）——全部因为 B 走的是**另一套 AST 推导**而非共享 HIR 推导。
- B 的两个实测缺陷 **D1**（module 作用域 kind 符号缺失）、**D6**（忽略 per-file `-i`/`-r8`）都是"B 手写推导不完整"的直接后果 → 共享推导后**自动消失**，无需单独修。
- **D2**（原生 module 派生类型延迟形状）：共享推导后由 `_record_module_var` 314–331 统一处理，天然覆盖。

## 必须保留的（有意 ABI，不得并入推导）

推导可统一，**发射/布局规则不可统一**：

- **ABI-1**：外部原生 module 的结构体布局须 `mixed_build=True`（714–721 理由）→ 共享推导时须**按消费者传参**强制该布局，而非用 Path A 的 per-file flags 默认值。
- **ABI-2**：PUBLIC → `F2C_ABI_MODULE(mod,var)`、PRIVATE → 文件级 `static`，权威是**可见性**而非"是否转换"（`lower_to_cppir.py:1279–1302`）。
- **ABI-3**：PARAMETER 取址非对称（同 TU 可寻址 static / 跨文件内联字面量）。
- **ABI-4**：`_normalize_param_lit_type`（声明存储类型定宽度）。
- **ABI-5**：延迟形状标记 = 描述符语义。
- **ABI-6**：PRIVATE 永不 extern。

## 待验证清单（实施前必做）

1. `[待验证]` `ast_to_hir` 能否在**非本文件**的 module 源上独立运行（缺 `ctx.file_flags`、缺全项目符号表时是否退化）？→ 最小实验：对 `tests/e2e_multi/gap_derived_type_use_imported_kind` 的原生 module 跑 `ast_to_hir`。
2. `[待验证]` Path A 的 `_collect_module_vars`/`TypeDeclPass` 是否依赖"该文件也在被转换"的上下文（如 `hu.file_id` 需在 `ctx` 注册）？
3. `[待验证]` 合并后能否**逐字节复现**现存 A/B 平价对的输出：
   - `gap_char_len_inquiry`(B) vs `_2`(A)
   - `gap_derived_type_use_imported_kind`(B) vs `_variant`(A)
   这是**回归判据**：合并前后这些 CHECK:HAS 断言必须不变。
4. `[待验证]` 性能：B 目前 re-parse（便宜）；改走 HIR 是否显著更贵？若贵，是否可缓存 foreign-module HIR（按 file_id）？

## 风险与止损

- 改动面大（`module_use_pass.py` 核心 + 可能的 `ast_to_hir` 复用）。**按用户止损规则**：出现 FAIL/DIFF 先修，连续 3 次不成 → 删 commit 回绿态。
- 不删 `param_values`/`own_module_vars` 等共享权威（它们是正确设计，测绘 §3 已列）。
- **不引入新硬编码**：不得按模块名/变量名特判。

## 实施顺序（1.3–1.5）

1. **1.3 红测试**：先固定合并前的**一致性契约**——把 A/B 平价对 + D1/D2 的**当前**行为写成 CHECK 断言（D1/D2 若无测试，先补最能区分两路径的最小 `tests/gap_*.f`，验证其在**当前**基线下的实际表现）。
2. **1.4 实现**：Path B 改走 `ast_to_hir` + Path A 推导；删除手写 AST 推导（`_scan_module_file` 的推导段、`_ast_struct_*`、`_ast_param_init_to_cpp` 等），保留 re-parse 入口（若 HIR 化后仍需要）。
3. **1.5 全量 e2e + 门禁 4/4 + 交替测量**。
