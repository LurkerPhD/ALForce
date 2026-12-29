# ALForce Pass 基础设施 —— 逐行级开发设计文档

> **架构已更新**：当前 `create_full_pipeline()`（`src/passes/pipeline_def.py`）运行 **16 个 branch-aware pass**，`PassContext` 核心传递 `SourceProgram` / `SemanticBuilder` / `BoundProgram`；下文 §8 与 §9.4 中涉及的 `hir_units`、`global_symbols`（`ScopedSymbolTable`）、`hir_utils.py` 及 42-pass 表为旧管线历史参考。

> 读者假设：**完全不了解本项目**。本文只依据代码下结论。
> 每条论断给出 `相对路径:行号`。注释/docstring 只用于*定位*，不作为事实依据；
> 只能靠注释支撑的结论会显式标注 **「注释云云，代码未证实」**。
>
> 权威源码（本文全部结论的来源）：
>
> | 文件 | 内容 |
> |---|---|
> | `src/passes/infrastructure.py` | `Pass` / `PassContext` / `PassResult` / `PassPipeline` / `PassDependencyError` / `flags_for_file` |
> | `src/passes/pipeline_def.py` | 16 个 pass 的 Phase 列表（`_PHASE1_PASS_CLASSES` / `_PHASE2_PASS_CLASSES`）与实例化（唯一权威） |
> | `src/passes/__init__.py` | 包的公开导出面 |
> | `src/diagnostics.py` | `Diagnostic` / `DiagnosticCollector` / 错误码注册表 |
> | `src/compile_commands.py` | `FileCompileFlags`（`PassContext.file_flags` 的值类型） |

---

## 0. 心智模型与门禁状态机

一条**线性**的 pass 序列，所有 pass **共享同一个可变的 `PassContext`**，
真正的数据流经 ctx 字段，而不是经 `run()` 的返回值。`run()` 的返回值（`data`）
在 Phase 1 之后被**故意丢弃为 `None`**。依赖顺序靠每个 pass 声明的
`requires` / `produces` 两张字符串集合在运行前后校验。

```mermaid
flowchart LR
    INIT["PassPipeline.run(ctx, parse_result)\nfail_fast=False (step6_transpile)"]
    VDEP{"_validate_deps()\n孤儿 requires / 拓扑序检查"}
    ERR0["PassResult.failure(E060)\n一个 Pass 都不跑"]

    subgraph LOOP["顺序执行 16 Pass (PassContext 共享状态总线)"]
        direction LR
        GATE{"_dependency_gate(p)\nrequires - _produced"}
        P1["Phase 1: Pass 0-7\n解码 / 作用域 / 声明 / 关联\n隐式 / 引用 / 集合校验"]
        PURGE["AST Purge 门禁\npurge_ast_after_n_passes = 8\n_purge_ast_after_hir_conversion()"]
        P2A["Phase 2A: Pass 8-11\nSolve / OperationPlan\nStorageLifecycle / NameExport"]
        SEAL["Pass 12-13 不可变封印\nSemanticSeal (excluded_files)\n+ BoundValidation 禁旧 AST"]
        REL1["release_intermediate_ir\nctx.semantic_builder = None\ngc.collect()"]
        P14["Pass 14: BoundLowering\nEmissionContext -> _cpp_units\n释放 ctx.bound_program"]
        P15["Pass 15: EmitPass\n无状态渲染 -> ctx._emitted"]
        GATE --> P1 --> PURGE --> P2A --> SEAL --> REL1 --> P14 --> P15
    end

    INIT --> VDEP
    VDEP -.->|"依赖非法"| ERR0
    VDEP -->|"依赖合法"| GATE
```

```mermaid
stateDiagram-v2
    [*] --> ValidateDeps: "PassPipeline.run()"
    ValidateDeps --> FailedE060: "孤儿 requires 或拓扑逆序"
    ValidateDeps --> Phase1_Collect: "_produced = {parse_result}"
    Phase1_Collect --> ASTPurged: "Pass 7 结束 / 清空 source_programs"
    ASTPurged --> Phase2_SolvePlan: "Pass 8-11 (零 AST 访问)"
    Phase2_SolvePlan --> SemanticSealed: "Pass 12 validate_and_seal() / 单文件 excluded_files"
    SemanticSealed --> BoundValidated: "Pass 13 不可变与旧符号表隔离校验"
    BoundValidated --> LoweredToCppIR: "Pass 14 BoundLowering + validate_translation_unit"
    LoweredToCppIR --> EmittedCpp: "Pass 15 EmitPass -> ctx._emitted"
    EmittedCpp --> [*]
    FailedE060 --> [*]
```

- `run()` 的主循环只把 `data`（返回值）作为**位置参数**传给下一个 pass（`src/alforce/passes/infrastructure.py:L282`）。
- ctx 是**引用传递**：`p.run(ctx, data)` 里 pass 直接修改 `ctx` 的字段。
- 因此"谁产出了 `X`"由 `produces` 声明（及单文件隔离场景下的 `PassResult.published_outputs` / `valid_files`），而不是由返回值决定。

---

## 1. 四个核心类型总览

| 类型 | 定义位置 | 作用 |
|---|---|---|
| `Pass`（ABC） | `src/passes/infrastructure.py:159-177` | 所有 pass 的基类；声明元数据 + 抽象 `run()` |
| `PassContext`（`@dataclass`） | `src/passes/infrastructure.py:50-130` | 所有 pass 共享的状态容器 |
| `PassResult`（`@dataclass`） | `src/passes/infrastructure.py:27-42` | 一次 `run()` 的结果：`ok` / `output` / `diagnostics` |
| `PassPipeline`（`@dataclass`） | `src/passes/infrastructure.py:200-411` | 顺序执行 + 依赖校验 + 执行控制 |

辅助类型：

| 类型 | 定义位置 | 作用 |
|---|---|---|
| `PassDependencyError(Exception)` | `src/passes/infrastructure.py:45-46` | 非可选 pass 的 `requires` 未满足时抛出 |
| `flags_for_file(ctx, file_id, source_path)` | `src/passes/infrastructure.py:133-156` | 模块级纯函数：把 per-file flags 与全局 flags 合并 |
| `FileCompileFlags`（`@dataclass`） | `src/compile_commands.py` | `ctx.file_flags` 的值类型 |

模块私有：`_absorb`（`:14-23`）、`_peak_rss_mb`（`:180-183`）、`_current_rss_mb`（`:186-196`）。

---

## 2. `Pass` ABC（`infrastructure.py:159-177`）

```python
class Pass(ABC):
    name: str = ""
    description: str = ""
    input_type: Type = object
    output_type: Type = object

    requires: Set[str] = field(default_factory=set)   # ctx fields this pass reads
    produces: Set[str] = field(default_factory=set)   # ctx fields this pass writes
    optional: bool = False

    @abstractmethod
    def run(self, ctx: PassContext, input_data: Any) -> PassResult: ...

    def __repr__(self) -> str:
        return f"Pass({self.name})"
```

### 2.1 类属性逐项

| 属性 | 类型 | 默认 | 语义 | 代码位置 |
|---|---|---|---|---|
| `name` | `str` | `""` | pass 的唯一标识；`--stop-after` 与 `--pass-filter` 按它匹配；`_completed` 存它 | `:410` |
| `description` | `str` | `""` | 人类可读说明。**代码中没有任何地方读它**（`grep` 仅见定义与类内赋值）——注释云云，代码未证实其被消费 | `:411` |
| `input_type` | `Type` | `object` | 文档性声明；代码中无消费者 | `:412` |
| `output_type` | `Type` | `object` | 文档性声明；代码中无消费者 | `:413` |
| `requires` | `Set[str]` | 空 set | 我读的 ctx 字段名集合，见 §5.3/§5.4 | `:416` |
| `produces` | `Set[str]` | 空 set | 我写的 ctx 字段名集合 | `:417` |
| `optional` | `bool` | `False` | 依赖未满足时是否可跳过 | `:418` |

### 2.2 `run()` 契约

- 签名 `run(self, ctx: PassContext, input_data: Any) -> PassResult`；`@abstractmethod`（`:420-431`）。
- **必须**返回 `PassResult`。管线对返回值的使用见 §5.3：取 `result.diagnostics`、`result.ok`、`result.output`。
- 若 `run()` 抛异常，管线**不**捕获（`infrastructure.py:552` 裸调用）——异常直接穿透到调用方。
  实测：`src/steps/step6_transpile.py:203-209` 用 `try/except Exception` 兜住整个 `pipeline.run(...)` 并转成 `StepError`；`tests/unit/test_pass_pipeline_controls.py` 之外没有别处兜。

### 2.3 基类提供的帮助方法

只有一个：`__repr__`（`:433-434`）。**没有** `get_analysis` 之类的访问器，
pass 直接读写 `ctx.<field>`。

### 2.4 ⚠️ `field(default_factory=set)` 在非 dataclass 上的后果（实测）

`Pass` **不是** `@dataclass`（`infrastructure.py:394` 只有 `class Pass(ABC):`），
但 `requires` / `produces` 用了 `dataclasses.field(default_factory=set)`。

实测（本机运行）：

```
Pass.requires type: Field  isinstance(Field)=True
class Bare(Pass): ...      # 不声明 requires/produces
Bare().requires -> Field(name=None, type=None, default=<MISSING>)
PassPipeline([Bare()]).run(...) -> TypeError: 'Field' object is not iterable
```

即：`field(...)` 在非 dataclass 类里**不会**被展开成 `set()`，而是一个裸 `Field` 对象。
所以：

- `Pass` 的"默认空集合"**是假的**；任何不声明 `requires` / `produces` 的 pass，
  在管线里会在 `p.requires - self._produced`（`:631`）处 `TypeError` 崩溃。
- 事实后果：**所有 42 个 pass 都必须显式声明这两张集合**（实测全部显式声明，见 §9）。
- `optional: bool = False`（`:418`）是普通类属性，默认生效。

> 这是一处"注释/意图与代码不一致"：docstring（`:410-418`）暗示默认是空集合，
> 代码实际给出的是不可迭代的 `Field` 对象。

---

## 3. `PassResult`（`infrastructure.py:123-144`）

