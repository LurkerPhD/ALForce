# 架构 — `PassContext` 契约

> 权威代码：`src/passes/infrastructure.py`（`Pass` / `PassContext` / `PassResult` /
> `PassPipeline` / `PassDependencyError`）。
> 强制测试：`tests/unit/test_pass_dependencies.py`、`tests/unit/test_pass_diagnostics.py`。

---

## 1. 四个类型

| 类型 | 定义 | 作用 |
|---|---|---|
| `Pass`（ABC） | `infrastructure.py:394-434` | 所有 pass 的基类 |
| `PassContext` | `:161-353` | 所有 pass 共享的状态（LLVM 的 AnalysisManager 角色） |
| `PassResult` | `:123-144` | `ok` / `output` / `diagnostics` |
| `PassPipeline` | `:441-667` | 顺序执行 + 依赖校验 |

---

## 2. `Pass` 的元数据

```python
class MyPass(Pass):
    name = "my-pass"                    # 唯一名字,--stop-after 用它
    description = "..."                 # 人类可读
    requires: Set[str] = {"hir_units", "global_symbols"}   # 我读的 ctx 字段
    produces: Set[str] = {"entry_info"}                    # 我写的 ctx 字段
    optional = False                    # 依赖不满足时,是否可跳过
    def run(self, ctx: PassContext, input_data: Any) -> PassResult: ...
```

（`src/passes/infrastructure.py:401-431`。）

### `produces` 的语义是 LLVM 式的 —— **就地修改也算写**

`AGENTS.md` "Pass Metadata" 明说：一个 pass 必须在 `produces` 里声明它写的**每一个**
ctx 字段 —— 无论它是**赋值**（`ctx.X = ...`）还是**就地修改**（`ctx.X[key] = val`
或 `ctx.X.attr = val`）。**就地修改就是写。**

看 `LowerToCppIRPass` 的 `produces`（[`../reference/passes.md`](../reference/passes.md)）：
它列了 `_array_data_inits` / `_common_data_init` / `_cpp_units` / `_equiv_data_inits` /
`_local_data_inits` / `_lower_errors` / `_shared_headers` / `external_module_use`
八个字段 —— 后两个就是"就地填"进去的。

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

`PassDependencyError`（`infrastructure.py:147-153`）的 docstring：

> 镜像 LLVM 的 `getAnalysis` 契约：一个 pass 必须在 `requires` 里声明它读的每个 ctx 字段，
> 管线必须在它跑之前产出该字段。**依赖不满足是致命的 —— 绝不 warn-and-run。**

两条强制测试：

- `test_pipeline_hard_fails_on_unmet_dependency`（`:107-115`）
- `test_pipeline_hard_fails_on_invalid_pipeline_definition`（`:118-126`）

运行期逻辑在 `PassPipeline._dependency_gate`（`:594-619`）：
非可选 pass 缺依赖 → 抛异常；可选 pass → 打 stderr 跳过；
`--pass-filter` 调试模式 → 降级为警告（LLVM `opt` 风格）。

---

## 5. 依赖校验（跑之前）

`PassPipeline._validate_deps()`（`:633-667`）检查两件事：

1. **无孤儿 require**：每个 `requires` 字段必须被**某个** pass 的 `produces` 覆盖。
2. **拓扑序**：某字段的**第一个** producer 的索引必须**小于**消费者的索引。
   否则报 "requires 'X' first produced by pass at index N, but <pass> runs at index M
   (all producers run AFTER)"。

校验失败 → 返回 `PassResult.failure` + 一条 `E060` 诊断（`:520-526`），**管线停**。

---

## 6. AST purge：Phase 1 之后原始 AST 必须死

**Phase 1 不变量**（`AGENTS.md`）：`FortranASTToHIRPass` 之后，原始 dict AST
通过 `PassPipeline.purge_ast_after_n_passes = 8` 被销毁。
**任何 Phase 2+ pass 读 `input_data` 都会拿到 `None` 并失败**。

```python
# infrastructure.py:621-627
def _maybe_purge_ast(self, i, ctx, data):
    if self.purge_ast_after_n_passes and i == self.purge_ast_after_n_passes - 1:
        ctx._purge_ast_after_hir_conversion()
        return None      # AST consumed; Phase 2+ passes MUST use ctx.hir_units
    return data
```

**为什么用"销毁"而不是"约定"**：约定不改代码；销毁 + 运行期 `None` 崩溃
会让一个偷偷读 AST 的 pass **立刻 loud fail**（不变量 1 的"enforcement discipline"）。

两条强制测试（`tests/unit/test_pass_diagnostics.py`）：

- `test_only_ast_to_hir_reads_input_data`（`:87-106`）：扫描 `src/passes/*.py`，
  断言只有 `ast_to_hir.py` 可以出现 `input_data.get("files")` / `input_data["files"]`。
- `test_pipeline_def_has_purge_enabled`（`:109-118`）：断言
  `create_full_pipeline().purge_ast_after_n_passes == 8`，
  且 `pipeline.passes[7].name == "entry-expander"`（"Phase 1 必须恰好 8 个 pass"）。
- `test_pipeline_purge_fires`（`:121-172`）：断言 purge 之后收到的 `data` 是 `None`。

---

## 7. `PassResult` 与诊断

```python
PassResult.success(output, diagnostics=None)
PassResult.failure(diagnostics, partial_output=None)
```

`PassPipeline.run()` 会把每个 pass 的 `DiagnosticCollector` **合并**（`_absorb`，`:109-118`）
到聚合诊断里（`test_pipeline_aggregates_diagnostics`，`:48`）。
`fail_fast=True`（默认）时第一个失败的 pass 就返回。

---

## 8. 写一个新 pass 的清单

1. 在 `src/passes/<name>.py` 里**只放一个** pass 类（单职责，`AGENTS.md` #1）。
2. 声明 `name` / `requires` / `produces`（**写全**：赋值 + 就地修改）。
3. 在 `src/passes/pipeline_def.py` 的**对应 Phase** 列表里 `add` **一次**，
   —— 所有消费者都从这里取（"Adding a new pass? Add it ONCE here"）。
4. 若某 `requires` 字段还没人 `produces`，先加产它的 pass，否则 `_validate_deps` 会拒。
5. 跑 `tests/unit/test_pass_dependencies.py` 与 `tests/unit/test_pass_diagnostics.py`。
6. 全量回归：`python3 scripts_v2/test.py run`。

**别忘了 §8 的单一权威**：新 pass 要回答的"这个名字是什么"类问题，
优先从 `ctx.global_symbols` 或既有 `ctx.*` 结构读；要重算就先问"是不是已经有人算过了"。
