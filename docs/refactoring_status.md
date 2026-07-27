# DeepF2C 重构状态 — 2026-07-27

## 已完成

### 类别 P0 — 阻塞性（4/4 完成）

| 项 | 状态 | 说明 |
|----|------|------|
| P0-1 错误通道 | ✅ | `PassResult.success(diagnostics=)` + 管线聚合 + `dc.report()` + success-on-hard-fail 修复 |
| P0-2 validation 异常 | ✅ | 返回 `List[Diagnostic]` 替代 raise |
| P0-3 隐藏依赖 | ✅ | snapshot 逃生舱删除、`_local_data_inits` 死字段已删、`purge_ast` 机制 |
| P0-4 文档28→33 | ✅ | `pipeline_def.py` 文档 + 断言 |

### 类别 P1 — 高优先级（2/6 完成）

| 项 | 状态 | 说明 |
|----|------|------|
| P1-1 passes 构造 CppIR | ❌ | cray_fixup/common_data_init/blockdata_gen/common_lowering 仍直接 build + regex 匹配 |
| P1-2 lowering 做跨单元分析 | ❌ | expr_hir/equiv_hir/entry_hir 仍有遍历 `all_hir_units` |
| P1-3 lowering 类型推断 | ❌ | I-N 规则、`"f2c_real"` 兜底散落 stmt_hir/entry_hir/equiv_hir |
| P1-4 lowering CppIR 优化 | ❌ | 常量折叠 + alias dedup 在 expr_hir/equiv_hir |
| P1-5 CppIR Fortran 语义 | ❌ | CppWriteStmt/ReadStmt/CommonBlock + emitter `_c_fmt` + BLOCK-DATA 弱符号 |
| **P1-6** AST→HIR 迁移 | **✅** | **13 个 Phase 2+ pass 全部迁移 + `del parse_result` + purge 激活验证** |

### 类别 P2 — 中优先级（1/5 完成）

| 项 | 状态 | 说明 |
|----|------|------|
| P2-1 手工 mangling | ❌ | 14 处 `name + "_"` 绕过 `AbiTarget.mangle()` |
| P2-2 inline f2c::xxx | ❌ | lowering/emitter 中 52 处硬编码运行时字符串 |
| P2-3 flush 特判 | ❌ | `"flush"`/`"fortran_flush"` 3 处 ad-hoc 分发 |
| P2-4 lower_to_cppir 1283行 | ❌ | 上帝类内联构建 CppIR 节点，未委托 lowering/ |
| P2-5 _dump_debug_snapshot | ✅ | cherry-pick 已修复反转的过滤条件 |

### 类别 P3 — 低优先级（3/5 完成）

| 项 | 状态 | 说明 |
|----|------|------|
| P3-1 step6_generate 死代码 | ✅ | 已删除 |
| P3-2 print 绕过 DC | ❌ | hollerith_resolve / char_to_hollerith 仍有 `print()` |
| P3-3 except:pass 软失败 | ❌ | param_collect / symbol_collector / lower_to_cppir 仍静默 swallow |
| P3-4 死 DiagnosticCollector | ✅ | common_lowering 已清理；common_layout/cray_pointer_resolver 待检查 |
| P3-5 单测覆盖不足 | ✅ | 新增 `test_pass_diagnostics.py` |

---

## 剩余重构（按优先级排序）

### 阶段 B — Pass 元数据修复 + 死代码清理（~1-2 天）

```
□ B1: 决定 produces 语义（assign-only vs assign+mutate），写入 AGENTS.md
□ B2: 13 个 mutate-only pass 补 produces 声明
□ B3: DeclResolutionPass 读 param_globals 的隐藏依赖修复（移后或内联死块）
□ B4: 已删除 _local_data_inits → lower_to_cppir 中 2 处 if 死分支已清
□ B5: lower_to_cppir requires 修整（删 module_proc_map/entry_info，加 blockdata_inits/...）
□ B6: PassPipeline._validate_deps 增加拓扑序检查
□ B7: 2 个死 DiagnosticCollector（common_layout/cray_pointer_resolver）
```

### 阶段 C — Lowering 瘦身 + 分析 pass 创建（~7-10 天）

```
▸ P1-2: lowering 跨单元分析上提
  □ C1: 新建 CalleeSignaturePass → ctx.callee_param_types
  □ C2: 新建 EquivLayoutPass → ctx.equiv_layout
  □ C3: 新建 EntryReachabilityPass → ctx.entry_reach_sets

▸ P1-3: lowering 类型推断上提
  □ C4: I-N 推断全推至 ImplicitResolverPass/ParamTypeResolutionPass
  □ C5: 删除 lowering 中 8 处 I-N 判断 + 4 处 "f2c_real"/"f2c_integer" 兜底
  □ C6: 添加 E037 诊断（缺失类型 → fatal）

▸ P1-4 + P1-1: CppIR 优化 + post-lowering fixup 上提
  □ C7: 新建 src/cpp_ir/transform.py
  □ C8: 缩小 cray_fixup/common_data_init/blockdata_gen/common_lowering
  □ C9: 常量折叠 + alias dedup 移入 transform

▸ P2-4: lower_to_cppir 拆解
  □ C10: _lower_hir_decl/DATA-init/SAVE hoist 移入 decl_hir.py
```

### 阶段 D — 命名一致性 + 内禀函数中心化（~2-3 天）

```
□ D1: 14 处 name + "_" → emit_abi_func_name() / param_void_ptr_name()
□ D2: intrinsics.py 扩表（runtime_name + arg_wrapping）
□ D3: lowering/emitter 中 52 处 f2c::xxx 硬编码 → 查表
□ D4: 删除 expr_hir.py:626 死 strlen 分支
□ D5: FLUSH/FORTRAN_FLUSH 加入 intrinsics 表，删 3 处 ad-hoc
□ D6: 全仓 grep 断言防范 name + "_" 和 inline f2c:: 模式
```

### 阶段 E — CppIR 去 Fortran 化（~5-7 天，需 spike）

```
□ E1: CppWriteStmt/CppReadStmt Fortran 说明符 → 组合 CppIR 节点
□ E2: compiler/int_width/real_width → AbiTarget
□ E3: BLOCK-DATA 弱符号 → AbiTarget.should_be_weak()
□ E4: _c_fmt Fortran 格式语法 → C++ 运行时解析
□ E5: CppLiteral.lit_type 默认 "INTEGER" → "int" 或删除
```

---

## 快速参考汇总

| 阶段 | 问题 | 工作量 |
|------|------|--------|
| **B** — 元数据修复 | P0-3 残余 + 死代码 | 1-2 天 |
| **C** — Lowering/分析 | P1-1/2/3/4 + P2-4 | 7-10 天 |
| **D** — 命名/内禀 | P2-1/2/3 | 2-3 天 |
| **E** — CppIR 去 Fortran | P1-5 | 5-7 天（spike） |