```python
@dataclass
class PassResult:
    ok: bool = True
    output: Any = None
    diagnostics: DiagnosticCollector = field(default_factory=DiagnosticCollector)
```

| 字段 | 类型 | 默认 | 语义 |
|---|---|---|---|
| `ok` | `bool` | `True` | pass 是否成功 |
| `output` | `Any` | `None` | 传给下一个 pass 的 `data`；失败时为 best-effort 部分结果 |
| `diagnostics` | `DiagnosticCollector` | 新空 collector | 本 pass 产生的诊断 |

### 3.1 两个构造器

| 构造器 | 签名 | 生成 | 位置 |
|---|---|---|---|
| `success` | `success(cls, output, diagnostics=None)` | `ok=True, output=output, diagnostics=diagnostics or DiagnosticCollector()` | `:135-139` |
| `failure` | `failure(cls, diagnostics, partial_output=None)` | `ok=False, output=partial_output, diagnostics=diagnostics` | `:141-144` |

注意：

- `success` 里 `diagnostics or DiagnosticCollector()` —— 传入一个**空** collector 时，
  因为空 `DiagnosticCollector` 的 `__bool__` 未定义、默认对象为真，所以实际会保留传入对象。
  （`DiagnosticCollector` 是 `@dataclass`，没有 `__bool__`/`__len__`，对象恒为真。）
- `failure` 的 `diagnostics` 是**必填位置参数**，无默认。

### 3.2 diagnostics 形状

`PassResult.diagnostics` 是一个 `DiagnosticCollector`（见 §7），其内部是
`List[Diagnostic]`（`diagnostics.py:194`）。管线用 `_absorb` 把每个 pass 的
collector 合并进聚合 collector（§5.6）。

---

## 4. `PassContext` 全字段逐字段（`infrastructure.py:161-353`）

`PassContext` 是 `@dataclass`（`:161-162`）。作者声明（`:168-169`）：
"All fields are explicitly declared — no dynamic `ctx.xxx = ...`"。
实测：绝大多数字段是 dataclass 字段；但**存在一处运行期动态赋值**——见 §4.5。

字段按功能分六组。下表的"写者/读者"来自 §9 的实测元数据（`requires`/`produces` 声明），
外加 `src/steps/step6_transpile.py` 与 `src/output_layout.py` 等外部消费者的直接赋值。

### 4.1 编译器配置字段（`:172-182`）

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `int_width` | `int` | `4` | 默认整型宽度（字节）；`-i8` → 8 | `from_config` | 白名单字段，逐 pass 不声明；`flags_for_file`（`:373`）、ABI/type mapping |
| `real_width` | `int` | `8` | 默认实型宽度（字节） | `from_config` | 同上（`:374`） |
| `fortran_compiler` | `str` | `"gfortran"` | 源编译器身份（ABI 差异用） | `from_config` | `flags_for_file`（`:372`） |
| `name_suffix` | `str` | `"_"` | 生成 C++ 名字的后缀 | `from_config` | mangling |
| `fno_automatic` | `bool` | `False` | 是否等价于 Fortran `SAVE`（`-fno-automatic`） | `from_config`（读 config 键 **`saveall`**） | `flags_for_file`（`:375`）、SAVE hoisting |
| `finit_local_zero` | `bool` | `False` | `-finit-local-zero`：局部量默认零初始化 | `from_config` | `flags_for_file`（`:376`） |
| `source_map` | `bool` | `False` | 是否生成源码映射 | `from_config` | 白名单字段 |
| `file_flags` | `Dict[str, FileCompileFlags]` | `{}` | 每文件编译器 flags，键是 file_id（`compile_commands.json`）；空表示全局 flags 适用所有文件 | `step6_transpile.py:185-189` | `flags_for_file`（`:369`） |

> ⚠️ **默认值不一致**：`PassContext.real_width` 默认 `8`（`:174`），而
> `FileCompileFlags.real_width` 默认 `4`（`compile_commands.py:28`）。
> 两个默认值方向相反，`待确认` 是否有意为之。

### 4.2 会话模式（`:184-192`）

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `mixed_build` | `bool` | `False` | 本次转换是否保留原生 Fortran（无被转换的 PROGRAM 单元）。混合构建中派生类型布局必须镜像 Fortran 编译器 ABI | `module-use`（`:74` 声明） | `type-decl`、`emit`（各自 `requires` 声明） |

注释（`:186-192`）说明该字段是 TypeDeclPass 结构布局与 EmitPass `F2C_MIXED_BUILD` 宏的
**单一权威**。代码证据：`mixed_build` 出现在 `module-use` 的 `produces`、`type-decl` 与
`emit` 的 `requires`（实测）。**注释云云，单一权威由声明支持。**

### 4.3 工作目录与树根（`:194-202`）

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `work_dir` | `str` | `".f2c_work"` | 工作目录 | `step6_transpile.py:184` | 白名单字段 |
| `output_dir` | `str` | `".f2c_output"` | 输出目录 | `step6_transpile.py:185` | 白名单字段；`step6` 也用它拼 `pass_dumps` 调试目录（`:201`） |
| `tree_roots` | `List[str]` | `[]` | 本次转换的源树根列表；emitter 按包含该文件的根放置输出 | `step6_transpile.py:186` | `src/output_layout.py` 的 `assign_dirs`（`:60` 起，注释说明最长根优先） |

注释（`:198-201`）称 `tree_roots` 是 DATA，pass 不必知道根如何被发现。
代码证据：它是普通 list 字段，无 pass 在 `requires` 中声明它。**注释云云，代码未证实具体消费者。**

### 4.4 跨文件数据与派生结果（`:204-315`）

这一组是管线真正的"数据总线"。下表"写者/读者"取 §9 实测的 `produces`/`requires`。

#### Phase 1 产出

| 字段 | 类型 | 默认 | 语义（代码/注释） | 写者 | 读者（声明） |
|---|---|---|---|---|---|
| `global_symbols` | `ScopedSymbolTable` | 新空表 | 全局符号表；scope 0 全局 + 每单元一 scope | `symbol-collect` 及另外 10 个 pass | 26 个 pass（见 §9.4） |
| `_cray_pointer_map` | `Dict[tuple, str]` | `{}` | Cray pointer 映射（内部字段） | `symbol-collect` | `cray-pointer-resolver`、`implicit-resolver` |
| `hir_units` | `List[Any]`（`List[HirUnit]`） | `[]` | 类型化 HIR 单元列表 | `ast-to-hir` 及 11 个 pass | 33 个 pass |
| `implicit_types` | `Dict[tuple, Dict[str, Any]]` | `{}` | 隐式类型解析结果 | `implicit-resolver` | `common-lowering`、`decl-resolution`、`param-type-resolution`、`forward-decls`、`lower-to-cppir` |
| `entry_info` | `Dict[tuple, list]` | `{}` | ENTRY 点信息，键 (file_id, unit_name) | `entry-expander` | `cross-file-include` |
| `module_vars` | `Dict[str, Any]` | `{}` | 模块变量 | `module-use` 及 3 个后续 pass | `kind-resolution`、`char-len-resolution`、`type-decl`、`decl-resolution`、`lower-to-cppir` |
| `module_use_map` | `Dict[Tuple[str,str], List[str]]` | `{}` | (file_id, unit) → USE 导入的本地名 | `module-use` | `implicit-resolver`、`save-param`、`lower-to-cppir` |
| `module_proc_map` | `Dict[str, str]` | `{}` | proc_name_lower → module_name_lower | `module-use` | `generic-interface-resolve`、`forward-decls`、`lower-to-cppir` |
| `module_rename_map` | `Dict[Tuple[str,str], Dict[str,str]]` | `{}` | (file_id, unit) → {local: original} | `module-use` | `expr-type-resolution`、`forward-decls`、`hir-pre-lowering-gate`、`lower-to-cppir` |
| `module_rename_owner` | `Dict[Tuple[str,str], str]` | `{}` | (local_alias, original_name) → 导入它的模块 | `module-use` | `forward-decls`、`lower-to-cppir` |
| `module_visibility` | `Dict[str, Dict[str,str]]` | `{}` | module → {name: "public"\|"private"} | `module-use` | `lower-to-cppir` |
| `external_module_use` | `Dict[Tuple[str,str], Dict[str,Dict]]` | `{}` | 定义模块保持原生 Fortran 的 USE 导入变量 | `module-use`、`kind-resolution`、`char-len-resolution`、`decl-resolution`、`lower-to-cppir` | `kind-resolution`、`char-len-resolution`、`decl-resolution`、`expr-type-resolution`、`hir-pre-lowering-gate`、`save-param`、`param-collect`、`lower-to-cppir` |
| `external_struct_defs` | `Dict[str, list]` | `{}` | file_id → 需在使用单元 .h 重发的 `CppStructDef` | `module-use` | `expr-type-resolution`、`lower-to-cppir` |

