# 架构 — `PassContext` 契约

> 权威代码：`src/passes/infrastructure.py`（`Pass` / `PassContext` / `PassResult` /
> `PassPipeline` / `PassDependencyError`）。
> 强制测试：`tests/unit/test_pass_dependencies.py`、`tests/unit/test_pass_diagnostics.py`。

---

## 1. 四个类型

| 类型 | 定义 | 作用 |
|---|---|---|
| `Pass`（ABC） | `infrastructure.py:159-177` | 所有 pass 的基类 |
| `PassContext` | `:50-130` | 所有 pass 共享的状态（LLVM 的 AnalysisManager 角色） |
| `PassResult` | `:27-42` | `ok` / `output` / `diagnostics` |
| `PassPipeline` | `:200-411` | 顺序执行 + 依赖校验 |

---

## 2. `Pass` 的元数据

```python
class MyPass(Pass):
    name = "my-pass"                                       # 唯一名字,--stop-after 用它
    description = "..."                                    # 人类可读
    requires: Set[str] = {"semantic_builder", "abi_target"} # 我读的 ctx 字段
    produces: Set[str] = {"solved_program"}                # 我写的 ctx 字段
    optional = False                                       # 依赖不满足时,是否可跳过
    def run(self, ctx: PassContext, input_data: Any) -> PassResult: ...
```

（`src/passes/infrastructure.py:159-177`。）

### `produces` 的语义是 LLVM 式的 —— **就地修改也算写**

一个 pass 必须在 `produces` 里声明它写的**每一个**
ctx 字段 —— 无论它是**赋值**（`ctx.X = ...`）还是**就地修改**（`ctx.X[key] = val`
或 `ctx.X.attr = val`）。**就地修改就是写。**

看 `BoundLoweringPass` 的 `produces`（[`../reference/passes.md`](../reference/passes.md)）：
它列了 `_common_blocks`、`_cpp_units`、`_shared_headers`、`cpp_program` 四个字段。

---

## 3. `requires` 是全量：`ctx.X` / `ctx_pass.X` / `self._ctx.X` 三种拼写都算

有些 pass 在 `run()` 里把 context 存到自身（如 `ExprTypeResolutionPass` 存 `self._ctx`）。
测试 `tests/unit/test_pass_dependencies.py` 的 `_ctx_reads()`（`:47-72`）**三种拼写都扫**：

```
ctx.<attr>        ctx_pass.<attr>        self._ctx.<attr>
```

**为什么**：曾有 `module_rename_map` 悄悄漏进 `expr_type_resolution` 的 `requires`
（`test_pass_dependencies.py:52-56` 的注释就是这段历史）。
不扫 `self._ctx.<attr>`，这类新读法会绕过依赖契约。

**白名单**（`:21-24`）：`int_width`、`real_width`、`fortran_compiler`、`name_suffix`、
`fno_automatic`、`source_map`、`work_dir`、`output_dir` —— 这些是**配置字段**，
不属于 pass 间的数据依赖，故意不逐 pass 声明。

---

## 4. 硬失败，不是警告

`PassDependencyError`（`infrastructure.py:45-46`）保证依赖契约：
一个 pass 必须在 `requires` 里声明它读的每个 ctx 字段，管线必须在它跑之前产出该字段。
**依赖不满足是致命的 —— 绝不 warn-and-run。**

两条强制测试：

- `test_pipeline_hard_fails_on_unmet_dependency`
- `test_pipeline_hard_fails_on_invalid_pipeline_definition`

运行期逻辑在 `PassPipeline._dependency_gate`（`:303-318`）：
非可选 pass 缺依赖 → 抛异常；可选 pass → 打 stderr 跳过；
`--pass-filter` 调试模式 → 降级为警告（LLVM `opt` 风格）。

---

## 5. 依赖校验（跑之前）

`PassPipeline._validate_deps()`（`:330-357`）检查两件事：

1. **无孤儿 require**：每个 `requires` 字段必须被**某个** pass 的 `produces`（或初始 `{"parse_result"}`）覆盖。
2. **拓扑序**：某字段的**第一个** producer 的索引必须**小于**消费者的索引。
   否则报 `"requires 'X' first produced by pass at index N, but <pass> runs at index M (all producers run AFTER)"`。

校验失败 → 返回 `PassResult.failure` + 一条 `E060` 诊断（`:224-228`），**管线停**。

---

## 6. AST / `SourceProgram` purge：Phase 1 之后原始源码结构必须死

**Phase 1 不变量**：`CollectionValidationPass`（index 7）之后，原始 `parse_result` 与 `SourceProgram`
通过 `PassPipeline.purge_ast_after_n_passes = 8` 被销毁。
**任何 Phase 2 pass 读 `input_data` 都会拿到 `None` 并失败**。

```python
# infrastructure.py:320-325
def _maybe_purge_ast(self, i: int, ctx: PassContext, data: Any) -> Any:
    if self.purge_ast_after_n_passes \
            and i == self.purge_ast_after_n_passes - 1:
        ctx._purge_ast_after_hir_conversion()
        return None
    return data
```

**为什么用"销毁"而不是"约定"**：约定不改代码；销毁 + 运行期 `None` 崩溃
会让一个偷偷读原始 AST/`SourceProgram` 的 pass **立刻 loud fail**（不变量 1 的"enforcement discipline"）。

强制测试（`tests/unit/test_pass_diagnostics.py`）：

- `test_only_ast_to_hir_reads_input_data`：扫描 `src/passes/*.py`，
  断言只有 `ast_to_hir.py` 可以消费 `input_data`。
- `test_pipeline_def_has_purge_enabled`：断言
  `create_full_pipeline().purge_ast_after_n_passes == 8`，
  且 `pipeline.passes[7].name == "collection-validation"`（Phase 1 恰好 8 个 pass）。
- `test_pipeline_purge_fires`：断言 purge 之后收到的 `data` 是 `None`。

---

## 7. `PassResult` 与诊断

```python
PassResult.success(output, diagnostics=None)
PassResult.failure(diagnostics, partial_output=None)
```

`PassPipeline.run()` 会把每个 pass 的 `DiagnosticCollector` **合并**（`_absorb`，`:14-23`）
到聚合诊断里（`test_pipeline_aggregates_diagnostics`）。
`fail_fast=True`（默认）时第一个失败的 pass 就返回。

---

## 8. 写一个新 pass 的清单

1. 在 `src/passes/<name>.py` 里**只放一个** pass 类（单职责）。
2. 声明 `name` / `requires` / `produces`（**写全**：赋值 + 就地修改）。
3. 在 `src/passes/pipeline_def.py` 的**对应 Phase** 列表（`_PHASE1_PASS_CLASSES` 或 `_PHASE2_PASS_CLASSES`）里注册 **一次**，
   —— 所有消费者都从这里取（`"SINGLE SOURCE OF TRUTH"`）。
4. 若某 `requires` 字段还没人 `produces`，先加产它的 pass，否则 `_validate_deps` 会拒。
5. 跑 `tests/unit/test_pass_dependencies.py` 与 `tests/unit/test_pass_diagnostics.py`。
6. 全量回归：`python3 scripts_v2/test.py run`。

**别忘了单一语义权威**：新 pass 要回答的语义问题，
优先从 `ctx.semantic_builder` / `ctx.bound_program` 或既有 `ctx.*` 结构读；要重算就先问"是不是已经有人算过了"。