#### Phase 2 产出

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `common_layouts` | `Dict[str, Dict]` | `{}` | COMMON 块字节偏移与成员类型 | `common-layout` | `common-lowering`、`blockdata-gen` |
| `equiv_groups` | `Dict[tuple, list]` | `{}` | EQUIVALENCE 组 | `equiv-analyzer` | `common-lowering`、`blockdata`、`save-param`、`lower-to-cppir` |
| `common_blocks_ir` | `List[Any]`（`List[CppCommonBlock]`） | `[]` | COMMON 的 CppIR 表示 | `common-lowering` | `lower-to-cppir`、`common-data-init` |
| `file_common_blocks` | `Dict[str, list]` | `{}` | 每文件 COMMON 视图（LLVM 式：一次过滤） | `common-lowering` | `lower-to-cppir` |
| `blockdata_inits` | `List[dict]` | `[]` | BlockData DATA 初始化信息 | `blockdata` | `blockdata-gen`、`lower-to-cppir` |
| `type_decls` | `Dict[tuple, Dict]` | `{}` | 显式类型声明，键 (file_id, unit) | `type-decl` | `decl-resolution`、`cross-file-include` |
| `struct_defs` | `Dict[str, list]` | `{}` | 派生类型结构体定义 | `type-decl` | `cross-file-include`、`expr-type-resolution`、`forward-decls`、`lower-to-cppir` |
| `interface_map` | `Dict[str, Any]` | `{}` | 接口映射 | `type-decl` | `operator-overload-resolve`、`generic-interface-resolve`、`cross-file-include`、`expr-type-resolution`、`forward-decls`、`lower-to-cppir` |
| `bind_c_interface_names` | `Dict[str, str]` | `{}` | proc → C 符号 | `type-decl` | `forward-decls`、`lower-to-cppir` |
| `bind_c_interface_params` | `Dict[str, list]` | `{}` | proc → [(param, cpp_type_str, is_value)] | `type-decl` | `forward-decls` |
| `format_labels` | `Dict[tuple, Dict[int, str]]` | `{}` | (file_id, unit) → {语句标号: 格式串} | `format-collector` | `lower-to-cppir` |
| `func_def_file` | `Dict[str, Set[DefSite]]` | `{}` | 名字 → 定义处集合（见 `DefSite`） | `cross-file-map` | `cross-file-include`、`forward-decls`、`lower-to-cppir` |
| `file_id_to_header` | `Dict[str, str]` | `{}` | file_id → 头文件名 | `cross-file-map` | `cross-file-include`、`lower-to-cppir` |
| `assumed_char_params` | `Dict[str, list]` | `{}` | CHARACTER*(*) 形参 | `char-len` | —（无声明读者） |
| `assumed_char_returns` | `Set[str]` | `set()` | CHARACTER*(*) 返回 | `char-len` | `lower-to-cppir` |
| `array_result_functions` | `Set[str]` | `set()` | RESULT 为数组的函数 | `array-result` | `forward-decls`、`lower-to-cppir` |
| `array_result_shapes` | `Dict[str, "CppArrayType"]` | `{}` | 函数 → 定义侧结果类型 | `array-result` | `lower-to-cppir` |
| `callee_signatures` | `Dict[str, Any]` | `{}` | callee_name_lower → {params, ...} | `callee-signature` | `expr-type-resolution`、`call-abi-classifier`、`forward-decls`、`lower-to-cppir` |
| `entry_names` | `Set[str]` | `set()` | 子程序 ENTRY 点名 | `callee-signature` | `forward-decls`、`lower-to-cppir` |

> ⚠️ **`assumed_char_params` 的注释与读者不一致**：`char-len` 生产它，但**没有任何 pass
> 在 `requires` 中声明读取它**（§9.4 实测）。是否被 lowering 内部按名直接访问，`待确认`。

#### 跨单元分析用（`:237-244`）

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `call_arg_counts` | `Dict[str, int]` | `{}` | 每 callee 最大 ABI 参数槽数 | `call-arg-count` | `lower-to-cppir` |
| `call_arg_visible_counts` | `Dict[str, int]` | `{}` | 可见实参计数 | `call-arg-count` | `lower-to-cppir` |
| `call_arg_hidden_counts` | `Dict[str, int]` | `{}` | 隐藏（CHARACTER 长度）实参计数 | `call-arg-count` | `lower-to-cppir` |
| `file_includes` | `Dict[str, Dict]` | `{}` | 跨文件 `#include` 指令 | `cross-file-include` | `lower-to-cppir` |

#### Phase 3 产出（`:246-247`）

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `flow_info` | `Dict[str, Any]` | `{}` | 流分析信息（`Dict[str, FlowUnitInfo]`） | `flow-analysis` | `lower-to-cppir` |

#### Phase 4 产出（`:249-287`）

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `param_globals` | `List[tuple]` | `[]` | (name, cpp_type, init_str, source_file, cpp_name)，按文件去重（first wins） | `param-collect` | `blockdata-gen`、`lower-to-cppir` |
| `param_values_by_unit` | `Dict[tuple, Dict[str,str]]` | `{}` | (file_id, unit) → {PARAMETER 名: 渲染常量}；`param_globals` 的按单元伴随表 | `param-collect` | `blockdata-gen` |
| `blockdata_constructors` | `Dict[str, list]` | `{}` | file_id → `CppFunction` 构造器列表 | `blockdata-gen` | `lower-to-cppir` |
| `callee_signatures` | 见 Phase 2 | | | | |

#### 派生分析结果（`:289-292`）

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `cray_pointer_names` | `Set[str]` | `set()` | 携带 pointee 的 pointer 变量名 | `cray-pointer-resolver` | `lower-to-cppir` |
| `cray_pointee_names` | `Set[str]` | `set()` | pointee 变量名（项目级） | `cray-pointer-resolver` | `lower-to-cppir` |
| `cray_ptr_to_pointees` | `Dict[str, Set[str]]` | `{}` | pointer → {pointee 名} | `cray-pointer-resolver` | `lower-to-cppir` |

#### 内部字段（`_` 前缀，`:294-315`）

| 字段 | 类型 | 默认 | 语义 | 写者 | 读者 |
|---|---|---|---|---|---|
| `_cpp_units` | `List[Any]`（`List[CppTranslationUnit]`） | `[]` | lower 产物：翻译单元列表 | `lower-to-cppir`、`cray-pointer-fixup`、`common-data-init`、`write-func-hoist` | 同四个 + `emit` |
| `_shared_headers` | `Dict[str, str]` | `{}` | 共享头文件 | `lower-to-cppir` | — |
| `_emitted` | `Dict[str, Dict]` | `{}` | 发射产物：`.cpp`/`.h` 文本 | `emit` | `step6_transpile.py:233` |
| `_lower_errors` | `List[tuple]` | `[]` | lowering 错误列表 | `lower-to-cppir` | `step6_transpile.py:235` |
| `_external_fwd_decls` | `Dict[str, list]` | `{}` | 外部/跨文件前置声明 | `forward-decls` | `lower-to-cppir` |
| `_common_data_init` | `Any` | `None` | COMMON DATA 初始化 | `lower-to-cppir` | `common-data-init` |
| `_local_data_inits` | `Dict[str, Any]` | `{}` | 局部 DATA 初始化 | `lower-to-cppir` | — |
| `_equiv_data_inits` | `Dict[str, Any]` | `{}` | EQUIVALENCE 组成员的 DATA 初始化（小写 Fortran 名 → 渲染 C++ 值）；静态初始化共享缓冲 | `lower-to-cppir` | — |
| `_array_data_inits` | `Dict[str, Dict[str, Dict[int,str]]]` | `{}` | unit → array 名 → {0 基扁平位置: 渲染值}；per-unit 分组必要 | `lower-to-cppir` | — |

> ⚠️ `_lower_errors` / `_emitted` 等 `_` 字段**不在任何 pass 的 `requires`**（`_` 前缀被
> `test_pass_dependencies.py:62,68` 的 `_ctx_reads` 排除，见 §10.2），它们实际由
> `src/steps/step6_transpile.py` 直接读。

### 4.5 `PassContext` 的方法

| 方法 | 位置 | 行为 |
|---|---|---|
| `_purge_ast_after_hir_conversion(self)` | `:319-340` | 方法体**只有 `pass`**（`:340`）。它是一个"命名占位"，真正的一次性 purge 语义由 `PassPipeline._maybe_purge_ast` 的 pass 索引驱动（见 §5.5）。docstring 用大字块解释为何不恢复 AST |
| `from_config(cls, config)` | `:342-353` | 类方法，见下 |

`from_config` 逐键映射：

| config 键 | 目标字段 | 默认 |
|---|---|---|
| `int_width` | `int_width` | `4` |
| `real_width` | `real_width` | **`4`**（注意与 `PassContext` 字段默认 `8` 不同） |
| `fortran_compiler` | `fortran_compiler` | `"gfortran"` |
| `name_suffix` | `name_suffix` | `"_"` |
| `saveall` | `fno_automatic` | `False` |
| `finit_local_zero` | `finit_local_zero` | `False` |
| `source_map` | `source_map` | `False` |

> ⚠️ **`from_config` 只设 7 个字段**：`work_dir` / `output_dir` / `tree_roots` /
> `file_flags` / `mixed_build` 等**不**由它设置，须由调用方后续赋值
> （实测 `step6_transpile.py:183-189` 逐个手工赋值）。config 键 `saveall`
> 映射到字段 `fno_automatic`，**名字不同**，易错。

### 4.6 `flags_for_file`（`:356-387`）

模块级纯函数（非 `PassContext` 方法）。语义：

1. 从 `ctx.file_flags` 取 `file_id` 的 `FileCompileFlags`（`:369`）。
2. 取不到（`None`）→ 用全局字段构造一个 `FileCompileFlags`（`:371-377`）。
3. 取到 → 用 `or` 回退填充未指定的值（`:379-387`）：
   - `compiler=f.compiler or ctx.fortran_compiler`
   - `int_width=f.int_width or ctx.int_width`
   - `real_width=f.real_width or ctx.real_width`
   - `fno_automatic` / `finit_local_zero` / `fixed_format` / `include_dirs` **直接取 f 的**（不回退）。

> ⚠️ `fno_automatic` 与 `finit_local_zero` **没有** `or ctx.` 回退，而 `compiler` /
> `int_width` / `real_width` 有。即：per-file 记录一旦存在，就完全覆盖这两个全局值。
> 作者注释（`:365-368`）解释该函数为何是模块级而非方法：context 保持数据容器，
> 配置解析不进 `requires`/`produces` 契约。

---

## 5. `PassPipeline`（`infrastructure.py:441-725`）

### 5.1 字段

| 字段 | 类型 | 默认 | 语义 | 位置 |
|---|---|---|---|---|
| `passes` | `List[Pass]` | `[]` | pass 序列 | `:465` |
| `debug` | `bool` | `False` | 每 pass 写 JSON 快照 | `:466` |
| `debug_dir` | `str` | `"."` | 快照目录 | `:467` |
| `dump_ir` | `bool` | `False` | debug 时写完整 HIR/CppIR JSON（否则只写长度摘要） | `:468` |
| `stop_after` | `Optional[str]` | `None` | 跑完该名 pass 后停 | `:470` |
| `pass_filter` | `Optional[str]` | `None` | 子串；只跑名字含它的 pass | `:471` |
| `bisect_limit` | `Optional[int]` | `None` | 执行 N 个 pass 后停 | `:472` |
| `purge_ast_after_n_passes` | `int` | `0` | 0 = 关闭；>0 = 在第 N 个 pass 后销毁 AST | `:477` |
| `time_passes` | `bool` | `False` | 每 pass 计时（默认关，零成本） | `:493` |
| `_pass_times` | `list` | `[]`（`repr=False`） | `(name, seconds)` 列表 | `:495` |
| `_completed` | `set` | `set()`（`repr=False`） | 已完成 pass 名 | `:498` |
| `_produced` | `set` | `set()`（`repr=False`） | 已产出的 ctx 字段名 | `:499` |

`add(p)`（`:501-502`）= `self.passes.append(p)`。

### 5.2 `run()` 主循环逐步（`:504-572`）

签名：`run(self, ctx, initial_input, fail_fast=True) -> PassResult`。

有序步骤：

1. **前置依赖校验**（`:521-526`）：
   ```
   dep_errors = self._validate_deps()
   if dep_errors:
       dc = DiagnosticCollector()
       for e in dep_errors: dc.error("E060", f"PassPipeline dependency issue: {e}")
       return PassResult.failure(dc, partial_output=initial_input)
   ```
   校验失败 → 立即返回失败 `PassResult`，**管线一个 pass 都不跑**。
   每条错误码 `E060`，消息前缀 `"PassPipeline dependency issue: "`。

2. **重置运行态**（`:528-529`）：
   ```
   self._completed = set()
   self._produced = {"parse_result"}    # 初始输入永远可用
   ```
   `data = initial_input`；`agg_dc = DiagnosticCollector()`；`ran = 0`（`:530-532`）。

3. **逐 pass 循环**（`:533` `for i, p in enumerate(self.passes)`）：

   a. **pass_filter 过滤**（`:534-535`）：若 `self.pass_filter` 非空且不 in `p.name` → `continue`（不执行、不计入 `ran`、不计时）。

   b. **依赖门**（`:536-542`）：`if not self._dependency_gate(p): continue`；
      若 `_dependency_gate` 抛 `PassDependencyError` → 生成 `E060` 诊断并返回
      `PassResult.failure(dc, partial_output=data)`。见 §5.4。

   c. **调试快照**（`:543-544`）：`if self.debug: self._dump_debug_snapshot(p.name, i, ctx, data, self.dump_ir)`。

   d. **计时起点**（`:545-551`）：`if self.time_passes:` 先 `print(f"  [pass] {p.name} ...")` 到 stderr（flush），再 `t0 = time.perf_counter()`。

   e. **执行**（`:552`）：`result = p.run(ctx, data)`。（异常不捕获。）

   f. **计时终点**（`:553-557`）：`dt = time.perf_counter() - t0`，`self._pass_times.append((p.name, dt))`，打印 `  [pass] {name} {dt:.2f}s`。

   g. **诊断合并**（`:558-559`）：`if result.diagnostics is not None: _absorb(agg_dc, result.diagnostics)`。

   h. **fail_fast 失败返回**（`:560-561`）：`if not result.ok and fail_fast: return result`。
      ⚠️ 注意：**此时返回的是该 pass 自己的 `result`，不是聚合诊断 `agg_dc`**。

   i. **记账**（`:562-563`）：`self._completed.add(p.name)`；`self._produced.update(p.produces)`。

   j. **AST purge**（`:564`）：`data = self._maybe_purge_ast(i, ctx, result.output)`。

   k. **`ran += 1`**（`:565`）。

   l. **stop_after**（`:566-567`）：`if self.stop_after and p.name == self.stop_after: break`。

   m. **bisect_limit**（`:568-569`）：`if self.bisect_limit is not None and ran >= self.bisect_limit: break`。

4. **计时报告**（`:570-571`）：`if self.time_passes: self._report_pass_times()`。

5. **成功返回**（`:572`）：`return PassResult.success(data, diagnostics=agg_dc)`。

> **顺序要点**：`_completed` 与 `_produced` 在**成功路径**上更新（`result.ok` 为 False
> 且 `fail_fast=False` 时仍会更新，因为 `:560` 的 return 只在 `fail_fast=True` 时触发）。
> `stop_after` 的判定在 `_completed.add` **之后**，所以被 stop 的那个 pass 计入 `_completed`。

### 5.3 `_validate_deps()`（`:633-667`）

返回 `List[str]`（空 = 合法）。做两件事：

**（1）孤儿 `requires`**（`:640-649`）：

```python
all_produced = {"parse_result"}                 # 初始输入也算生产者
for p in self.passes: all_produced.update(p.produces)
for p in self.passes:
    missing = p.requires - all_produced
    for _miss in sorted(missing):
        errors.append(f"{p.name}: requires '{_miss}' which no pass produces")
```

**（2）拓扑序**（`:651-665`）：

```python
first_producer = {}
for i, p in enumerate(self.passes):
    for f in p.produces:
        if f not in first_producer:      # 只记第一个生产者
            first_producer[f] = i
for i, p in enumerate(self.passes):
    for f in p.requires:
        prod_idx = first_producer.get(f)
        if prod_idx is not None and prod_idx > i:
            errors.append(
                f"{p.name}: requires '{f}' first produced by pass at index {prod_idx}, "
                f"but {p.name} runs at index {i} (all producers run AFTER)")
```

判定逻辑要点：

- **只看第一个生产者**（例如 `global_symbols` 有 11 个生产者，只记索引 2）。
  若 pass 在索引 0 声明 `requires={"global_symbols"}`，第一个生产者在索引 2 > 0 → 报错。
- 某字段若**无任何**生产者，则 `first_producer.get(f) is None`，拓扑检查静默跳过；
  这种"孤儿"由上一步（1）负责报错。
- 拓扑错误消息以一个 `(` 开头、无匹配右括号结束（`:663-665` 的字符串）。

> ⚠️ 拓扑检查用的是**第一个**生产者而非最近的生产者，因此不会检测"中间某处被覆盖后再读"
> 这类问题——它只保证"至少有一个生产者在消费者之前"。

### 5.4 `_dependency_gate(p)`（`:594-619`）

返回 `bool`：True = 可以跑。分支：

1. `unmet = self._unmet_deps(p)`（`:602`，即 `p.requires - self._produced`，`:629-631`）。
2. `if not unmet: return True`（`:603-604`）。
3. `if p.optional:`（`:605-608`）→ 打印 `[SKIP] {name} (unmet deps: {...})` 到 stderr，`return False`（跳过）。
4. `if self.pass_filter:`（`:609-616`）→ **降级为警告**：打印 `[WARN] {name} running with unmet deps (pass-filter active): {...}`，`return True`（仍跑）。
5. 否则（`:617-619`）→ `raise PassDependencyError(f"{p.name} requires ctx fields not produced by any earlier pass: {', '.join(sorted(unmet))}")`。

**优先级**：optional > pass-filter > 硬失败。注释（`:610-613`）说明 pass-filter 是调试模式，
LLVM `opt` 风格；硬门仍是生产契约。

### 5.5 `_maybe_purge_ast(i, ctx, data)`（`:621-627`）

```python
if self.purge_ast_after_n_passes and i == self.purge_ast_after_n_passes - 1:
    ctx._purge_ast_after_hir_conversion()
    return None
return data
```

- 触发条件：`purge_ast_after_n_passes` 非 0 **且** 当前索引 `i == N-1`。
- 触发时返回 `None`，此后所有 pass 的 `input_data` 都是 `None`。
- `i` 是**原始索引**（`for i, p in enumerate(self.passes)`），所以 `pass_filter`
  跳过的 pass **仍占索引**。
- 全量管线设 `purge_ast_after_n_passes = 8`（`pipeline_def.py:88`），即索引 7
  （`entry-expander`）之后触发。守卫见 `tests/unit/test_pass_diagnostics.py:109-172`。

### 5.6 `_absorb(dst, src)`（`:94-107`）

模块级函数。

```python
if src is None or src is dst: return
for d in list(getattr(src, 'diagnostics', []) or []):
    try: dst.emit(d)
    except (TypeError, ValueError, AttributeError):
        print(f"[WARN] Failed to absorb diagnostic: {d}", file=sys.stderr)
```

- 通过公共 `emit` 接口复制，不碰内部存储表示。
- `src is dst` 直接 no-op（自我合并安全）。
- 单个诊断 absorb 失败只打 stderr 警告，**不中断**。

### 5.7 时间统计（`F2C_TIME_PASSES`）

- `time_passes` 默认 `False`；注释（`:479-493`）说明设置来源：`--time-passes` 或环境变量 `F2C_TIME_PASSES=1`。
- **实测**：环境变量的读取不在 `infrastructure.py`，而在 `src/steps/step6_transpile.py:197`：
  ```python
  pipeline.time_passes = os.environ.get('F2C_TIME_PASSES', '') not in ('', '0')
  ```
  即 `''`/`'0'` 为假，其余（含 `1`、`true`、任意串）为真。
- `_report_pass_times()`（`:574-592`）：按耗时降序取前 12，打印到 stderr：
  `  [pass-times] {n} passes, {total*1000:.1f} ms total` 然后每行 `{ms} ms {pct}% {name}`。
  分母 `denom = total if total > 0 else 1.0`（`:586`），避免空列表除零。
- `_pass_times` 的元素是 `(name, seconds)` 二元组（`:555`）。注意它是 `repr=False` 的
  dataclass 字段，且**跨多次 `run()` 调用会累积**——`run()` 未在入口清空它（实测）。

### 5.8 `stop_after` / `pass_filter` / `bisect_limit`

| 控制 | 字段 | 实现 | 语义细节 |
|---|---|---|---|
| `stop_after` | `Optional[str]` | `:566-567`：`if self.stop_after and p.name == self.stop_after: break` | 名字匹配则跑完即停。未知名字 → 全跑（测试 `test_unknown_stop_after_runs_all`） |
| `pass_filter` | `Optional[str]` | `:534-535`：子串 `not in p.name` → `continue` | 只跑名字含子串的 pass；另有 §5.4 的降级语义 |
| `bisect_limit` | `Optional[int]` | `:568-569`：`ran >= limit` → `break` | `ran` 只对**实际执行**的 pass 自增，被 filter/跳过的不计 |

测试覆盖：`tests/unit/test_pass_pipeline_controls.py:29-67`。
`step6_transpile.py:190-193` 从 CLI 参数写入这三者。

### 5.9 `_dump_debug_snapshot(pass_name, idx, ctx, data, full_ir)`（`:669-725`）

- 文件名 `pass_{idx:02d}_{pass_name}.json`（`:682`），写入 `self.debug_dir`（`os.makedirs`，`:681`）。
- `ctx` 摘要（`:687-701`）：遍历 `sorted(dir(ctx))`，跳过 `__*`、`None`、callable；
  dict/list → `"<dict len=N>"`/`"<list len=N>"`；标量存原值；其他 → `"<TypeName>"`。
- `full_ir=True` 时：`hir = [_hir_unit_to_dict(u) ...]`，`cpp_ir` 用 `src.cpp_ir.nodes._dataclass_to_dict`（`:704-709`）。
- `full_ir=False` 时：二者都是 `repr(...)`（`:710-712`）。
- 写出 `{"pass", "index", "ctx", "hir", "cpp_ir"}`（`:713-719`）；写失败只打 stderr 警告（`:720-725`）。
- 测试：`tests/unit/test_pass_pipeline_controls.py:70-131`。

`_hir_unit_to_dict`（`:68-91`）是**通用 dataclass 递归**：`is_dataclass` → `{"__type__": 类名, 字段...}`；
list/dict 递归；`str/int/float/bool/None` 原样；其他 → `repr`。注释称 HIR 层没有自己的 `to_dict`。

---

## 6. `PassDependencyError`（`infrastructure.py:147-153`）

```python
class PassDependencyError(Exception):
    """Raised when a non-optional pass's ``requires`` are not yet produced. ..."""
```

- 空体（只有 docstring）。
- **抛出点**只有一处：`_dependency_gate`（`:617`）。
- **捕获点**只有一处：`run()` 的 `:539`（`except PassDependencyError as e:`），
  转成 `E060` 诊断 + `PassResult.failure`。
- docstring 称镜像 LLVM `getAnalysis` 契约、"依赖不满足是致命的"——**注释云云，代码已证实**
  （硬 raise + 测试 `test_pipeline_hard_fails_on_unmet_dependency`）。

### `PassResult` 失败路径汇总

| 触发 | 位置 | 返回 |
|---|---|---|
| 定义期依赖错误（`_validate_deps` 非空） | `:521-526` | `failure(dc, partial_output=initial_input)`，`E060` × N |
| 运行期依赖错误（`PassDependencyError`） | `:539-542` | `failure(dc, partial_output=data)`，`E060` × 1 |
| 某 pass `result.ok == False` 且 `fail_fast=True` | `:560-561` | **该 pass 的 `result` 原样返回** |

---

## 7. `src/diagnostics.py`

### 7.1 `SourceLocation`（`:28-45`）

`@dataclass(frozen=True, slots=True)`。

| 字段 | 类型 | 默认 |
|---|---|---|
| `file` | `str` | `""` |
| `line` | `int` | `0`（1 基） |
| `col` | `int` | `0`（1 基） |

- `__str__`（`:39-45`）：line 与 col 都为 0 → 只回 file（或 `<unknown>`）；否则 `file:line:col`。
- `unknown_location()`（`:52-54`）返回单例 `_UNKNOWN`（`:49`）。

### 7.2 `SourceMap`（`:57-92`）

- `__init__(root_dirs=None)`：`_lines` 缓存、`_root_dirs`（`:65-67`）。
- `add_file(file, text)`：`text.splitlines()`（`:69-70`）。
- `get_line(file, line)`：缓存未命中则 `_load_file`；1 基越界返回 `None`（`:72-81`）。
- `_load_file`：先按原路径、再按各 root_dir 拼接尝试 `open`；`OSError` 继续（`:83-92`）。

### 7.3 `DiagnosticSeverity`（`:99-102`）

`Enum`，`auto()` 三项：`ERROR` / `WARNING` / `NOTE`。

### 7.4 `Diagnostic`（`:109-181`）

`@dataclass(slots=True)`。

| 字段 | 类型 | 默认 | 语义 |
|---|---|---|---|
| `severity` | `DiagnosticSeverity` | 无默认（位置首参） | 级别 |
| `code` | `str` | 无默认 | 稳定标识（如 `E001`/`W042`） |
| `message` | `str` | 无默认 | 文本 |
| `location` | `SourceLocation` | `unknown_location()` | 主位置 |
| `hint` | `str` | `""` | 修复建议 |
| `notes` | `List[Diagnostic]` | `[]` | 次级位置链 |

工厂：`error` / `warning` / `note`（`:128-147`），三者都 `location or unknown_location()`。
`add_note(message, location=None, hint="")`（`:149-153`）追加 `Diagnostic.note("N1", ...)` 并返回 `self`。
`__str__`（`:155-166`）：`{loc}: {sev}[{code}]: {msg}`，有 hint 加换行 `  hint: ...`，notes 逐条同格式。
`render_with_source(source=None)`（`:168-181`）：附加源行与 `^` 插入符；无 source 或 `line==0` 时退化为 `__str__`。

### 7.5 `DiagnosticCollector`（`:188-292`）

`@dataclass`；单字段 `diagnostics: List[Diagnostic] = []`（`:194`）。

| 成员 | 位置 | 行为 |
|---|---|---|
| `emit(diag)` | `:196-198` | 追加 |
| `error/warning/note(code, message, location=None, hint="")` | `:200-216` | 构造并 emit |
| `has_errors`（property） | `:220-222` | 任一 ERROR |
| `error_count` / `warning_count`（property） | `:224-230` | 计数 |
| `errors()` / `warnings()` | `:232-236` | 生成器 |
| `report(min_severity=ERROR, max_errors=50, source=None)` | `:247-280` | 见下 |
| `to_json()` | `:282-292` | 逐条序列化 |

**`report` 语义**：

- 严重度秩 `_SEVERITY_RANK`（`:241-245`）：NOTE=0 < WARNING=1 < ERROR=2。
- 低于 `min_severity` 的跳过。默认 `min_severity=ERROR`，即默认**只报 ERROR**。
- ERROR 与 WARNING 各受 `max_errors` 上限约束，超出时补
  `"  ... and N more errors"` / `"... more warnings"`（`:276-279`）。
- NOTE 只受 `min_severity` 过滤，**不受 `max_errors` 约束**。

**`to_json` 形状**（`:284-292`）：每条输出
`{severity(小写名), code, message, file, line, col, hint}`。注意 **`notes` 不序列化**。

### 7.6 错误码命名空间（`:299-338`）

代码中注册的常量（`:299-338`），以及**实测在 `src/` 各处凭字面量使用**的码。
两套并不完全重合。

**（A）注册表常量**（`diagnostics.py:299-338`）：

| 常量名 | 值 | 注释 |
|---|---|---|
| `E_LEX_INVALID_CHAR` | `E001` | 无效字符 |
| `E_LEX_UNTERM_STRING` | `E002` | 未终止字符串 |
| `E_PARSE_UNEXPECTED` | `E010` | 意外 token |
| `E_PARSE_EXPECTED` | `E011` | 期望特定 token |
| `E_PARSE_UNSUPPORTED` | `E012` | 不支持的语法 |
| `E_SEM_UNDECLARED` | `E020` | 未声明变量 |
| `E_SEM_TYPE_MISMATCH` | `E021` | 类型不匹配 |
| `E_SEM_REDECLARED` | `E022` | 重复声明 |
| `E_SEM_IMPLICIT_CONF` | `E023` | IMPLICIT 规则冲突 |
| `E_XFORM_UNSUPPORTED` | `E030` | 无法 lower |
| `E_XFORM_COMMON` | `E031` | COMMON 布局错误 |
| `E_XFORM_EQUIV` | `E032` | EQUIVALENCE 解析错误 |
| `E_XFORM_ENTRY` | `E033` | ENTRY 展开错误 |
| `E_CODEGEN_TYPE` | `E040` | 类型解析失败 |
| `E_CODEGEN_EMIT` | `E041` | 发射失败 |
| `W_SEM_IMPLICIT_VAR` | `W001` | 隐式类型变量 |
| `W_SEM_UNUSED` | `W002` | 未使用变量 |
| `W_SEM_UNREACHABLE` | `W003` | 不可达代码 |
| `W_XFORM_FALLBACK` | `W010` | 使用 fallback codegen |
| `W_CODEGEN_UNSAFE` | `W020` | 潜在不安全转换 |
| `W_SEM_MODULE_CYCLE` | `W040` | 模块 USE 依赖环 |
| `W_SEM_INDEX_CAPPED` | `W044` | native-module 索引遍历触界 |
| `W_CRAY_PTR_ARRAY` | `W030` | Cray pointer 声明为数组 |
| `W_CRAY_PTR_NOT_INT` | `W031` | Cray pointer 非整型 |
| `W_CRAY_POINTEE_INIT` | `W032` | Cray pointee 被初始化 |
| `W_CRAY_POINTEE_ALLOC` | `W033` | Cray pointee ALLOCATABLE |
| `W_CRAY_POINTEE_TARGET` | `W034` | Cray pointee TARGET |

**（B）实测在 `src/` 中以字面量出现的码**（含未注册的族）：

| 族 | 码 | 出处（实测） |
|---|---|---|
| `E0xx` 通用 | `E001 E002 E010 E011 E012 E013 E020 E021 E022 E023 E030 E031 E032 E033 E040 E041 E060` | `ast_to_hir.py:283`(E013)、`infrastructure.py:525,541`(E060) 等 |
| `H0xx` **HIR 结构校验族**（**未在 diagnostics.py 注册**） | `H001 H002 H003 H004 H005 H006 H007 H008` | `src/hir/validation.py:277,285,290,298,301,309`(H001-6)、`:205`(H007)、`:98`(H008) |
| `C0xx` **调用契约警告族**（未注册） | `C001 C002` | `src/passes/callee_signature_pass.py:135,146` |
| `W0xx` 警告 | `W001 W002 W003 W004 W005 W010 W020 W030 W031 W032 W033 W034 W040 W041 W042 W043 W044 W048 W050` | `module_use_pass.py:264,501,1049,1289,1320,1498,1630,1639` 等 |
| `N0xx` 注记 | `N1 N002 N003 N004 N005` | `src/diagnostics.py:152`（`add_note` 里的 `"N1"`）、`src/passes/ast_to_hir.py:290`（N003）等 |

**H 族逐条语义**（`src/hir/validation.py`，`HIRValidationPass` / `HIRPreLoweringValidationPass`）：

| 码 | 语义 | 位置 |
|---|---|---|
| `H001` | FUNCTION 单元无名 | `validation.py:277` |
| `H002` | `is_stmt_func` 赋值的目标必须是 `HirArrayRef` | `:285` |
| `H003` | 语句函数 `F(X)` 至少一个哑元索引 | `:290` |
| `H004` | Cray POINTER 语句缺 pointer 名 | `:298` |
| `H005` | Cray POINTER 语句缺 pointee 名 | `:301` |
| `H006` | PURE 过程含 I/O 语句（F90 12.6） | `:309` |
| `H007` | 变量引用在作用域符号表中解析不到（pre-lowering gate） | `:205` |
| `H008` | 表达式 `cpp_type` 为 None（ExprTypeResolutionPass 未解析） | `:98` |

**C 族**（`callee_signature_pass.py`）：`C001` = 调用实参数 > 声明形参数；
`C002` = 实参数 < 非可选形参数。均为 `dc.warning`。

> **`C4` 说明**：任务书提到 "C4"，但代码中**没有** `C4` 这个码；实测存在的
> `C` 族码是 `C001`/`C002`，H 族是 `H001..H008`。tasks 里 `HIRPreLoweringValidationPass`
> 的 `description` 写 "(C4 + H007 + H008)"（`pipeline_def.py:160` 的行内注释），
> `C4` 未在任何 `dc.error/warning` 调用中出现。**待确认** `C4` 是否指某条结构化检查的名字
> 而非诊断码。

---

## 8. `src/passes/hir_utils.py` 公共帮助函数

模块级纯函数 + 一个内部类。`docstring` 称 "No Pass state dependencies"。

### 8.1 `_HirVarCollector`（`:47-208`）

内部类。构造 `__init__(self, include_call_args=True)`：`self.names: Set[str]`，`include_call_args`（`:56-58`）。

| 方法 | 位置 | 行为 |
|---|---|---|
| `collect(body)` | `:60-64` | 遍历语句列表，返回收集到的变量名（小写） |
| `_visit_stmt(stmt)` | `:66-91` | 分派：DATA、CALL 实参、赋值、I/O、DO、条件类、以及 `CONSTRUCT_BODY_ATTRS` 递归 |
| `_visit_data_stmt` | `:93-98` | DATA 的 `pairs[].target` |
| `_visit_io_stmt` | `:100-111` | I/O 列表项、`fmt_expr`、`rec`、`file_expr`、`HIR_IO_CHAR_EXPR_ATTRS` |
| `_visit_do_loop` | `:113-125` | `var_name`、`start/end/step`、`while_condition` |
| `_visit_condition_exprs` | `:127-160` | IF/算术 IF、computed GOTO、SELECT CASE、WHERE、FORALL、指针赋值、ALLOCATE |
| `_visit_expr(expr)` | `:162-208` | 递归表达式：`HirVariable`、`HirArrayRef`、`HirSubstringRef`、二元 `left/right`、`operand`、`target`、任意节点的 `indices`、member、implied-do `var`/`body` |

要点：

- 收集的是**变量**名，跳过 `HirFunctionCall`（`:182` 注释："Skip HirFunctionCall"）。
- `CONSTRUCT_BODY_ATTRS` 与 `HIR_IO_CHAR_EXPR_ATTRS` 从 `src.hir.nodes` 导入（`:12-19`）——
  注释（`:21-31`）说明"哪些字段是 body"由 HIR 层定义，pass 层不得自行决定。

### 8.2 `collect_hir_var_names(body, include_call_args=True)`（`:210-224`）

公开包装：`return _HirVarCollector(include_call_args).collect(body)`。
`include_call_args=False` 时排除"只作为调用实参"出现的名字（可能是以哑元传递的过程名）。

### 8.3 `_record_call_name(node, result, include_names, call_stmt_result, gs=None)`（`:226-254`）

- `HirCall`：若 `node.name.upper()` 不在 `INTRINSIC_NAMES`（或 `include_names` 含它）→ `result.add(lower)`；`call_stmt_result` 无条件加入（`:241-245`）。
- `HirFunctionCall`：若给了 `gs` 且 `gs.get(lower).is_array` → **跳过**（数组伪装成调用，`:246-251`）；否则按内在函数过滤规则加入（`:253-254`）。

### 8.4 `_collect_func_calls_walk(node, result, include_names, call_stmt_result, gs)`（`:257-313`）

递归收集调用名。关键设计（docstring `:266-277` 说明性能历史）：

1. 先 `_record_call_name(node, ...)`（`:279`）。
2. 经 `CONSTRUCT_BODY_ATTRS` 递归**嵌套 body**，**每个节点只走一次**（`:286-291`）。
3. 若 `HirCall`，递归 `args[].expr`（call 的实参是 `HirCallArg` 包装，共享表不建模）（`:297-300`）。
4. 经 `hir_expr_positions(node)` 递归表达式子节点（class-keyed 权威，`:311-313`）。

### 8.5 `collect_func_calls(node, result, include_names=None, call_stmt_result=None, gs=None)`（`:316-321`）

公开包装：`_collect_func_calls_walk(...)`。

> 这两个公开函数（`:210`、`:316`）都是**原地改 `result` set** 的风格，无返回值。

---

## 9. 42 个 pass 的 Phase 分组与顺序约束

唯一权威：`src/passes/pipeline_def.py:93-186`。

### 9.1 Phase 列表（逐项）

源文件分六个列表，`_PIPELINE_PASSES = 六者相加`（`:185-186`）。

**Phase 1 — AST → HIR（8 个）**（`:93-111`）：

| 全局索引 | 类 | `name` | 职责（description） |
|---|---|---|---|
| 0 | `FortranASTToHIRPass` | `ast-to-hir` | dict AST → typed HIR |
| 1 | `HIRValidationPass` | `hir-validate` | HIR 结构校验 |
| 2 | `SymbolCollectorPass` | `symbol-collect` | 收集符号 |
| 3 | `ModuleUsePass` | `module-use` | 模块变量 + USE 导入 |
| 4 | `CrayPointerResolverPass` | `cray-pointer-resolver` | Cray pointee 写入 HirSymbol |
| 5 | `StatementFunctionPass` | `stmt-func-detect` | 检测语句函数 |
| 6 | `ImplicitResolverPass` | `implicit-resolver` | 隐式类型解析 |
| 7 | `EntryExpanderPass` | `entry-expander` | ENTRY 点检测 |

**Phase 2 — 跨单元分析（15 个）**（`:113-130`）：索引 8-22

| 索引 | `name` |
|---|---|
| 8 | `kind-resolution` |
| 9 | `char-len-resolution` |
| 10 | `common-layout` |
| 11 | `equiv-analyzer` |
| 12 | `common-lowering` |
| 13 | `blockdata` |
| 14 | `type-decl` |
| 15 | `decl-resolution` |
| 16 | `param-type-resolution` |
| 17 | `format-collector` |
| 18 | `namelist-resolve` |
| 19 | `cross-file-map` |
| 20 | `char-len` |
| 21 | `array-result` |
| 22 | `callee-signature` |

**Phase 3 — 流 & ABI + pre-lowering gate（9 个）**（`:132-161`）：索引 23-31

| 索引 | `name` |
|---|---|
| 23 | `operator-overload-resolve` |
| 24 | `flow-analysis` |
| 25 | `generic-interface-resolve` |
| 26 | `cross-file-include` |
| 27 | `expr-type-resolution` |
| 28 | `call-abi-classifier` |
| 29 | `call-arg-count` |
| 30 | `forward-decls` |
| 31 | `hir-pre-lowering-gate` |

**Phase 4 — 存储 & lowering（6 个）**（`:163-171`）：索引 32-37

| 索引 | `name` |
|---|---|
| 32 | `save-param` |
| 33 | `param-collect` |
| 34 | `blockdata-gen` |
| 35 | `char-to-hollerith` |
| 36 | `hollerith-resolve` |
| 37 | `lower-to-cppir` |

**Phase 5 — lowering 后修补（3 个）**（`:173-178`）：索引 38-40

| 索引 | `name` |
|---|---|
| 38 | `cray-pointer-fixup` |
| 39 | `common-data-init` |
| 40 | `write-func-hoist` |

**Phase 6 — 发射（1 个）**（`:180-183`）：索引 41

| 索引 | `name` |
|---|---|
| 41 | `emit` |

**实测长度**：`8 + 15 + 9 + 6 + 3 + 1 = 42`。

### 9.2 ⚠️ docstring 与列表不一致处（逐条）

| 位置 | docstring/注释说 | 列表实际 | 判定 |
|---|---|---|---|
| `pipeline_def.py:9` | `[40 passes]` | 42 | **不一致**（stale） |
| `pipeline_def.py:65` | "canonical 42-pass pipeline" | 42 | 一致 |
| `pipeline_def.py:69-73` | "Phase 2: passes 8-23 = 16 passes" | Phase 2 是索引 8-22，**15 个** | **不一致** |
| `pipeline_def.py:70` | "Phase 3: passes 24-31 = 8 passes" | Phase 3 是索引 **23-31**，**9 个** | **不一致**（起始索引与个数都错） |
| `pipeline_def.py:70` | "Phase 3 ... + pre-lowering HIR gate（8）" | 9 | **不一致** |
| `pipeline_def.py:71` | "Phase 4: passes 32-37 = 6 passes" | 索引 32-37，6 个 | 一致（`lower-to-cppir` 在 37，非 38） |
| `_PHASE2/3` 行内注释 | `# 8`…`# 24`…`# 32`… | 与实际全局索引**整体偏移 1**（Phase 2 尾是 22 非 23；Phase 3 从 23 起非 24） | **不一致** |
| `pipeline_def.py:76` | "AST purged after pass index 7 via `purge_ast_after_n_passes=8`" | `pipeline_def.py:88` 设 8；触发在 `i==7` | 一致 |
| `infrastructure.py:25-26` | 示例 `input_type = dict` / `output_type = HirUnit` | 实际 42 个 pass 全部 `dict`/`dict`（41 个显式，1 个继承） | 示例与实现不符 |
| `infrastructure.py:456-461` | 使用示例里 `pipeline.run(ctx, ast_dict)` 且列表里没有 `AstToHIRPass` 的 requires | 示例本身可用但略旧 | 注释云云 |

> **Phase 3 注释的 "8" 与 "passes 24-31"**：`_PHASE3_PASSES` 有 9 个条目、起始索引 23。
> 这是最明显的一处 stale 注释。

### 9.3 顺序约束（代码中显式注释强制的，逐条）

以下约束在 `pipeline_def.py` 里以注释写明，且由 §5.2 的 `_validate_deps` 或
pass 的 `requires`/`produces` 声明**实际强制**：

| 约束 | 注释位置 | 强制机制 |
|---|---|---|
| `StatementFunctionPass` 必须在 `ImplicitResolverPass` **之前** | `:99-108` | `implicit-resolver` 的 `requires` 不含 `hir_units` 的额外字段，但语义依赖 `HirAssignment.is_stmt_func`（由 stmt-func 写）；注释给了 'redefinition of and_' 的失败案例 |
| `CallABIClassifierPass` 必须在 `ExprTypeResolutionPass` **之后** | `:139-142` | 注释：隐藏 CHARACTER 长度取自实参语义类型（`HirExpr.cpp_type`），只有类型 pass 跑完才有 |
| `CallArgCountPass` 必须在 `CallABIClassifierPass` **之后** | `:144-150` | 注释：计数含 classifier 写到 `HirCallArg` 的隐藏槽；早跑会 pad 少一个槽 → C++ 'too many arguments' |
| `ForwardDeclPass` 必须在 `CallABIClassifierPass` **之后** | `:152-158` | 同上族：`_count_call_args → max_call_arg_counts` 读 `arg_abi`/`char_len` |
| `CommonLoweringPass` 必须在 `EquivAnalyzerPass` **之后** | `:119` | 声明强制：`common-lowering` 的 `requires` 含 `equiv_groups` |
| `DeclResolutionPass` 在 `TypeDeclPass` 之后 | 列表序 | `decl-resolution` 的 `requires` 含 `type_decls` |

> 注释给出的四个"必须在其后"的约束，其**强制**并非都来自机械的 `requires`：
> 例如 `call-arg-count` 的 `requires` 只有 `{"hir_units"}`（§9.4 实测），
> `call-abi-classifier` 的 `produces` 是 `{"hir_units"}`——两者靠同一个 `hir_units`
> 字段，`_validate_deps` **不会**检测出顺序倒置。这些约束目前靠**列表顺序 + 注释**，
> 而非依赖门。**代码未强制**，只有注释。

### 9.4 实测元数据表（`name` / `requires` / `produces`）

> 由本机 `exec(pipeline_def.py)` 后逐 pass 打印得到；`optional` 全部继承 `False`
> （无一个 pass 声明 `optional`）。

| # | name | requires | produces |
|---|---|---|---|
| 0 | ast-to-hir | `parse_result` | `hir_units` |
| 1 | hir-validate | `hir_units` | `set()` |
| 2 | symbol-collect | `hir_units` | `_cray_pointer_map`, `global_symbols` |
| 3 | module-use | `global_symbols`, `hir_units` | `external_module_use`, `external_struct_defs`, `global_symbols`, `mixed_build`, `module_proc_map`, `module_rename_map`, `module_rename_owner`, `module_use_map`, `module_vars`, `module_visibility` |
| 4 | cray-pointer-resolver | `_cray_pointer_map`, `global_symbols` | `cray_pointee_names`, `cray_pointer_names`, `cray_ptr_to_pointees`, `global_symbols` |
| 5 | stmt-func-detect | `global_symbols`, `hir_units` | `global_symbols`, `hir_units` |
| 6 | implicit-resolver | `_cray_pointer_map`, `global_symbols`, `hir_units`, `module_use_map` | `global_symbols`, `implicit_types` |
| 7 | entry-expander | `hir_units` | `entry_info` |
| 8 | kind-resolution | `external_module_use`, `global_symbols`, `hir_units`, `module_vars` | 同 requires（四字段） |
| 9 | char-len-resolution | `external_module_use`, `global_symbols`, `hir_units`, `module_vars` | 同 requires（四字段） |
| 10 | common-layout | `global_symbols`, `hir_units` | `common_layouts` |
| 11 | equiv-analyzer | `hir_units` | `equiv_groups` |
| 12 | common-lowering | `common_layouts`, `equiv_groups`, `global_symbols`, `implicit_types` | `common_blocks_ir`, `file_common_blocks` |
| 13 | blockdata | `equiv_groups`, `global_symbols`, `hir_units` | `blockdata_inits` |
| 14 | type-decl | `hir_units`, `mixed_build`, `module_vars` | `bind_c_interface_names`, `bind_c_interface_params`, `interface_map`, `struct_defs`, `type_decls` |
| 15 | decl-resolution | `external_module_use`, `global_symbols`, `implicit_types`, `module_vars`, `type_decls` | `external_module_use`, `global_symbols`, `module_vars` |
| 16 | param-type-resolution | `global_symbols`, `hir_units`, `implicit_types` | `hir_units` |
| 17 | format-collector | `hir_units` | `format_labels` |
| 18 | namelist-resolve | `hir_units` | `set()` |
| 19 | cross-file-map | `hir_units` | `file_id_to_header`, `func_def_file` |
| 20 | char-len | `global_symbols`, `hir_units` | `assumed_char_params`, `assumed_char_returns`, `global_symbols`, `hir_units` |
| 21 | array-result | `global_symbols`, `hir_units` | `array_result_functions`, `array_result_shapes` |
| 22 | callee-signature | `hir_units` | `callee_signatures`, `entry_names` |
| 23 | operator-overload-resolve | `global_symbols`, `hir_units`, `interface_map` | `hir_units` |
| 24 | flow-analysis | `hir_units` | `flow_info` |
| 25 | generic-interface-resolve | `global_symbols`, `hir_units`, `interface_map`, `module_proc_map` | `hir_units` |
| 26 | cross-file-include | `entry_info`, `file_id_to_header`, `func_def_file`, `global_symbols`, `hir_units`, `interface_map`, `struct_defs`, `type_decls` | `file_includes` |
| 27 | expr-type-resolution | `callee_signatures`, `external_module_use`, `external_struct_defs`, `global_symbols`, `hir_units`, `interface_map`, `module_rename_map`, `struct_defs` | `hir_units` |
| 28 | call-abi-classifier | `callee_signatures`, `global_symbols`, `hir_units` | `hir_units` |
| 29 | call-arg-count | `hir_units` | `call_arg_counts`, `call_arg_hidden_counts`, `call_arg_visible_counts` |
| 30 | forward-decls | 14 字段（`array_result_functions`, `bind_c_interface_names`, `bind_c_interface_params`, `callee_signatures`, `entry_names`, `func_def_file`, `global_symbols`, `hir_units`, `implicit_types`, `interface_map`, `module_proc_map`, `module_rename_map`, `module_rename_owner`, `struct_defs`） | `_external_fwd_decls` |
| 31 | hir-pre-lowering-gate | `external_module_use`, `global_symbols`, `hir_units`, `module_rename_map` | `set()` |
| 32 | save-param | `equiv_groups`, `external_module_use`, `global_symbols`, `hir_units`, `module_use_map` | `global_symbols` |
| 33 | param-collect | `external_module_use`, `global_symbols`, `hir_units` | `param_globals`, `param_values_by_unit` |
| 34 | blockdata-gen | `blockdata_inits`, `common_layouts`, `param_globals`, `param_values_by_unit` | `blockdata_constructors` |
| 35 | char-to-hollerith | `global_symbols`, `hir_units` | `hir_units` |
| 36 | hollerith-resolve | `global_symbols`, `hir_units` | `hir_units` |
| 37 | lower-to-cppir | 38 字段（38 个，见下） | `_array_data_inits`, `_common_data_init`, `_cpp_units`, `_equiv_data_inits`, `_local_data_inits`, `_lower_errors`, `_shared_headers`, `external_module_use` |
| 38 | cray-pointer-fixup | `_cpp_units`, `global_symbols` | `_cpp_units` |
| 39 | common-data-init | `_common_data_init`, `_cpp_units`, `common_blocks_ir` | `_cpp_units` |
| 40 | write-func-hoist | `_cpp_units` | `_cpp_units` |
| 41 | emit | `_cpp_units`, `mixed_build` | `_emitted` |

`lower-to-cppir` 的 38 个 `requires`（实测，字母序）：
`_external_fwd_decls, array_result_functions, array_result_shapes, assumed_char_returns,
bind_c_interface_names, blockdata_constructors, blockdata_inits, call_arg_counts,
call_arg_hidden_counts, call_arg_visible_counts, callee_signatures, common_blocks_ir,
cray_pointee_names, cray_pointer_names, cray_ptr_to_pointees, entry_names, equiv_groups,
external_module_use, external_struct_defs, file_common_blocks, file_id_to_header,
file_includes, flow_info, format_labels, func_def_file, global_symbols, hir_units,
implicit_types, interface_map, module_proc_map, module_rename_map, module_rename_owner,
module_use_map, module_vars, module_visibility, param_globals, struct_defs`。
（源码在 `src/passes/lower_to_cppir.py:540-556`，`produces` 在 `:557`。）

**字段写者汇总（实测）**——同一字段可有多个写者：

| 字段 | 写者 |
|---|---|
| `global_symbols` | symbol-collect, module-use, cray-pointer-resolver, stmt-func-detect, implicit-resolver, kind-resolution, char-len-resolution, decl-resolution, char-len, save-param |
| `hir_units` | ast-to-hir, stmt-func-detect, kind-resolution, char-len-resolution, param-type-resolution, char-len, operator-overload-resolve, generic-interface-resolve, expr-type-resolution, call-abi-classifier, char-to-hollerith, hollerith-resolve |
| `external_module_use` | module-use, kind-resolution, char-len-resolution, decl-resolution, lower-to-cppir |
| `module_vars` | module-use, kind-resolution, char-len-resolution, decl-resolution |
| `_cpp_units` | lower-to-cppir, cray-pointer-fixup, common-data-init, write-func-hoist |

**字段读者汇总（实测，声明的 `requires`）**：
`global_symbols` 被 26 个 pass 读；`hir_units` 被 33 个 pass 读；
`lower-to-cppir` 一个 pass 就读 38 个字段。

**`requires` 与 `produces` 完全相同的 pass**（自产自读，就地变换）：
`kind-resolution`、`char-len-resolution`、`stmt-func-detect`、`char-len`、
`param-type-resolution`（prod 是 req 子集）、`operator-overload-resolve`、
`generic-interface-resolve`、`expr-type-resolution`、`call-abi-classifier`、
`char-to-hollerith`、`hollerith-resolve`、`write-func-hoist`。

**`produces = set()` 的 pass**：`hir-validate`（`:26`）、`namelist-resolve`、
`hir-pre-lowering-gate`。

> ⚠️ `hir-pre-lowering-gate`（`HIRPreLoweringValidationPass`）**继承** `HIRValidationPass`
> 的 `produces`（空 set）与 `input_type`/`output_type`（`dict`/`dict`），只覆写
> `name`/`description`/`requires`（实测）。所以它是一个"不产任何 ctx 字段"的校验门。

### 9.5 `create_full_pipeline()`（`pipeline_def.py:64-89`）

```python
pipeline = PassPipeline(list(_PIPELINE_PASSES))
pipeline.purge_ast_after_n_passes = 8
return pipeline
```

- `list(_PIPELINE_PASSES)` 是**浅拷贝列表**，但**元素是模块级单例实例**
  （`_PHASE*_PASSES` 在 import 时构造一次）。因此多次调用 `create_full_pipeline()`
  返回**同一批 pass 对象**。这带来一个重要约束：pass 实例不得跨 `run()` 保留有状态缓存。
  测试 `tests/unit/test_pass_diagnostics.py:175-222`（`test_pipeline_runs_reset_lowering_temp_counters`）
  就守着 `LowerToCppIRPass` 的这一条。
- `purge_ast_after_n_passes = 8` 硬编码；守卫测试 `test_pipeline_def_has_purge_enabled`
  还断言 `pipeline.passes[7].name == "entry-expander"`。

---

## 10. 已知矛盾 / 不确定点（`待确认` 汇总）

### 10.1 `Pass.requires` / `Pass.produces` 的默认值是 `Field` 而非 `set`

详见 §2.4。实测 `Field object is not iterable`。任何不显式声明的 pass 都会在
`_unmet_deps`（`:631`）崩溃。当前 42 个 pass 全部显式声明，所以未暴露。

### 10.2 依赖契约测试对 `_` 前缀字段与外部消费的盲区

`tests/unit/test_pass_dependencies.py:47-70` 的 `_ctx_reads()`：

- 只扫 `ctx.<attr>` / `ctx_pass.<attr>` / `self._ctx.<attr>` 三种拼写；
- **跳过**下划线开头的属性（`:61-62`、`:67-68`）。

所以 `_cpp_units`、`_emitted`、`_lower_errors` 这类字段的读取**不受契约测试保护**。
实测 `_lower_errors` / `_emitted` 由 `src/steps/step6_transpile.py:233,235` 直接读，
不经 `requires`。

### 10.3 `pass-context.md` 里的白名单与代码

`tests/unit/test_pass_dependencies.py:21-24` 的 `WHITELIST` = `{int_width, real_width,
fortran_compiler, name_suffix, fno_automatic, source_map, work_dir, output_dir}`。
`docs/architecture/pass-context.md:60-62` 复述了这份白名单（一致）。
但注意 `finit_local_zero`、`file_flags`、`tree_roots`、`mixed_build` **不在白名单**，
却在 `PassContext` 中；若某 pass 直接读 `ctx.finit_local_zero` 会**被契约测试判为违规**。
实测无 pass 直接读它们（它们由 `flags_for_file` 读，而 `flags_for_file` 不是 Pass 子类，
不受该测试扫描）。

### 10.4 `real_width` 默认值三处不同

| 位置 | 默认 |
|---|---|
| `PassContext.real_width` | `8`（`infrastructure.py:174`） |
| `PassContext.from_config` 的 `config.get("real_width", ...)` | `4`（`:347`） |
| `FileCompileFlags.real_width` | `4`（`compile_commands.py:28`） |

三者不一致。**待确认**是否有意（例如 `PassContext()` 直构时假定 r8，走 config 时假定 r4）。

### 10.5 `C4` 不存在于代码

见 §7.6。`pipeline_def.py:160` 的行内注释写 "(C4 + H007 + H008)"，
但没有任何 `dc.error("C4", ...)`。**待确认** `C4` 指代。

### 10.6 `Phase 2 = 16` / `Phase 3 = 8 passes` 等 stale 注释

见 §9.2。`pipeline_def.py:9` 的 `[40 passes]`、`:69-70` 的相位划分与实际列表不符。

### 10.7 `PassContext._purge_ast_after_hir_conversion` 是空方法

`infrastructure.py:340` 方法体只有 `pass`。真正的销毁发生在 `_maybe_purge_ast`
返回 `None`。该方法只是"命名占位"（docstring 云云）。**代码证实其为 no-op。**

### 10.8 `_pass_times` 跨 `run()` 累积

`run()` 入口（`:528-529`）只清 `_completed` / `_produced`，**不清 `_pass_times`**。
对同一个 `PassPipeline` 实例重复 `run()`（测试里常见）会累积计时条目。仅影响
`_report_pass_times()` 的输出，不影响正确性。

### 10.9 `optional` 从未被任何 pass 使用

实测 42 个 pass 没有一个声明 `optional`，全部为 `False`。因此 `_dependency_gate`
的 `if p.optional:` 分支（`:605`）在生产管线上**永不触发**——它是为将来
可选 pass 预留的机制（注释 `:449-452` 云云）。测试
`tests/unit/test_pass_dependencies.py` 也不构造 optional pass。

### 10.10 `description` / `input_type` / `output_type` 无代码消费者

实测 `grep` 全 `src/` 未见对这三个属性的读取（除类内赋值）。它们纯为文档。
其中 41 个 pass 声明 `input_type = dict` / `output_type = dict`，`namelist-resolve`
不声明（继承 `object`/`object`）。

### 10.11 `_validate_deps` 只保证"第一个生产者在消费者之前"

见 §5.3。同一字段被多个 pass 覆盖（如 `global_symbols`、`hir_units`）时，
消费者可能读到"某个中间版本"。契约**不**表达"读的是第几个版本"。

### 10.12 `pass_filter` 与索引耦合

`_maybe_purge_ast` 用的是 `enumerate(self.passes)` 的原始索引 `i`（`:533,623-624`），
而 `pass_filter` 只是 `continue`（`:534-535`）。所以 `pass_filter` 生效时，
purge 仍会在第 8 个**列表位置**触发——即使被跳过的 pass 数更多。
`待确认` 这是否与调试意图一致。

---

## 附录 A：一个 pass 的最小骨架（综合 §2、§5、§9 得出）

```python
from src.passes.infrastructure import Pass, PassResult
from src.diagnostics import DiagnosticCollector

class MyPass(Pass):
    name = "my-pass"                 # 唯一名
    description = "..."              # 仅供人读（无消费者）
    input_type = dict                # 仅供人读（无消费者）
    output_type = dict               # 仅供人读（无消费者）
    requires = {"hir_units", "global_symbols"}   # 必填：不能靠默认（§2.4）
    produces = {"my_field"}                      # 必填
    # optional = False               # 默认；生产管线 42 pass 均未用（§10.9）

    def run(self, ctx, input_data):
        dc = DiagnosticCollector()
        ctx.my_field = ...            # 就地写 ctx
        dc.note("N002", "...")
        return PassResult.success(input_data, diagnostics=dc)
```

接入方式（`pipeline_def.py`）：在对应 Phase 列表里 `add` 一次；
若 `requires` 的字段无人 `produces`，`_validate_deps` 会在运行前拒绝（§5.3）。

## 附录 B：文件与行号索引

| 主题 | 位置 |
|---|---|
| `PassContext` 字段定义 | `src/passes/infrastructure.py:172-315` |
| `PassContext.from_config` | `src/passes/infrastructure.py:342-353` |
| `flags_for_file` | `src/passes/infrastructure.py:356-387` |
| `Pass` 基类 | `src/passes/infrastructure.py:394-434` |
| `PassResult` | `src/passes/infrastructure.py:123-144` |
| `PassDependencyError` | `src/passes/infrastructure.py:147-153` |
| `PassPipeline.run` | `src/passes/infrastructure.py:504-572` |
| `_validate_deps` | `src/passes/infrastructure.py:633-667` |
| `_dependency_gate` | `src/passes/infrastructure.py:594-619` |
| `_maybe_purge_ast` | `src/passes/infrastructure.py:621-627` |
| `_absorb` | `src/passes/infrastructure.py:94-107` |
| `_dump_debug_snapshot` | `src/passes/infrastructure.py:669-725` |
| 42 pass 列表 | `src/passes/pipeline_def.py:93-186` |
| `create_full_pipeline` | `src/passes/pipeline_def.py:64-89` |
| `Diagnostic` / `Collector` | `src/diagnostics.py:109-292` |
| 错误码注册表 | `src/diagnostics.py:299-338` |
| `hir_utils` 公共函数 | `src/passes/hir_utils.py:210-321` |
| 包导出面 | `src/passes/__init__.py:38-52` |
| 契约测试 | `tests/unit/test_pass_dependencies.py` |
| 诊断/管线测试 | `tests/unit/test_pass_diagnostics.py` |
| 执行控制测试 | `tests/unit/test_pass_pipeline_controls.py` |
| 生产调用点 | `src/steps/step6_transpile.py:171-227` |
