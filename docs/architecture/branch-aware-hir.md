# Branch-aware HIR：架构设计规格

> **状态**：**已合入并作为主线唯一管线运行**（`SourceProgram` → `SemanticBuilder` → `SolvedProgram` → `PlannedProgram` → `BoundProgram` → `CppIR`，见 `src/passes/pipeline_def.py`）。

本文规定 branch-aware HIR 管线的目标行为、权威数据结构、分析算法、生成接口与架构约束。审计、历史排程与重构证据归档于 `docs/ignore/`。

## 1. 产品契约与输入边界

一次转换源代码树，生成一套共享 C++ 源文件及头文件。固定 ABI 目标、默认整数/实数宽度；保留 CPP 配置轴。不得用本次转换进程的宏值选出唯一 Fortran 版本。

必须同时满足：

1. 项目原已支持的 Fortran 构造出现在非当前 build 的源臂中仍受支持；不要求顺便实现原先不支持的语言特性。
2. 输入在项目实际支持的配置下是正确 Fortran。转换器不负责证明所有宏组合都是合法程序；一个无效组合不阻止有效兄弟域生成。
3. 保留源声明块、执行块和整程序单元的预处理选择。原型、定义、提升声明和一次性名称绑定可以重用源条件；不因常量多值而在每个普通引用处复制分支。
4. 模块实体、过程、COMMON 等使用现有 ABI 权威；不得用 C++ namespace 替代 Fortran ABI 名称。具名 PARAMETER 仍在产物中有可引用的 ABI 拼写，但不虚构原生库的 PARAMETER 链接符号。
5. kind、length、bound 优先保存具名表达式依赖。仅在语言/ABI 操作确实要求具体值时按相关 guard 求值。
6. 独立条件保持分解；只组合某个操作真实依赖的相关变化。不得枚举全部宏配置，也不得枚举所有独立参数的整条调用乘积。
7. 源内 define/undef/redefine、include 副作用保留其发生位置。允许使用可追溯到源 arm/epoch 的内部 selector，必须检查名称冲突。
8. 外部 token 宏改变语法时，从构建信息读取全部已声明候选定义；缺少必要输入则诊断，不能选择一次 `-D` 蒙混。普通外部条件宏可以保留符号值，不要求枚举其所有整数值。
9. 已编译第三方库按实际可获得的固定接口处理；无接口按原有未定义符号策略，不猜测其其它配置。
10. 转译后的原型、定义、调用、wrapper、存储布局在同一源条件下保持一致。行为验证必须包括写入、别名和生命周期，不能只比较生成文本。

完整语句内拆分、dummy 列表、表达式、类型成员和 END 边界均属于源层处理范围；不能仅因分支不位于完整语句之间而拒绝已有支持语法。

## 2. 顶层结构与硬边界

```text
有序源事件 / guarded token DAG
    → SourceProgram（仅语法）
    → 收集 Scope / Declaration / Association / Reference / SyntheticSite
    → 按依赖批量求解实体、类型、常量、存储和过程
    → 绑定全部引用，建立全部操作及 ABI 计划
    → 统一名字分配、输出依赖与生命周期计划
    → validate_and_seal()
    → BoundProgram（不可变、无名字解析能力）
    → lowering(BoundProgram, EmissionContext)
    → 独立 CppIR → 验证 → emission
```

这是单一路径。无条件源是 guard=TRUE 的同一模型，不设普通文件走旧管线的运行期分流。

### 2.1 所有权

| 对象 | 可写期间 | 权威范围 | 禁止进入 BoundProgram 的内容 |
|---|---|---|---|
| SourceProgram | AST→HIR 构建期间；完成后冻结 | 源语法、结构、位置、条件事件 | HirSymbol、解析缓存、选中 build 的 cpp_type |
| SemanticBuilder | collect/solve/bind/plan 阶段 | 唯一语义工作区 | 不得由 lowering 持有 builder 或其回调 |
| BoundProgram | 一次发布，之后不可写 | 已绑定语义 HIR、实体、类型、操作、ABI/存储/输出计划 | 活表、可变 HIR/CppType、名称查询接口、捕获 builder 的闭包 |
| EmissionContext | 本次输出实例期间 | CppIR 临时量、已发射集合、输出位置 | global_symbols、callee_signatures、struct_bindings、源宏环境、语义查询服务 |
| CppIR | 构建与纯 C++ 变换期间 | C++ 表达与发射 | Fortran 名称查找、HIR 身份类、Fortran 类型推断 |

旧 `ScopedSymbolTable` 和旧 HIR 语义字段不是新模型的第二份投影。被替换家族的旧读取/写入必须同时删除。旧分支仅作算法和用例来源。

### 2.2 最小批量模型

不建立通用增量 FactStore、不将每次属性赋值包装成 revision 事务、不以运行时补快照实现冻结。

每次编译有一个 builder。其确定性工作项是 `CellKey=(subject ID, family, property)`；状态为 Pending、Solved(GuardedValue)、Conflict 或 Unsupported。收集完成后不得临时建立漏掉的显式声明；隐式实体由专门阶段建立。

求解器记录依赖边并按 SCC 处理。一个 property 的唯一 producer 发布一个最终值；相同结果重复发布幂等，冲突值不覆盖。语义阶段允许计算中的临时 refinement，但 bind/plan 不能消费 Pending。

若后阶段发现需要改变已终结上游事实，抛出 PhaseOrderViolation 并修正阶段/依赖；不能在 lowering 修补。构建计划前的合法循环在对应 SCC 内求解，不引入跨阶段旧结果缓存。结果已经发布后，上游变化必须使当前构建失败或重新开始该编译事务，不能继续使用旧 BoundProgram。

`CompilationID` 是源内容、固定 ABI 轴、外部候选域、规范语义结果的确定性摘要。它验证是否来自同一次构建，不承担通用增量版本管理。

## 3. 身份、条件值与记录

所有 ID 都由结构键建立；哈希仅为编码，intern 时保留并核对完整键。不得用对象地址、全局遍历计数、输出名字或显示名作为身份。

| 记录 | 结构键 / 必需内容 |
|---|---|
| FileID | discovery 中的规范输入身份；不以临时输出目录命名 |
| OriginID | FileID、源 span、include 调用链；重复展开有不同 ExpansionID |
| ExpansionID | 调用者 expansion、include 源位置、该位置的源内序号 |
| NodeID | OriginID、语法结构路径、同 span 内的字段/元素位置 |
| MacroEpochID | 完整 event OriginID 与平坦 predecessor anchor；epoch owner 内按源序证明 root/ordinal/前驱关系 |
| MacroCandidateSetID | SourceID、候选配置源序号、完整宏操作集合摘要；一个 ID 只标识一个不可变候选配置集 |
| ArmID | 条件组 OriginID 和源 arm 序号 |
| GuardID | 条件 arena 中的规范表达式身份，关联 epoch/来源 |
| ScopeID | FileID、父 ScopeID、scope 种类、建立节点 NodeID |
| UnitVariantID | 程序单元头 NodeID、owner ScopeID、源条件路径 |
| DeclarationID | owner ScopeID、声明 NodeID、声明项位置 |
| EntityID | 实体种类、定义 ScopeID、建立 DeclarationID/头部 anchor |
| ReferenceID | owner、语法 NodeID、引用字段位置；复制保留源 ID，另有 OutputInstanceID |
| AccessPlanID | ReferenceID 与该引用的互斥语义 GuardID；同一引用/guard 只允许一个 access path，冲突 path 不分配第二个 ID |
| TypeFinalProcedureID | TypeID、final procedure EntityID 与 procedure fact 的 GuardID；这是 TypeLayout 中 final procedure 关联的唯一身份，不复制 ProcedurePlan 特征 |
| OperationID | 语法 NodeID、操作种类、源内子操作位置 |
| WriteTransferPlanID | WRITE statement NodeID、计划种类与 source guard |
| WriteValueTemporaryID | WriteTransferPlanID、output-item NodeID 与 guard；只在对应 WRITE item 内稳定 |
| IntrinsicID / IntrinsicSpecificID / IntrinsicDummyID | 标准 edition + 封闭 catalog 中的 generic/specific/formal ordinal；不以源拼写、别名或发射名为身份 |
| IntrinsicRuntimeID / IntrinsicExpansionID / IntrinsicDefaultActionID / IntrinsicSelectorID | 版本化 intrinsic lowering catalog 中的 runtime routine、typed expansion、标准缺省动作及 selector 规则；不保存 C++ 名称或任意脚本 |
| IntrinsicResultRuleID / IntrinsicArgumentRuleID / IntrinsicOutputRuleID | 版本化 intrinsic catalog 中封闭的结果/实参/输出规则 tag；lookup 返回 frozen typed rule，不是字符串命令或 callback |
| IntrinsicCatalogVersion / IntrinsicEvaluationRuleID | compiler intrinsic catalog 内容版本及其中的 per-intrinsic 求值规则 tag；与标准 edition 一起锁定 |
| IntrinsicConversionID / CppIntrinsicPrimitiveID | 封闭转换 catalog 项及 CppIR primitive variant tag；不承载 lowering 脚本 |
| IntrinsicOperandID / IntrinsicEvaluationEventID | OperationID、源 actual NodeID 和对应的封闭 payload/event kind；不依赖 Python 对象地址或列表遍历序号 |
| HiddenSlotID | ProcedurePlanID、dummy EntityID、hidden slot kind 与该 dummy 下的 slot ordinal |
| CommonBlockID | CompilationID + named Fortran common-block identifier key，或该 compilation 的 blank common；不使用 C++ emitted name |
| EquivalenceSetID | ScopeID、EQUIVALENCE statement NodeID、该 statement 内 set ordinal |
| EquivalenceRegionID | ScopeID 与连通 component 的 canonical-sorted EquivalenceSetID 集合；跨语句传递关联后的单一本地 storage owner |
| StorageID | CompilationID + 唯一 StorageOwner variant（EntityID、EquivalenceRegionID 或 CommonBlockID） |
| StorageLocationID | StorageID、EntityID、storage-case GuardID；同一实体的条件布局臂身份不同 |
| StorageInitializationActionID | StorageID、Data/Block-Data source NodeID、动作序号与 source guard |
| StorageLayoutConfigID | CompilationID、FixedABITarget、StorageLayoutRuleVersionID 及 guard；不保存 C++ 类型名 |
| StorageLayoutRuleVersionID | 适用于 storage-size/alignment 计算的版本化 ABI/type-mapping 规则 catalog 项 |
| InitializationOnceDomainID | CompilationID、StorageID、该 storage 初始化动作 guard 的互斥 coverage cell、BeforeMainProgramEntry |
| DefaultInitializationPlanID | TypeID、目标 EntityID/组件路径、目标 guard 与默认值计划 case |
| DeallocationPlanID | SyntheticSiteID、目标 AccessPlanID 与 guard 下已选定的隐式 deallocation action |
| CppRuntimeRoutineID | CppIR runtime symbol catalog 的版本化 routine identity；C++ 字符串只由 emitter 的闭合投影表产生 |
| StandardClauseID | Fortran edition 与该版标准中的条款位置 |
| IntrinsicKeywordLexeme | Catalog 中 dummy keyword 的源拼写匹配元数据，不是实体 identity |
| SourceLabelID | caller ScopeID、定义该 label 的语句 NodeID、该 scope 内的源 label number；label number 是局部拼写组成，不可单独作 identity |
| ExternalTargetID | 结构键见 §6.1 的 `ExternalTargetIdentity` tagged cases |
| ExternalContractID | ExternalTargetID 与互斥 target-case GuardID；同一目标的不同接口/ABI guard 有不同 ID |
| FallbackSlotBudgetID | ExternalTargetID、source guard、`FallbackBudgetKind`；不使用裸过程名或输出符号名 |
| TypeID / StorageID | 定义实体/建立声明和必要结构参数；不含 C++ 拼写 |
| PlanID | OperationID 或过程实体 ID、计划种类 |
| CallPlanID | OperationID、target identity 与 target guard；同一次 defined operation 的 ABI 细节用此结构键唯一关联 |
| CallHiddenSlotID | CallPlanID、visible CallSlotOrdinal、HiddenSlotKind、同类槽序号与 guard；同一 actual 可有不同 kind 的多个 hidden slot |
| ArgumentTemporaryID | CallPlanID、CallSlotOrdinal、guard 与 slot 内临时序号；只在一个 ArgumentPlan 内稳定 |

`SourceLabelID` 的结构键为表中所列三元组；§6.1 只规定它如何与 alternate-return actual/continuation 关联，不建立第二种 label identity。`CallSlotOrdinal` 是零起始、满足 `n >= 0` 的 tuple 位置；`PhysicalArgumentPosition` 是一基、满足 `n >= 1` 的 ABI 位置。

CPP 条件组不是 Fortran scope。同显示名的不同文件、host、contained、BLOCK 或 interface body 必须有不同 ScopeID。互斥的整单元定义有不同 UnitVariantID。

### 3.1 GuardedValue

逻辑类型固定为：

```text
GuardedValue[T] = {
    domain: GuardID,
    cases: tuple[(guard: GuardID, value: T, provenance: tuple[OriginID])],
    missing: GuardID, conflict: GuardID, unknown: GuardID,
    evidence: CoverageEvidence
}
```

不能以 `Optional[T]` 混淆缺失、多值、未知和不存在。每个 case 都保留实体身份；两个实体事实值相同不等于同一个实体。

`restrict(D)` 对每个 case 求交。只删除证明为空的交集；UNKNOWN 保留。`require_single(D)` 必须先证明 D 被覆盖，再比较完整 typed value；不得只比 strategy 标签或 `str(value)`，不得取第一行。

`CoverageEvidence` 可来自完整源 arm 组、逐域作用域解析、ABI 计划构建或证明器，必须引用真实输入和覆盖域。覆盖判据为 `D ⇒ OR(case_guards)`，不要求 D 蕴含某一臂。对于不同答案，还要证明互斥或保留明确冲突域。无条件站点同样需要覆盖；公共 reader 内执行检查，不能只在无人调用的 helper 中检查。

读取器没有“缺少某 property 就返回 False”的默认规则。Role 是一个 typed record，`parameter/procedure/stmt_func` 等属性的单值与逐臂读取由同一字段定义派生；不存在两份手写字符串映射。`False` 是有效事实，空 cases 只表示域中无已知事实，并带明确 missing/unknown。

### 3.2 不可变表示

BoundProgram 的字段仅含 frozen/slots value、tuple、受控只读 ID 索引和不可变语法值。类型、dimensions、initializer、parameter、signature、layout 均递归不可变。`MappingProxyType` 包装仍可在别处修改的 dict 不合格；封存时复制并断开 builder 别名。

绑定结果不持有原始 HirSymbol 或 HirParam。ABI 所需类型以不可变 representation spec 存储；lowering 创建自己的 CppType 实例。新输出外壳不能共享模型内部的可变 list/对象。

## 4. 源层、CPP 语义与语法分叉

### 4.1 源事件与宏环境

`step2_preproc` 产出文本之外的结构化事件和 token DAG。保留固定/自由格式、续行、Hollerith、OpenMP 和 INCLUDE 的既有处理；宏选择功能替换为位置敏感的 guarded 环境。

物理行先识别完整 CPP directive，directive 不受 Fortran 固定格式列裁剪。非 directive 的续行/引号/Hollerith normalization 状态沿各 guard 边传播，仅在状态相同处合流；不能先把互斥臂的物理行拼成一个 Fortran 逻辑行。该状态是源 normalization continuation，不是全局宏配置。规范化逻辑 token 带回原始 span/expansion，进入 Fortran production 时再使用原有 fixed/free 语法规则。

每个宏槽保存 `(存在 guard, 对象/函数形式, 替换 token, epoch, Origin)`。define/undef 仅覆盖其活动域，兄弟域保留；条件合流产生 guarded 宏绑定。函数宏、token pasting、stringification 仅在受影响 token 区域展开；支持范围以已有源宏语法为下限，缺定义报告 Origin 和所缺输入。

外部宏输入由 `ExternalMacroCandidateSet` 封存：每个配置臂都有稳定 `MacroCandidateSetID`、selector GuardID、完整有序 `-D/-U` 操作、来源种类/路径/摘要及 `candidate_universe_complete`。ID 由 source identity、配置序号和操作集合摘要组成。每个 `ExternalMacroCandidate` 引用该 ID，并保留其名字、形式、替换 token 和同一 selector；R1-B 可从 selector 反查唯一候选配置及来源，不能只留下合成布尔 atom。selector 两两互斥。只有调用方声明候选全集完整时，selector 才可被约束为覆盖配置域；完整全集允许且必须显式表示一个空操作集臂。全集不完整时，未覆盖域仍是 UnknownMacroValue，不能解释为未定义。`compile_commands.json` 仅证明文件中观察到的宏操作集合，不自动证明外部配置全集完整。

若候选全集缺失/不完整，源层只对已识别的 syntax-macro 位置发 `InputMissing` 诊断；当前闭合的位置为声明前缀 `identifier :: ...`。其诊断携带 Origin、Guard、宏名和缺少的 candidate-set 输入。其它普通 Fortran 标识符不因全大写或未出现在候选表而被判为缺宏；后续 guarded parser 在其它 grammar 位置发现不能判定的语法宏时须按相同身份契约诊断。完整空候选全集表示唯一的空操作配置，不能与缺失输入合并。

`defined(M)`、未定义、定义为 0、数值条件必须区分。宏数值运算采用固定目标的 CPP 整数宽度、signed/unsigned 和短路语义。不得把数值关系当互相独立的布尔名字。

GuardArena 的 public 操作：`and/or/not/restrict/implies/disjoint/equivalent/satisfiable`；证明结果 YES/NO/UNKNOWN。先用恒等、源组互斥/完整性、selector 来源和常量计算，再在相关依赖域使用精确布尔/数值约束。资源不足为 UNKNOWN，不造 false、不提高全局配置枚举上限。

相同拼写的宏条件跨 epoch 不自动等价。selector 来源绑定 SourceEvent/ArmID/epoch。新 selector 用项目私有前缀，经整个输入与外部宏域查重；编码以结构身份确定，碰撞确定性换名。生成物不得使用 C++ 实现保留标识符。

一次编译含多个 `SourceProgram` 时，各源文件的 `GuardDomainSnapshot` 并入同一个编译级 `GuardArena`：初态外部环境 epoch 下对同一外部宏名的 `defined`/真值/符号比较原子（即使源内头文件随后用 `#if !defined M / #define M ...` 提供默认值，初态环境查询本身仍指向同一个外部构建环境）、展开全部源内宏后仅剩外部宏的残余条件、以及具有相同操作集合摘要的外部候选配置 selector 按外部宏名或候选配置身份跨文件合一；文件局部条件组/arm 原子以及源内宏展开错误产生的局部 `unknown` 原子均保留各自的 `SourceID`/`MacroEpochID`/`OriginID` 作用域键，不得跨文件或跨 epoch 合一。

### 4.1.1 R1-C3d：epoch DAG 与闭合 checkpoint

`MacroEpochAnchor(root_origin: OriginID, ordinal: NonNegativeOrdinal)` is a source-owner-local reference to an ordered epoch. `MacroEpochID(event_origin: OriginID, predecessor: MacroEpochAnchor|None)` retains the complete event identity; its own anchor is derived as root/0 for the environment event, or predecessor.root/(predecessor.ordinal+1). The predecessor is no longer a recursively embedded MacroEpochID. Ordinal alone is not an identity: the full root/event OriginIDs, source-owner scope and ordered predecessor relation are checked against the canonical epoch registry. Hashing or printing a token's epoch must not traverse the history. No truncated digest replaces the retained structural identity.

`MacroEpochSnapshot(epoch_id, updates: tuple[GuardedMacroSlot,...])` is the canonical **delta** record, despite its historical class name. The initial environment lists its initial slots; each subsequent define/undef event records its touched slot after the shared guard-local update algorithm. It is not a complete `slots` map, and no consumer may interpret it as one. `SourceMacroEnvironmentIndex` derives a per-name index of update ordinals and bindings; lookup validates the full epoch identity and selects the latest applicable source update by ordinal. It does not recursively walk or rebuild historical whole environments per token. The scanner's live current environment remains its producer state, not another persisted authority. Unknown external-candidate domains and binding order remain explicit. Real guard-dependent updates may change all prior residual bindings; their actual edge growth must be counted, not misreported as linear merely because epoch IDs are flat.

`SourceFile` now retains `source_id`, the owner's complete ordered `epoch_ids` registry, and `expansion_entries: tuple[SourceExpansionEntry(expansion_id, entry_epoch),...]`. Both source scanners record entries at actual expansion entry. Independent file decoding checks every event, paired raw directive text, definition token and text token against the local define/undef/include timeline from each entry. Include intervals are derived from the canonical epoch origins/expansion ancestry. An included file may lack the caller's events: its local entry is input context, not a proof of its global include position. Bundle/SourceProgram validation additionally attests every entry against the actual ordered owner/include traversal, rejecting a child whose entry and all local events/tokens were consistently retimed to another registered epoch. File identity/epoch registries must equal the owner registry; no second per-file history authority exists.

`SourceTokenDAG` retains that same immutable `source_bundle: SourceEventBundle` as its provenance owner, plus its canonical `epoch_ids`. A file-only DAG derives the bundle's epoch deltas from the already typed events using the same initial/update algorithms; it does not read or parse the source again. Independent DAG decode validates owner scope, event/include epoch order and delta contents, then reconstructs origin-to-epoch evidence from physical events and canonical single-binding macro replacements. Every normalized token must have the epoch of its actual source/expansion provenance; being a member of the registry is insufficient. The SourceProgram builder requires its input bundle and DAG owner to be exactly equal. Bundle and SourceProgram scopes are independently recomputed from the retained physical source contents, including repeated include instances; a standalone file owner is verified from its own contents in the file namespace, while a projected included file's global owner is attested at the bundle boundary.

All independently exposed SourceFile, SourceEventBundle, SourceTokenDAG and SourceProgram checkpoints use one closed source-specific codec. The root remains its tagged record; `checkpoint` contains `version`, full `source` scope, ordered epoch references and a topologically ordered `records` table. Each shared FileID/OriginID/SourceSpan/ExpansionID/MacroEpochID/MacroEpochAnchor, SourceToken, guarded slot/binding/definition value and GuardDomainSnapshot is represented once by its complete fields. A use is a typed `SourceRef(kind, index)` inheriting the enclosing `checkpoint.source` owner (or `SourceRef(source, kind, index)` when an explicit scope is attached, which must match `checkpoint.source`); file/DAG epoch views use `SourceEpochRegistryRef` into the same owner registry. Source syntax payloads retain their closed typed schema. The table is canonical by complete structural content, not by a shortened hash, and decoding returns the same frozen object for each reference.

Strict decode rejects missing, forward/cyclic, negative or boolean indices; incorrect kinds/field types; foreign scopes; duplicate canonical rows; conflicting/repeated epoch anchors; noncanonical predecessors; unreachable records; unknown fields/records; forged deltas; and inline encodings where a canonical reference is required. It validates each root's source/epoch authority before returning. There is no legacy inline-format fallback. The complete source structures and ordered macro semantics remain available after decoding.

The step3 `guarded_syntax` diagnostic view is an explicit reference to its `source_program`. The legacy AST `units` shell remains only for the R2 migration boundary; its embedded SourceFieldValueChoice values are scoped SourceProgramFieldRef records naming the canonical source NodeID. Embedded GuardedSyntaxChoice values at any AST depth are SourceProgramChoiceRef records carrying the canonical continuation key, source guard and complete ordered arm IDs/guards. The latter refer to the source choice provenance site and are distinct from field-node references; neither contains the AST arm payload. Both are emitted through the existing AST serializer's generic record callback. It must not recursively serialize another copy of tokens, epoch IDs or source payloads. This does not make the legacy AST a semantic authority and does not close R2 or later consumers.

### 4.2 解析算法

#### 4.2.1 R1-D 的统一 production machine 契约

本小节规定替换下文 bounded continuation routes 的目标接口；在全部迁移门禁通过前，不表示它们已经实现或 R1 已闭合。既有 Fortran grammar 是唯一 grammar。迁移将 `parser.py` 和 `_expr_mixin.py` 的有状态 recursive-descent 主体逐 production 显式化为 step kernel；普通 `FortranParser` 入口和 guarded 入口驱动相同 kernel，普通 AST 只由同一结果投影生成。不得保留原递归主体作为 fallback，也不得复制第二套 Fortran parser、快照 Python 调用栈或按宏配置重跑完整 suffix。

**状态和值的载体。** `ProductionID` 是封闭 grammar registry 中的枚举，不是方法名字符串动态分派。每个 production 有独立 frozen frame 类型、封闭 phase 枚举、显式输入/locals 和 child return port；例如 `HeaderFrame`、`ExpressionFrame`、`PrimaryFrame`、`BodyFrame` 和各 construct frame。`FrameID` 由源 activation anchor、父 FrameID、静态 call-site/return-port key 及源 occurrence identity 构成；源 occurrence 包含 ExpansionID，不能用全局分配序号或显示名。frame stack 是 persistent parent chain，活动任意深度 construct 通过其 frame/port 精确寻址，不按 unit.body[-1]、节点类别猜测或固定 IF/DO 深度恢复。一个 phase 的 step 只返回封闭 effect：`ReadToken`、`ScanLookahead`、`CallProduction`、`ReturnValue`、`NeedControl`、`WriteSyntax`、`EmitDiagnostic`、`Recover`、`Complete`。任何可暂停调用的返回后续代码必须是独立 phase；Python 局部变量不得跨 effect 隐式存活。

FrameID 的完整结构按 source-scoped canonical activation 图保存一次：记录含 ProductionID、规范 source-token/edge reference、父 FrameRef、static call-site/return-port、该源 activation occurrence；引用含 source scope 与表内身份，不能以裸 ordinal 当结构身份。运行期 intern key 使用已验证 canonical parent/source references 和本帧局部字段，比较/hash不递归展开父链；control stack skeleton 也逐节点 intern，并以 parent skeleton reference 合成，不在每个 work item 重走全栈。persistent frame链是共享结构，step/scheduler用迭代循环驱动。完整结构仍可沿表逐边验证；缓存hash不代替完整identity/冲突核验。R1不序列化临时frame；若未来checkpoint含它，必须使用同一source闭合表/引用而不能inline parent。扩展深度验证需跨越Python普通递归限制并检查frame/stack节点规模，不用raise recursionlimit掩盖。

kernel 的局部和返回值是 source 专用递归不可变的 `SyntaxBuildValue`：token/name、scalar、显式 absence、node、ordered list segment、typed mapping entry、source-backed choice，以及 production 专有结果和 grammar-control enums。所有成员递归不可变；tuple 包装可变 dict/list/AST 不满足此要求。`SyntaxBuildNode` 包含 syntax class、来源 anchor 和注册字段值；字段更新返回新 node value，共享的旧 node 绝不原地修改。work item 持有自己的根/返回值，prefix 可共享，后继写采用纯函数替换。该临时 build graph 只组织 source syntax，没有语义事实查询、revision/FactStore 或第二套实体权威；freeze 后唯一结果是 SourceProgram。普通 AST dataclass/dict 由最终无 choice 值投影，不能回流到 kernel。所有老 `append/extend/pop`、属性赋值、`__dict__` 写、索引 sidecar 修改和 pending context 修改，迁移为已注册 typed port 操作。

**派生类型说明中的类型参数。** Fortran 2018 R702、R754–R755 的 `derived-type-spec` 包含精确来源的 type-name，以及可选的有序 `type-param-spec-list`。数组构造器的 source type-spec 必须保留这两者，不能只保留类型名。每个参数项使用独立的 typed source 记录，保存该项的 source-scoped identity、可选 keyword 的 `SourceNameSyntax`、写出的 `=`、以及 `type-param-value`：表达式的源节点引用，或携带原始 token 的 `*` / `:` 标记（R701）。列表保留括号、逗号、源顺序及各项有效 guard；输入的条件选择保留原 ArmID 和 Guard，不能枚举宏配置，也不能把一个臂当作代表值。未写参数列表与写出的列表是不同的源语法；空列表或不符合上下文约束的标记必须产生有来源的诊断，不能伪装成省略列表。

上述记录只保存语法，不把 keyword 绑定到声明、不求值 kind/length、不推断默认值。strict codec 必须验证 type-name、keyword、标记和括号分隔符的原始 SourceToken/ExpansionID、参数所属 type-spec 与 guard、列表顺序及引用的表达式节点；缺失、跨来源、跨 guard、错序或伪造的关联均拒绝。后续语义家族负责 R701、C702、C793–C795 的上下文约束与类型参数绑定；不能从显示名或重新解析原始字符串恢复丢失的参数。

数组构造器的派生 `type-spec` 以 `derived_name: SourceNameSyntax` 指向类型名；仅当源中写出参数列表时增加 `type_parameters: SourceSequenceValue`。该 sequence 按源顺序包含原始括号/逗号的 `SourceTokenSlice`、`SourceTypeParameterSyntax` 和必要的 `SourceFieldValueChoice`，choice 臂以同样的 sequence 保存局部片段。`SourceTypeParameterSyntax` 含 source-scoped `NodeID`、可选 keyword 子句、`value`（表达式 `SourceChild`、保留 `*`/`:` token 的专用标记，或原始 source choice）及有效 `GuardID`。keyword 子句要么不存在，要么以 typed 记录同时保存 `SourceNameSyntax` 和 `=` 的 `SourceTokenSlice`；条件 keyword 子句保留原 source choice，各臂保存完整子句或空 sequence，不能把 keyword 和 `=` 从不同臂拼接。参数项身份由真实来源及其结构路径确定，不能只用配置相关序号。独立选择的共同前缀与后缀保持共享，codec 按各臂域验证标记、表达式、分隔符、列表顺序和所属身份。

`ReturnPort[P,R]` 指定调用者 frame、恢复 phase 和返回类型；`FieldPort[C,F]` 指定 syntax class/字段和字段类型；`ListPort[C,F,T]` 指定有序 item/segment 类型。port key 不接受任意属性字符串，字段必须在源 registry 中声明。临时 list 用 `EmptySegment|ItemSegment|ConcatSegment|ChoiceSegment` 表示，append 不展开 prior choices；选项列表内部的 ordinal/count 使用源序 segment 身份或已有 guarded ordinal profile，不生成配置世界索引。若后续 grammar 真正需要长度，才请求下述 control demand。C3a 的 dummy list 是此一般 port 的一个实例，不保留 marker-token 专用 grammar 路由。

**局部调度与合流。** cursor 直接引用 C3c normalizer 产生的 immutable logical-token DAG 和 segment offset、合流后继位置；fixed/free 列宽、续行、字符串/Hollerith 状态仍由同一 normalizer 持有，parser 不重做词法切分。lookahead 有自己的 persistent scan cursor 和 typed scanner phase，遇 choice 可暂停/恢复，不能先把所有 reachable tokens 展平成一条代表路径。它只识别既有 grammar 的 token shape，不执行语义分类。没有 choice 的 cursor 也是同一接口。

scheduler 遇 source choice 时从经过独立来源验证的原始 `continuation_key/source_guard/ArmID/guard` 建立局部分叉；active guard 从可信祖先路径传入并与每个原臂取交。fork 共享 immutable frame/值前缀，各自持有后继 frame delta、syntax/context writes 和诊断事务。不得从待验 arms 的 OR 自行定义 choice 域。arm 到达同一 DAG merge position 时进入 join queue；非 source 分叉引起的局部控制选择也必须携带它所检查值的原始 choice 依赖链，不能发明新的 CPP arm 或 guard atom。

输入能力是封闭 variant：`CanonicalSourceInput` 引用已通过 strict 校验的 SourceTokenDAG/owner、继承 arm path 和真实 token fragments；`AstOnlyTokenInput` 仅持有普通 lexer.Token及其诊断位置。两者使用同一 ReadToken/kernel，后者不含 ExpansionID/MacroEpoch 权威，也不能为此重建源事件包或套 active macro snapshot。内部token结果标明这项能力；SourceProgram freeze只接受 canonical source能力且核对owner/scope/domain/原始token引用。普通AST-only driver可以投影AST做既有lexer/parser测试，但它的结果不能伪装成可通过来源seal的SourceProgram。迁移中的ordinary wrapper只接受cursor和明确的concrete grammar scalar输入；任何AST/可变syntax输入均拒绝。若未迁移caller会把已投影AST作为lhs/target/expr送回kernel，必须把该caller纳入数据依赖闭包或取消该helper入口，不建立AST→build逆向lift。只作legacy AST输出构造的纯helper可供未迁移caller使用，但新kernel不得调用它。

Canonical token attestation 不仅检查 Origin→epoch。DAG 与 SourceProgram 显式保存 `SourceNormalizationConfig(producer,form,fc,fpp)`：producer 为 `DirectFile|ExpandedBundle`，form 为实际 effective `Fixed|Free`，fc/fpp 为原生产输入；producer policy不能从 SourceID字符串或当前环境猜测。strict DAG codec 在独立 bundle/epoch/invocation 校验后，从该 owner 和配置调用同一既有 producer/normalizer 重建 canonical DAG，精确核对 token spelling、源序、所有 choice arms/guards、contributing origins 和 invocation registry。该重放不调用codec，不复制normalizer，不枚举宏配置。直接文件 policy必须只有一个文件并与其重建的event bundle逐值一致；bundle policy使用既有include展开算法。SourceProgram 携同一配置，freeze前核验实际DAG，strict Program校验从自身可信source files/events重建normalized token集合并核对字段token。合法normalizer拼接/空白/列裁剪照原算法保留，不能用raw spelling与normalized spelling直接相等代替证明。

join 同时核对：(a) cursor/词法 framing position；(b) 每个仍活动 frame 的 ProductionID、phase、static call-site 与 return port 链；(c) 正在填写的 owner/field/list port；(d) 未完成的 grammar-control locals、lookahead 和 error-recovery phase；(e) 活动 lexical scope/grammar mode。不含 control 的 syntax locals 可按其返回/字段 schema 合成 choice；不能因它们不同而复制完整 continuation。成功 join 将每个臂的局部 syntax delta 放入原 source choice 下，再驱动共享后继一次。若两条路径 control shape 不同（如一臂已 END、一臂仍在 unit 内），保留这些必要的 frame alternatives，直到最小兼容 return port；既不强行合并，也不退回完整文件重放。相同后继在不同真实 grammar interpretation 下只解析必要的不同部分，相等的 source-native reduction 按完整来源/production/port identity 共享。不得取 `branch_checkpoints[0]` 作为其它臂的上下文。

工作项 key 是 cursor、control/return-port skeleton 和实际需要区分的 grammar control 值，不包含已经闭合的全部源条件或历史 syntax choices。syntax locals 和 per-key syntax context 差异保持为共享 choice 值；未查询差异不能扩展成全程序 context 笛卡尔积。两个独立字段只存两个 choice；一个操作真实地联合检查两个字段时才保留它依赖的组合。公共 suffix 的 parser reduction 计数与 canonical 节点/segment 数必须以扩展 N 的定向断言证明；不能仅凭工作队列合并的代码形状声称规模上界。

**显式 control demand。** `SyntaxBuildValue` 没有 Python truth-value、`len`、迭代、任意 getattr 或兼容旧 AST 的 `isinstance` 行为；这些操作在类型/运行时门禁中拒绝。数据投影 `ProjectField`、构造和 list concat 是保持 choice 的 typed 操作，不分叉。只有真实影响 grammar 消费/恢复的检查产生 `NeedControl`。Demand 是封闭 tagged union：`NeedTokenKind`、`NeedTokenSpelling`、`NeedLookaheadResult`、`NeedPresence`、`NeedSyntaxTag`、`NeedSequenceShape`、`NeedScalarPredicate`。参数分别限制为 token kind/保留字集合、注册 lookahead ID、可选返回类型、注册 syntax/result tag、empty/exact/minimum count、封闭比较操作。`ScalarPredicate` 操作限 equality/order/membership/prefix/suffix/character-class 和明确类型的操作数；新增谓词必须登记真实 grammar call-site，不能接收任意 Python lambda 或执行字节码。每个 production 的 phase 表必须逐项审清原 `if/while/isinstance/len/值判断` 与写操作，把纯 concrete helper、数据变换、grammar demand 和移出 parser 的语义计算分开。

Demand 只投影它引用的值：先按该值原始 source choice 依赖分割当前 active guard，计算每个 guard 下的 concrete grammar answer，再合并 answer 相同的控制域。未被读取的别名、另一字段和闭合条件不参与此分割。原 ArmID、继承路径和 token evidence 随值保留；guard 的简化不抹掉 provenance。数据结果如 name/expr/列表可保留 typed choices，不能为了执行一个 `if` 先选代表值。诊断没有成功返回值；失败域不是空列表或 absence 的另一种拼写。

**真实 child-return 检查与写入例。** `_parse_expression_primary` 的括号路径在消费 `(` 后 `CallProduction(Expression, left_port)`，恢复 `AFTER_PAREN_LEFT`，对返回的 `OptionalExpression` 执行 `NeedPresence`。若某域为 absence，则保留该域原失败/恢复行为；合法 sibling 的左表达式和 context 不受其部分写入影响。存在域再按同一 cursor 检查逗号：complex-literal 路径调用右表达式，`)` 后构造 typed components；普通括号路径在 `)` 后对左表达式做 `WriteSyntax(ParenthesizedPort, true)`。这一写是对 immutable 值的派生：父/兄弟引用的原左节点不变，带括号结果使用原表达式来源与注册的括号语法 port；不能对共享 `left.__dict__` 修改。返回 choice 保持 `OptionalExpression` 的 schema，由 caller 的 presence/tag demand 仅在实际需要时投影。complex-literal 的最终数值 kind/type 是 R3 的职责，不以 `_literal_is_double` 的参数值检查制造 grammar 分叉。

**语法上下文与语义边界。** lexical scope 身份取 enclosing unit/construct/interface 的真实 source anchor（含 ExpansionID）及 owner relation；名字仅是 lookup 拼写，不能作为 scope identity。parser context 只持有 grammar mode、活动 lexical scope stack、unit/construct phase、label/END matching、pending source directives/declarations 和接口 header 的未完成 syntax locals。必要的 syntax lookup 以 `(LexicalScopeSyntaxID, SyntaxRole, spelling)` 为 key，值是带原 choice 来源的不可变语法记录；不会查询未来语义符号表。跨 arm context 更新按 key 合成 choice，真正使用它的 grammar demand 才分域。不能把所有旧 parser cache 都提升为 guarded facts。

`_param_values/_host_param_names`、kind/length/ENUM constant 求值及已构造 `FortranType` 不参与源 grammar；`_declared_type_names/_output_format_names` 当前无 grammar read，其纯语义 cache 删除。literal 的 named kind 保存显式 `NamedKindSuffix(SourceNameSyntax)`，numeric suffix 为 `NumericKindSuffix(SourceToken)`，无 suffix 为 `NoKindSuffix`；SourceNameSyntax 保留源 name token/segment 来源及逐 segment 的规范拼写，可以包含原始 source choice，不能为得到一个完整 name 字符串先枚举相互独立的片段。不让 R3 从 raw literal 字符串重解析实体引用。declaration selector/inquiry 保存已有 expression/name source node，ENUM 保留有序可选 initializer。R3 统一绑定并求 kind/length/常量和 complex component type，原普通 4/8 精度行为在该 producer 家族验收。已有 `ast_to_hir` 将 `kind_name` 传到 HIR，`kind_resolution._resolve_literal_kinds` 可复用，但这不证明所有类型/精度 consumer 已闭合。R1 先完整保存显式源语法并登记未交付语义依赖；不为了重现旧 parser 折叠字段在兼容 adapter 重新建求值权威，也不把整个 R3 偷移入 R1。能由现有唯一 semantic producer 消费的普通投影可继续沿该链，其余明确报告后续家族依赖；最终原功能/精度标准保持，不以 R1 源语法验收宣称语义完成。

位置 I/O operand 保留 `PositionalIoOperand(expression|asterisk, source_ordinal)`；namelist 名与 format 名的关联归 R7，不读 `_namelist_groups` 决定语法。现有 `namelist_resolve_pass` 的裸 fmt-name 兼容重分类仅处理 WRITE/PRINT/TYPE，不能证明 READ/internal-file 已接手。R7 必须从显式 positional syntax 绑定 group/format 并验证 READ/WRITE/internal/external 与显式 NML=，不能靠裸字符串重建源结构；R1 将此依赖保留为待交付，不在 adapter 新建 membership 表。module procedure body 保留 `MODULE PROCEDURE name` header、own specification/body、ancestor syntax relation；interface body 保存真实 procedure/declaration syntax，而不是 C++ 类型字符串 map。R3 通过真实 scope/interface anchors 关联并继承声明及类型，R4 发布 Procedure/Call/ABI。现有 `ast_to_hir._build_hir_unit`、`iface_dummies`/symbol collection 只作为待迁移 consumer 落点库存，不等于已经完成该链；R1 不再由 `_scope_units` 选择/合成 parser AST，也不在 compatibility shell 重建同一语义。名字/type/namelist 的合法 arm 差异因此不会迫使相同 token suffix 进行语义世界枚举。

**三个代表 production 的可恢复路由。** 以下 locals 均是显式 typed 值；`Call(X)->p` 表示调用 child 后只能回指定 phase/port。

| Frame / phase | 保留 locals 与调用/返回路由 |
|---|---|
| Header: PREFIX / NAME / AFTER_NAME | unit-kind/prefix flags/type-spec port/header anchor；`Call(Name)->name_port`；`NeedSequenceShape(nonempty name)` 后在错误域发 expected-name 诊断，不丢 sibling |
| Header: PARAMS / AFTER_PARAMS / SUFFIX | `Call(DummyList)->params_port`、独立 guarded alternate-return profile；type/result/BIND suffix 经自身 child ports。每个 header 字段可存 scalar/name/node/list choice，不限 external 或 dummy 项 |
| Header: BODY / AFTER_BODY / CONTAINS / CLOSE | `Call(UnitBody)->body_port`；返回原因是 `AtContains|AtUnitEnd|AtNextUnit|EOF`，不是猜最后节点。CONTAINS 转 contained-unit list，unit end 返回 enclosing unit/interface/root caller；header未闭合的其它臂保留自身 frame |
| Pratt: PRIMARY / AFTER_PRIMARY | locals `min_prec, stop_at_logical`；`Call(Primary)->lhs_port`，`NeedPresence(lhs)` 明确原 None return |
| Pratt: OPERATOR / RHS / AFTER_RHS | op token/precedence/associativity/right_stop；`Call(Expression(next_min_prec,right_stop))->rhs_port`；presence 后纯构造 BinaryOp，lhs/rhs 字段可各含独立 choices，不能先取一臂 |
| Pratt: MEMBER / SUBSTRING / RETURN | `Call(MemberSuffix(lhs))->lhs_port`、`Call(SubstringSuffix(lhs))->SuffixResult(Unchanged|Replaced)`；用返回 tag 替代 `sub is left`。共有 RHS/member tail 由一个 continuation 解析，语法真正不同的 suffix 保留必要控制分叉 |
| Construct: HEADER / BODY / BRANCH_HEADER | IF condition、DO controls、SELECT/WHERE/FORALL/ASSOCIATE/BLOCK 各专有 header locals；body child port 指向该 construct 的实际 active list；递归 construct 直接 push 同类 frame，没有深度判定 |
| Construct: AFTER_CHILD / NEXT_PHASE / END | statement return 是 `NoStatement|OneStatement|StatementSegment|Boundary`；Boundary enum 分 `ElseIf,Else,Case,ElseWhere,Contains,ConstructEnd,UnitEnd,EOF` 并携原 token。只有 owner grammar 可消费/解释；IF 的后续 ELSEIF/ELSE 连续选择循环同一 phase 算法，不能最后子节点回查 |

interface/unit/contained 共享 header/statement/type-spec productions，通过 grammar mode 限定合法 forms；不是 external/direct-only 入口判定。条件 END 可使某臂弹栈返回，而另臂仍在 body；条件 CONTAINS 可使某臂进入内部单位列表，另一臂留在 specification/execution。scheduler 保留这两种必要控制解释，各自用相同 grammar 消费后继，达到相同 caller port 后再 join。type/interface body 的自身 CONTAINS/END 有自己的 Boundary owner，不与 host unit 混同；旧 declaration/execution phase 投影由 typed source-order records 保存。

**field/return choice 的真实模型和全链 consumer。** `SourceFieldValueChoice` 继续是 source-backed syntax value，不是向 AST str 字段塞 wrapper。新增封闭 `SourcePortSchema`：以 `(SourceSyntaxClass, FieldKey)` 或 `(ProductionID, ReturnKey)` 登记 `Token/Name/Scalar/Optional/Expression/Node/OrderedSegment/Mapping/Actual/Dummy/ProductionResult` 的精确类型、合法 absence、element schema、guard/domain 与 source-token lineage 规则。生产专有 header/expr/boundary 返回只存在临时 kernel；freeze 到已注册 source field 时必须变成该字段 schema 的值，不能把 frame/port/control locals 存进 SourceProgram。顺序 syntax children 的差异用 SourceChoice；标量/name/expression/slot/可选字段差异用 SourceFieldValueChoice，其 alternatives payload 按该字段 schema 递归校验。不存在的合法项用声明的 absence，失败臂用 NoSourceValue + SourceSyntaxDiagnostic，不能互换。

SourceNameSyntax、literal kind suffix、positional I/O operand、module-procedure/interface header 是源专用 typed records，加入 SourceSyntaxValue union 和封闭 codec registry；SOURCE_AST_FIELD_REGISTRY 仍严格描述普通 AST 投影，SOURCE_PROGRAM_NODE_FIELD_REGISTRY 单独声明这些 source-native 字段及兼容投影关系。不能为迁移放宽成 Any、任意 dict 或取消 registry 一致性检查。SourceActual/SourceDummyArgument/每个 field slot 的 source_guard 必须等于可信 ancestor/arm 域，保留 C3b 的严格门禁。

所有 choice 必须引用其原 canonical source choice key（CPP event 或 macro invocation/epoch/arm 独立证据），携继承路径而不复制一份可独立更改的源 choice 权威。同一原选择可以影响多个字段，因此 field-choice NodeID 除原 choice key/inherited guard 外必须包含 `SourcePortKey(owner syntax address, registered field/segment route)`；该 port key 与 provenance key 分开保存并由 builder/codec 同一 factory 重算，不能修改原 continuation_key 来冒充另一个 source choice。子序列 SourceChoice 的引用也包含其真实 owner/list port，避免同一来源投影在不同字段发生引用歧义。局部 delayed Demand 的投影在 freeze 时沿该依赖路径包装原 choice：逐层保留 ArmID 和 guard，单臂只在可信 inherited domain 内消除。strict 来源遍历从 source roots/validated parent arm 传域，核验 payload origins/token sequence、原始 arm identity、精确 guard/coverage、port schema 和共享 node owner；不得由结果 choices 的 OR 或待验节点互相证明有效域。node 共享只在完整 source identity、syntax class、registered fields 及 inherited domain 可兼容时发生，不按名称/显示字符串/遍历序号猜测。

原子 consumer 链是：event/token DAG 与 C3c cursor → 同一 production machine → typed immutable syntax graph → source_program_builder/field registry/body phase与actual/dummy投影 → 所有直接/间接 child/choice/value walker → source_checkpoint strict codec和source provenance → step3 SourceProgramSyntaxView、SourceProgramChoiceRef/SourceProgramFieldRef → 普通 AST 兼容投影。新增 source record 必须在这一整条链同时登记；Step3 引用 canonical complete choice/field identity，禁止 inline payload 或把任意 return choice 猜成节点引用。C3d epoch/ref checkpoint 不增加旧格式 fallback。复用统一 source value walker覆盖 node/sequence/mapping/actual/dummy/field choice，注册完整性测试要求新 variant 必有处理器；不能只修 unit.body 或 IF.then_body。

**事务与错误臂。** 分叉从同一 immutable state进入，各自的 speculative nodes、field/list替换、scope transitions、pending declarations/directives 和诊断属于本臂 transaction。完成一个 production 才发布其 typed result/write delta。失败丢弃该臂未完成的 writes，恢复 frame 按既有 grammar error recovery同步到有来源的 token 边界，诊断和失败域保留；其它臂不承受它的 AST/context 残留。错误域随后能否继续由原有 recovery规则决定，不能把错误 arm 当成功空 statement 来 join。事务不是深复制整个 AST；合法 prefix 先递归 freeze，错误和 sibling 都不能改它。重复 include、相关 nested macro、外部候选与未覆盖域继续由 C3b–d provenance contract约束。

**迁移与生产门禁。** 按真实有状态 call graph 的 SCC 及其未迁移 child 闭包安排增量；图必须包含精确 dispatch/callback/局部 parser receiver 边。每个 production/闭合组件在同一增量删除旧递归主体并接入新 kernel，普通 wrapper 立即驱动同一 kernel；不能先复制完整 grammar 等以后再删。kernel 只能直接调用已审纯 helper，所有有状态 child 必须 `CallProduction`，不能通过旧 parser callback 绕过 frame/事务。typed values/ports、来源/schema/codec/walker与普通结果投影跟首个真实组件一起进入生产链，不交付只新增不可达接口的“框架完成”。旧 bounded guarded driver 可以作为明确未迁移的整体暂留，但不能成为已迁移 production 的备用或支持范围 fallback。每个增量保留准确未闭合 R1边界；最终删除字符串 continuation 栈、deepcopy-unit/last-child 恢复、marker dummy route、context-divergent suffix 重跑及 `_parse_open_if_choice/_parse_open_if_else_choice/_parse_open_if_elseif_choice/_parse_open_do_choice` 和 external/direct-only dispatch。组件完成不等于 R1退出。

定向门禁逐项验证：任意扩展深度的同一算法；相邻/nested/后续branch phases；program/module/external/contained/interface/submodule；header/expression/member及多个独立字段；条件END/CONTAINS与不同合法grammar modes；坏臂与合法sibling；fixed/free实际normalizer；重复include。全部经过生产 step2→DAG→parser→SourceProgram→JSON strict roundtrip，检查所有原 ArmID/guard/token、源序/域和共同suffix的解析次数与typed graph规模。原 R1退出条件、Unsupported清单及C3a–d正交/来源负测保持。方法分类未遗漏不等于功能验收；每次实际迁移仍需审phase/locals/returns/early errors/Demands/writes及适当的定向验证。

#### 4.2.2 迁移前已实现范围及待删除的 bounded routes

以下段落记录 R1-D 原子切换前的实际实现限制，不是允许新 kernel 继续拒绝同类合法输入的长期豁免。

token DAG 的边是普通顺序、guarded arm 和 endif 合流。parser 工作项键为 `(continuation, token_position, open_construct_stack)`，guard 作为工作项值；不得把所有已见独立条件塞进键而复制后续全程序。

1. 对当前语法实际遇到的分叉建立局部 continuation；每臂使用同一已有 Fortran production 解析。
2. 相同位置、continuation 和栈可合流，guard 求 OR，保留带来源的语法替代。
3. 完整 declaration/statement/unit 完成后立即共享后继 continuation。共同前后缀共享，不复制无关 unit。
4. 无法在当前 production 合流时提升到最小完整祖先；未列入下述已实现窄范围的 header、dummy 列表、表达式、成员、END/CONTAINS 边界仍须保留 guard 并显式报告 Unsupported。
5. 语法错误保留在其域。合法但 production/宏输入尚未支持标 Unsupported；不得归为无效 Fortran 以绕过实现。

单位内部的 statement-boundary choice 不构成完整单位边界。parser work item 必须持有 `ParserContinuation`、正在构造的 unit node/body、当前 body grammar phase、开放 construct stack 和 GuardID；`ParserContinuation` 包含参数/类型/namelist/name classification、pending declaration/directive 与 scope-unit registry。每个 SourceChoice arm 从该 work item 的独立快照进入同一既有 `specification-stmt` / `execution-part-construct` productions，不重新按宏配置解析全文件。不同 parser context 的 cursor 可以并存；不得选择一个 arm 的 registries 作为其他 arm 的代表。相同 continuation/context 的 arm 可在其语法 delta 被 `GuardedSyntaxChoice` 保存后合流，共同后缀只解析、存储一次。上下文不同的 cursor 对同一后缀分别使用既有 grammar；结构相同的后缀节点按同一 source token identity 提取并共享，只有 AST interpretation 不同的最小后缀才保留 guard choice。若后续 grammar 仍无法消费某臂，诊断必须关联该 arm 的 GuardID 与源位置，兄弟臂照常保留。

当前 parser continuation tranche 支持 unit 顶层直接 `DO` 的执行 body statement-boundary choice：分叉点的 construct stack 必须恰为 `("DO",)`，活动 `DoLoop` 是 unit body 最后节点，各 arm 只含完整 DO-body statements、保留同一活动 DO 和 parser context，`END DO` 及后续 unit statement 位于共享 continuation。每个 arm 的 statement delta 存为该 `DoLoop.body` 中一个 `GuardedSyntaxChoice`；嵌套/相邻 body choices 递归处理，共同 DO-body 与 DO 外后缀各只解析一次。坏 arm 保存 `SourceSyntaxDiagnostic`，合法 sibling 和共享后缀继续解析。选择在 DO header、嵌套 DO/其他 construct 内、arm 自行关闭 DO、module-contained procedure 或导致 parser context 分歧时，当前实现返回带 guard/source location 的显式 unsupported/diagnostic；这些形式仍是 R1 parser coverage gap，不得退回选 active arm。

当前 parser continuation tranche 支持外部 main program/external subprogram unit body 中直接 block IF 的 THEN-body statement-boundary choice：分叉点的 open-construct stack 必须恰为 `("IF",)`，IF branch-phase stack 必须恰为 `("THEN",)`，且活动 `IfBlock` 是该 external unit body 最后节点并尚无 ELSEIF/ELSE 分支。每个 source-choice arm 从完整 continuation snapshot 独立进入既有 statement productions；arm 只能增加完整 THEN statements，结束时必须仍保留同一 IF/THEN continuation，且 arms 的 parser context 必须相同。arm delta 以一个 `GuardedSyntaxChoice` 追加到该 `IfBlock.then_body`。共同 THEN 后缀由同一 parser continuation 解析一次，随后既有 block-IF production 只消费一次共享 `END IF`，并只解析一次 IF 后 unit suffix。嵌套/相邻 choices 仅在仍位于同一直接 THEN body 且不改变 continuation 时支持；语法错误留在对应 guard/origin 的 `SourceSyntaxDiagnostic`，合法 sibling 与 shared suffix 保留。choice 出现在 IF header、ELSEIF body、嵌套 IF 或其它 open construct 内，arm 自行消费 ELSE/ELSEIF/END IF，或 arm 改变 parser context 时，当前实现返回带该 choice 源位置和相关 guard 的显式 diagnostic/Unsupported；不得选择 active arm 或把 shared tail 复制到每个 arm。

R1-C2d 将同一 bounded route 扩展到该直接 block IF 的 ELSE-body statement-boundary choice：分叉时 stack/phase 必须分别为 `("IF",)`/`("ELSE",)`，活动 `IfBlock` 仍是 external unit body 最后节点；已解析的 THEN 与可选 ELSEIF 内容留在该节点，choice arms 只能增加完整 `else_body` statements。所有 arm 必须保留同一 IF/ELSE continuation 和相等 parser context；nested/adjacent choices 仅在该 ELSE body 内递归处理。共享 ELSE 后缀由同一 continuation 解析一次，既有 parser 只消费一次共享 `END IF`，unit 后缀也只解析一次；坏臂保留自己的 `SourceSyntaxDiagnostic`，合法 sibling 与公共尾缀保留。choice 出现在 ELSEIF body、IF header、嵌套 IF/其它 open construct，arm 内出现重复 ELSE/ELSEIF/END IF，或 arm 改变 parser context 时，仍须返回带 choice 源位置和有效 guard 的显式 diagnostic/Unsupported。

R1-C2e 在相同 external-unit/direct-IfBlock 范围内支持 ELSE IF 分支 body choice：分叉时 stack/phase 必须分别为 `("IF",)`/`("ELSEIF",)`，活动 root `IfBlock` 必须位于 unit body 末尾，当前语法条件保留在它的最后一个 `else_if_blocks` 子节点中。arms 只能向该子节点的 `then_body` 添加完整 statement delta，且继续持有同一 root IF、同一 ELSEIF condition 与 ELSEIF phase；解析器上下文必须相同。condition 不在 choice arms 内重算或丢弃。当前 ELSEIF body 中的 nested/adjacent choices 存为该 `then_body` 的 GuardedSyntaxChoice；其共同尾缀、之后未分叉的 ELSEIF/ELSE/END IF continuation 和 IF 后 unit suffix 都只经现有 grammar 消费一次。arm 语法错误保留为带有效继承 guard 和源位置的 `SourceSyntaxDiagnostic`；arm context 不同或 continuation 不再属于当前 ELSEIF body 时，返回同样带 choice location/effective guards 的显式 diagnostic/Unsupported。当前不支持在一个 ELSEIF body 分叉后，再于共享后续 ELSEIF/ELSE body 的另一个 choice 处分叉；这类情况须显式诊断。任何 host 的 `CONTAINS` 中由 main program、subprogram、module 或 submodule 包含的 contained/internal/module procedure 虽也有 IF construct，目前均不进入此 external-unit continuation route；其中的 THEN/ELSE/ELSEIF-body choice 明确仍 unsupported，并保留 guard/location 诊断。该边界不代表其它 unit-internal grammar positions 已支持；header、dummy、expression、member、CONTAINS 内部 choices 仍是 R1 gaps。

R1-C3a 支持 external `SUBROUTINE` 与 `FUNCTION` header 的 dummy-argument-list choice。分叉必须位于既有 dummy-list production 的一项边界；共同前缀、右括号和后续 header/unit body 仍由同一既有 parser production 消费一次。每个 arm 独立调用现有 subroutine/function dummy parser；结果以 `SourceFieldValueChoice` 写入该 AST 字段，而不是 `GuardedSyntaxChoice`（后者只表示语法 child 节点）。`SourceProgram` 中共同 prefix/suffix 和每个 arm 的普通 dummy 均统一表示为 `SourceDummyArgument`；每个槽自身携带稳定 NodeID、typed mapping value 和精确 source-token identities，arm 级 token 序列仅作原始来源证据，不替代 slot→token 关联。Fortran 2018 R1535/R1536（§15.6.2.2）规定 SUBROUTINE `dummy-arg` 可为名字或 `*`；R1530/R1531（§15.6.2.1）将 FUNCTION 列表规定为 `dummy-arg-name-list`，因此 alternate-return `*` 只允许 SUBROUTINE grammar。共同 `*` 的序号由 `SourceGuardedOrdinal(base, increments)` 表示：每个 `SourceGuardedOrdinalTerm` 指向同一 params 序列中一个更早的 `SourceFieldValueChoice`，并携该 choice arm 的有效 guard 与正增量；在任一配置下，序号等于 base 加上该配置命中的各项增量。此加法表示独立 choices，不枚举无关 choices 的笛卡尔积。Builder 与 strict codec 均从先前每个 SourceDummyArgument/SourceFieldValueChoice 的源 payload 重算 count profile，并要求 guarded ordinal 与完整预期 base、term key、guard、increment 序列精确相等；term key 必须唯一引用前置 dummy choice，term guard 必须证明蕴含该 choice 的某个原始 arm guard。缺项、多项、伪造项、重复或域外引用均拒绝。FUNCTION 的 `*` arm 保存为该臂带 Origin 的 `SourceSyntaxDiagnostic` 且 payload 必须是 `NoSourceValue`，不使合法 sibling 失效；成功 arm 必须是 `NoSourceDiagnostic` 且携带解析值。Strict codec 拒绝诊断与 payload 交叉组合，避免错误臂被伪装成成功空值或成功 parsed arm 被伪标错误。Field-choice 的 NodeID、SourceAlternativeID、GuardID、OriginID、SourceDummyArgument NodeID 及 source tokens 都由 strict codec 验证。每个 `SourceFieldValueChoice.source_guard` 是原 SourceTokenDAG choice 在当前继承分支内的权威有效域；它等于该 guard-local choice alternatives guard 的 OR，不能由被投影后的 arms 自行定义。相同 continuation key 在不同继承域中出现时，NodeID identity path 还包含 source_guard 的稳定 digest，避免把不同 guard-local projection 折叠成同一记录。对 CPP 条件 choice，codec 以独立保存的 `SourceConditionalArmEvent` 为权威，核验完整 ArmID 集合、每个投影 `alternative.guard` 与该 arm event 的有效 guard 等价，以及 `source_guard` 与这些有效 guard 的析取等价；因此所有 arms 同步缩小并重算 source_guard 仍会被拒绝。替代 guard 必须在共享 GuardDomain 中两两互斥并覆盖原 choice 域；无法证明互斥、覆盖或原始 arm identity 时，SourceProgram seal 失败并报告源锚点，不能把 UNKNOWN 当成通过。external 识别以既有 parser 前缀 continuation 为据；若当前前缀已进入任一 host 的 `CONTAINS`，该 choice 不得走此 external header route，必须返回带源位置和有效 guard 的 Unsupported，而不能把 header token 当成 host body 语句。ENTRY、接口体、contained/internal/module procedure 的 dummy-list choice，以及 header 其它字段的 choice 仍未由此切片支持。

对于独立的条件 dummy slots，当前线性共享实现仅在每个已分叉 continuation 都没有未消费 physical line、normalizer 已完成输出队列为空，且对应固定/自由格式 logical prefix 的末尾经该格式 lexer 确认为逗号 token 时，才把该 prefix 发出为不带合成 EOL 的共享 token 序列。固定格式先按 column 6 消费真实续行标记；切点后第一条续行按已输出 logical prefix 续接，字符来源仍指回物理 token，合成逻辑 EOL 归属真正结束该 logical statement 的最后物理行。这样 `N` 个顺序 conditional dummy slots 在 SourceTokenDAG 与 SourceProgram 中各保留 `N` 个原始 choice，而不形成 prior-arm × next-choice 的乘积；每个 choice 的 AlternativeID/GuardID 保持原样。branch-dependent alternate-return index 在 choices 内及共同 suffix 都按前置 guard profile 表达并由 codec 重算。其它未能由同格式 lexer 证明的 header/separator 状态（包括 dangling string/Hollerith、未消费 fixed/free continuation prefix、空臂造成不同 suffix boundary、非逗号 delimiter）不属于这项线性 factorization guarantee；本节不宣称它们已满足 O(N)，需由独立边界用例确认后再扩展，不能用宏配置枚举掩盖增长。

R1-C3c extends that sharing rule to independent macro choices within one unfinished physical dummy-list line. The cursor retains an explicit `physical_fragment` state. Before entering the next source choice, it previews the pending logical/physical prefix through the same existing fixed/free normalizer and accepts a cut only when the existing Fortran lexer proves that the final significant token is an actual comma delimiter. A comma inside a quoted literal, Hollerith payload or inline comment is not a boundary. A partial free-form line is previewed as a continuing fragment, so a leading `&` is not mistaken for an actual end-of-line marker. The mapped prefix is emitted without a logical EOL; each branch retains its original SourceAlternativeID, guard and source-token lineage. The common successor is normalized once after equivalent continuation states merge. Commas may belong to a common source prefix or to the individual replacement arms; related nested expansions remain nested while an independent following choice is shared.

For fixed form, discarding the consumed physical prefix is legal only after proving that all remaining paths of that physical line fit the existing column limit. A memoized suffix-width summary over DAG edges supplies a conservative upper bound; it does not enumerate macro configurations. The full current prefix uses the existing compiler-specific tab expansion. Remaining code-column tabs occupy one column in both supported modes. Once column clipping is proven irrelevant, suffix fragments are framed in the statement field for that same physical line, and the cursor still carries the existing `fc`, `fpp` and logical-continuation state. A real physical EOL clears the fragment marker; subsequent column-6 continuations are consumed by the existing fixed normalizer. When clipping may distinguish the arms, the original physical records and guarded cursors remain intact. This is a retained source dependency, not permission to ignore a column boundary or reject the input. The same rule retains unresolved lexical context until the existing normalizer can determine it. The prior complete-physical-line comma factoring remains available for actual source continuations.

The parser's existing normalized dummy-list route continues to consume the resulting logical token fragments and common unit suffix once. No second parser, macro-configuration enumeration, new unsupported exemption or source-provenance fallback is introduced. Independent same-line slots must retain N original DAG/field choices, exact arm identities/guards and a single common suffix; the guarded alternate-return profile is still reconstructed from those typed slots. This establishes structural sharing of those source choices. R1-C3d supplies the flat epoch/delta/reference checkpoint contract above; total representation size must still be measured against its actual canonical graph, including genuinely dependent binding edges.

AST→HIR 是唯一读取原 dict AST 的位置。SourceProgram 中区分有序 specification、execution、contained units、source directive/event；声明不通过执行 body 的偶然位置推断归属。AST 按既有 purge 边界销毁。

program-unit 的 AST `body` 在 SourceProgram 中投影为 frozen `SourceUnitBodySyntax(specification_items, execution_items, contained_units, source_directives, source_order)`。每个 source-order 项是带 `SourceUnitBodyPhase` tag 的 `SourceUnitBodyItem`，引用对应 `SourceChild` 或 `SourceChoice`；普通 phase 列表与 `source_order` 必须逐 ID 一一相等且不得重复。若一个 guarded choice 的不同 arms 跨 specification/execution phase，choice 只在 `source_order` 保存一次，标记 `phase=Guarded`，并由 `SourceUnitBodyAlternativePhase(guard, item_phases)` 按每 arm 的源序记录 phase；不得把同一 choice 重复放进 specification 和 execution 两个列表。每个 arm 的 `item_phases` 必须根据对应 SourceNode 的注册语法类重新计算并与 codec 输入一致；嵌套选择递归合并相同 phase，混合或空 choice 保留 Guarded。`SourceAlternative.diagnostic` 必须是 `NoSourceDiagnostic` 或含 OriginID 与 parser message 的 `SourceSyntaxDiagnostic`，不能以 `None` 表示无诊断；错误 arm 与其 GuardID、位置一同保存，不能丢臂或把 sibling 报错。specification 分类来自 parser AST 的声明/use/data/type/interface production；可执行 statement/construct 来自 executable productions；CPP/OpenMP source directive 独立保留，不伪装成任一 phase。每个 child 自身持有 source guard，choice 的每个 arm 持有自己的 guard。`contains` 只由 `contained_units` 表达，不复制成第二个 AST field payload。此投影使用 parser production 的节点类别，不按 AST body 中的偶然位置切分。`SOURCE_AST_FIELD_REGISTRY` 仍与所有 parser dataclass 的原始声明字段完全一致；独立的 `SOURCE_PROGRAM_NODE_FIELD_REGISTRY` 只定义这个投影，单元的 `body/contains` 合成一个 typed body，不能把 raw list 当执行区。

每个 `CALL` 或函数引用 actual 在 SourceProgram 中是 frozen `SourceActual(actual_id: NodeID, source_ordinal, keyword, value, parenthesized)`，保留 0-based 源序号、显式 `NoActualKeyword|ActualKeywordToken(spelling, origin)` 和括号语法。普通 actual 是 `ExpressionActual(expression_node: NodeID)`；仓库支持的 legacy `%VAL(expr)` 扩展是 `PercentValueActual(expression_node: NodeID, introducer_origin)`，其中 SourceActual 的 NodeID 身份属于 `%VAL` 包装语法，内层 expression 保留自己的 NodeID。`Call`/`FunctionCall` 的 SourceProgram projection 将 `args` 投影为 `actuals`，不复制 parser 的 `keyword_args`、`paren_args` 或 `by_val_args` 位置索引 sidecar；原 AST dataclass registry 仍逐项完整记录这些 parser fields，独立的 SourceProgram projection registry 显式规定替换关系。关键词保留源码拼写和其 keyword-token OriginID，不使用 parser 可能规范化的小写 sidecar 名。Seal 验证每个 expression NodeID 存在、actual ID 唯一且不与语法节点 ID 冲突、ordinal 非负且在每个 call 内连续、普通 actual ID 的 OriginID 等于表达式节点 OriginID、`%VAL` actual ID 的 OriginID 等于 introducer OriginID。该记录只表达源语法，不含解析后的实体、ABI 类或 cpp_type。parser 已证明 `%VAL` 标记由 `CALL` actual 语法识别；不得由 lowering 再解析 token，也不得用位置索引 sidecar 代替 NodeID 关联。

SourceProgram 由既有 parser productions 生成，不把 AST dict 当成 payload 存入节点。每个 parser AST dataclass 有独立的封闭 `SourceSyntaxClass` tag，并在 registry 中逐字段登记；`SourceNode` 的 `syntax_class` 与其有序 `SourceField.field_key` 必须和该 AST class 的声明字段逐项一致。parser 当前两个动态语法扩展也需显式登记：`ASTNode.loop_name` 是可选的 construct-name token，`IoStatement.dynamic_specifiers` 是已解析但没有 dataclass 专属槽的有序 specifier map；其它未登记动态属性使 bridge 失败。结构子节点使用 `SourceChild(NodeID)`，语法条件的可选臂使用 `SourceChoice(SourceAlternative(...))`，标量/序列/映射及显式缺值分别使用封闭的 `SourceScalarValue`、`SourceSequenceValue`、`SourceMappingValue`、`NoSourceValue`；不得把任意 AST/dict 塞入字符串或无类型字段。AST 位置字段由 `OriginID` 承载，节点 ID 为 `NodeID(origin, structural_path)`。registry 与 parser AST dataclass 的类/字段集和上述动态字段集有静态一致性检查；新增/漏登记节点或字段立即失败。

每个 `SourceFile` 以有序 `root_items: tuple[SourceChild|SourceChoice,...]` 引用其语法源起始于该物理文件的根节点；include 展开产生的顶层语法根归属其节点 OriginID 所属的被包含文件，重复 include 在同一文件的根列表中分别保存不同 `ExpansionID`/`NodeID`。根级条件选择保持为一个 `SourceChoice`，每个 arm 按源序保存子节点；其 alternatives 跨文件时，choice 归属由对应条件事件的 source file 决定；找不到唯一事件 owner 必须显式失败，不得任意塞入主文件。各文件中的局部 root 顺序加 ordered include events 保留展开顺序；不得压平成若干带 guard 的 root ID，也不得丢弃共同后缀的有序位置。SourceProgram 是解析后源语法及其语义绑定入口的唯一规范投影，拥有源文件记录、规范宏 epoch deltas、typed macro invocation 来源证据、源诊断和共享 `GuardDomainSnapshot` 的完整视图；独立的 SourceTokenDAG checkpoint 为闭合来源校验同时携带原始不可变 `source_bundle` owner。这个 owner 是同一源输入的 provenance 载体，必须与传入 bundle 及 SourceProgram 的对应事件、epoch registry、guard domain 和 source scope 逐值一致，不能独立变更后形成第二份语义权威。各独立 checkpoint 会重复承载这份闭合输入；共享表只保证单个 checkpoint 内的规范记录去重，不宣称跨 checkpoint 的全局零复制。每个 SourceFile 持有 ordered events、Origin 库、root items 和同一 proof snapshot 的只读副本，用于独立文件 codec 边界。seal/codec 验证所有 file snapshot 与 SourceProgram snapshot 完全相等，因此没有第二份 proof authority。strict codec 必须递归校验所有 NodeID 引用、字段 registry、root choice 和 GuardDomainSnapshot。源位置到 AST 节点的映射按展开后的 token 顺序消费 `OriginID`，因此重复 include 中相同 path/line/column 的两次访问仍保留不同 `ExpansionID`，禁止仅用物理坐标反查并折叠身份。

## 5. 声明、作用域和批量求解

### 5.1 声明归属

两遍收集：先建全部 scope、unit variants、dummy/result/ENTRY/type-member anchors，再归属完整声明和属性声明。

- dummy/result 属于其 header anchor；条件类型声明为同一 anchor 的事实替代。
- 没有 header anchor 的完整本地类型声明建立实体；互斥完整定义保留不同 EntityID。
- DIMENSION/SAVE/INTENT/OPTIONAL/POINTER 等属性按 guard 附加到对应实体。跨两个互斥完整定义的属性按交集分别发布，不建立第三个同名实体。
- CPP 中 contained procedure 的名字仅在子单元存在域进入 host；不得无条件覆盖兄弟臂的数组/变量。
- ENTRY 有独立过程实体，owner 指向真实宿主 ScopeID/过程实体；名称排除和 wrapper 不能使用显示名 map。

### 5.2 名称解析

输入为 `(ReferenceID, ScopeID, namespace_kind, source_guard)`。在 specification 收集完成后执行，不以普通声明文本先后替代 Fortran 可见性。

1. 收集该名称类别合法的本地、USE、host、IMPORT、intrinsic/external 关联。
2. 按语言规则区分遮蔽、非法本地/USE 冲突和合法 generic 合并；不能一律 local→host→USE first-wins。
3. 仅在未被合法局部实体覆盖的域继续 host；条件局部的补集回到真实外层存储。
4. USE/rename/ONLY/re-export/PUBLIC/PRIVATE 按关联边求闭包；diamond 的同一 ultimate EntityID 合并路径域。循环模块关联用单调集合不动点。
5. 只有显式声明与合法关联均完成之后才能应用 IMPLICIT。全局同名过程不是任意变量查询的兜底。
6. 返回完整 GuardedValue[EntityID]、关联路径、缺失/冲突/未知域。不返回可变代表符号。

construct scope 包括 BLOCK、ASSOCIATE、SELECT TYPE/RANK、隐含 DO、statement function 及既有支持的 scope。IMPORT 限制属于 interface body 的边，不能依赖一个当前 unit 名字符串。

### 5.3 求解顺序与循环

固定依赖层：声明 anchors/关联闭包 → 隐式实体/声明归属 → 常量、类型、shape、属性、类型布局及过程签名 → 引用与操作 → ABI/存储/生命周期/名字和输出依赖 → 封存。

同层有环时建立 SCC：递归过程先发布签名身份，过程体不递归展开；module export 集合单调收敛；常量/非法类型定义循环报告路径。只对相关输入 GuardedValue 求交，不枚举无关属性乘积。相同 typed result 可以合并其 guard，实体身份不合并。

声明类型与表达式使用不可变 `TypeExpr`、`ConstExpr`、`ShapeSpec`。表达式依赖 EntityID，输出名字后期由 NamePlan 投影。常量求值保存 symbolic 表达与必要的 guarded 数值结果，不把所有具名 kind 强制折成 4/8。

`TypeExpr` 的封闭分支包括内建类型、具名派生类型、`TYPE(*)` assumed-type 和 `CLASS(*)` unlimited-polymorphic type。后两者没有 declared `TypeID` 或 declared type parameters，不能伪装成派生类型；`CLASS(t)` 则是带 `polymorphic=True` 的具名派生类型。`TYPE(*)` 与 `CLASS(*)` 分属不同分支：前者从 effective argument 取得动态类型及 type parameters，并且只能用于满足标准约束的 dummy data object，禁止 ALLOCATABLE、CODIMENSION、INTENT(OUT)、POINTER、VALUE 和 explicit-shape；后者保留由对象携带的动态类型身份。`ShapeSpec.form` 区分 explicit-shape、assumed-shape、assumed-size、deferred-shape 与 assumed-rank；`NoShape` 只表示已求解的 scalar；codimension 仍由独立字段表达。缺失、冲突或尚未求解的形状不是 `NoShape`，必须由外围 `GuardedValue` 的 missing/conflict/unknown 域表达，封存时不得将其当作 scalar。封存时将 type、shape、role 的同域 guarded cases 一起校验，以此检查 `TYPE(*)` 的 dummy 属性、形状及 codimension 限制。

数据/过程、数组/substring、statement function、constructor/generic/operator/assignment 消歧在该层完成；lowering 不重做这些选择。

## 6. BoundProgram 与生成接口

### 6.1 必需记录

| 记录 | 必需内容 |
|---|---|
| BoundDeclaration | EntityID、guard、Type/Shape、role、初始化、StorageID、NamePlanID、owner |
| BoundReference | ReferenceID、NodeID/source guard、GuardedValue[EntityID]、typed association path、GuardedValue[AccessPlanID] |
| AccessPlan | reference/guard identity、封闭 access-path、object/result TypeExpr 与 ShapeState、descriptor/storage access mode、definability、guarded selector plan 和 dependencies |
| ProcedurePlan | 过程身份、owner/ENTRY、elemental/pure 特征、固定 ABI target、dummy source names/顺序、guarded formal slots、result type/shape、hidden slots、入口恢复 |
| CallPlan | target identity/interface ProcedurePlanID、written actual→dummy、typed ArgumentPlan、passed-object 有无/位置、hidden slot payload、result 与 continuation |
| OperationPlanIndex | 每个源操作 OperationID 恰有一个顶层 variant：`IntrinsicCallPlan | ProcedureCallOperation | UserElementalApplicationPlan | IntrinsicOperatorPlan | DefinedOperatorPlan | IntrinsicAssignmentPlan | DefinedAssignmentPlan`；由 OperationID 唯一查找 |
| CallPlanStore | 独立的 `CallPlanID → CallPlan` 只读索引；仅保存过程调用的 target/ABI/dummy-slot 事实 |
| WritePlanIndex | 按源 WRITE statement NodeID 查找的 `WriteTransferPlan`；这是广义 IOPlan family 的一个 typed record，不缩小其它 I/O record 的职责 |
| TypeLayout | TypeID、guard、parent alternatives、成员身份/源顺序/Type/Shape、procedure-pointer component interface/PASS facts、bindings/generics、typed final-procedure links、size/alignment 状态 |
| StoragePlan | 唯一 storage-region owner；guarded lifetime、COMMON/EQUIVALENCE 布局与 StorageLocation views、SAVE 来源、静态 DATA 初值动作 |
| LifecyclePlan | guarded object lifecycle actions（创建/入口/赋值/退出/RETURN/DEALLOCATE/final/default-init）及 StorageInitializationActionID 的程序启动 site/once 域；storage schedule 不复制 StoragePlan 的事实 |
| IOPlan / ControlPlan | FORMAT/label/NAMELIST 实体、I/O 方向与列表元素表示；construct/control binding。运算符和赋值由 OperationPlan 所有，不属于 I/O/control |
| NamePlan | 实体/存储/过程的实际 C++ 域、固定 ABI 名或分配名、source guard、可见性 |
| ExportPlan | 模块导出、原型、definition、header/源依赖、支持头及源事件切片 |

Bound node 含 `NodeID`、结构化语法、源 guard 和对应记录 ID。不同 kind 有封闭 payload 类型；不通过一个任意 dict/Any 将活语义对象带入后端。每个必须查询语义的节点都必须有非空关联，纯语法节点有明确的无需计划分类。

所有计划记录输入 EntityID/TypeID/PlanID 依赖。封存校验 ID 存在、归属正确、覆盖域正确、没有 Pending/旧结果；同一次 CompilationID 下引用均有效。不能只校验声明了的 dependencies 存在，而漏检 detail 中实际引用但未登记的目标。

记录的核心组合关系固定如下，均为 tagged/frozen value；方括号表示 ID 引用，不表示延迟名称查询：

```text
BoundExpressionID = NodeID
BoundExprValue = BoundAccessValue(ReferenceID, AccessPlanID)
               | BoundOperationValue(OperationID)
               | BoundConstantValue(ConstExpr)
BoundExpr = (id: BoundExpressionID, source_guard: GuardID,
             value: GuardedValue[BoundExprValue],
             type: GuardedValue[TypeExpr], shape: GuardedValue[ShapeState],
             dependencies: tuple[ReferenceID|AccessPlanID|OperationID|EntityID|PlanID|GuardID, ...])
BoundExpressionIndex = tuple[BoundExpr]  # unique by NodeID
AssociationKind = LocalBinding|UseAssociation|HostAssociation|ImportAssociation
                | IntrinsicAssociation|ExternalAssociation
AssociationStepID = (reference_id: ReferenceID, source_scope: ScopeID,
                     target_entity: EntityID, kind: AssociationKind)
BoundReference = (id: ReferenceID, source_node: NodeID,
                  source_guard: GuardID,
                  targets: GuardedValue[EntityID],
                  association_path: GuardedValue[tuple[AssociationStepID, ...]],
                  access_plan: GuardedValue[AccessPlanID], dependencies)
AccessPlanID = (reference_id: ReferenceID, case_guard: GuardID)
AccessPlan = (id: AccessPlanID, reference_id: ReferenceID,
              case_guard: GuardID, path: tuple[GuardedValue[AccessPathStep], ...],
              result: GuardedValue[AccessResult], dependencies)
AccessResult = DataObjectAccessResult(terminal: AccessTerminal,
                    type: GuardedValue[TypeExpr],
                    shape: GuardedValue[ShapeState],
                    storage_mode: GuardedValue[AccessStorageMode],
                    definability: GuardedValue[AccessDefinability])
             | ProcedureDesignatorAccessResult(entity: EntityID)
AccessPathStep = ComponentStep(component_entity: EntityID, owner_type: TypeID)
                | ScalarSubscriptStep(selector_node: NodeID,
                                      expression: BoundExpressionID)
                | TripletSubscriptStep(selector_node: NodeID,
                    dimension_position: PositiveOrdinal,
                    lower: ResolvedSelectorBound, upper: ResolvedSelectorBound,
                    stride: ResolvedSelectorBound)
                | VectorSubscriptStep(selector_node: NodeID,
                                      expression: BoundExpressionID)
                | CharacterSubstringStep(selector_node: NodeID,
                    lower: ResolvedSelectorBound, upper: ResolvedSelectorBound)
ResolvedSelectorBound = ExplicitSelectorBound(BoundExpressionID)
                       | DefaultArrayLowerBound
                       | DefaultArrayUpperBound
                       | AssumedSizeFinalDimension
                       | DefaultSubstringLowerBound
                       | DefaultSubstringUpperBound
                       | DefaultUnitStride
AccessTerminal = WholeObject | ArrayElement | ArraySection
               | Substring | StructureComponent
AccessStorageMode = InlineScalarObject | RawArrayObject
                  | ExplicitShapeArrayObject | PointerDescriptorObject
                  | AllocatableDescriptorObject | AssumedShapeDescriptorObject
                  | AssumedSizeArrayObject | AssumedRankDescriptorObject
                  | PointerComponentTarget(component_entity: EntityID)
                  | AllocatableComponentObject(component_entity: EntityID)
AccessDefinability = DefinableAccess | ReadOnlyAccess
                    | NondefinableVectorSubscript | NondefinableExpression
AccessPlanStore = tuple[AccessPlan]  # unique by AccessPlanID
BoundProgram.access_plan(AccessPlanID) -> AccessPlan
NoAccessPlan = NoAccessPlanCase
TypeLayoutFinalProcedure = (id: TypeFinalProcedureID,
                            procedure_plan_id: ProcedurePlanID)
TypeLayout.final_procedures: tuple[GuardedValue[TypeLayoutFinalProcedure]]
FormalSlot = DataDummyFormal | ProcedureDummyFormal | AlternateReturnFormal
Intent = NoIntent|IntentIn|IntentOut|IntentInOut
DataDummyFormal = (dummy_entity, source_position, representation, intent: Intent,
                   optional, value_mode, presence_rule, entry_restore)
ProcedureDummyFormal = (dummy_entity, source_position, procedure_interface,
                        optional, value_mode, presence_rule, entry_restore)
AlternateReturnFormal = (dummy_entity, source_position,
                         alternate_return_index: PositiveOrdinal)
ProcedurePlan = (procedure_entity, guard, tuple[GuardedValue[FormalSlot]],
                 result_protocol: ResultProtocol|NoResult,
                 hidden_bundles: tuple[GuardedValue[ProcedureHiddenBundle]],
                 fixed_abi_target: FixedABITarget,
                 characteristics: GuardedValue[ProcedureCharacteristics],
                 dependencies)
ProcedureHiddenBundle = (dummy_entity: EntityID,
                         slots: tuple[GuardedValue[HiddenSlotID]],
                         dependencies: tuple[EntityID|PlanID|GuardID, ...])
ProcedureCharacteristics = (elementality: ElementalProcedure|NonElementalProcedure,
                            purity: PureProcedure|ImpureProcedure)
Elementality = ElementalProcedure|NonElementalProcedure
Purity = PureProcedure|ImpureProcedure
ResultProtocolCore = (kind, entity, type: GuardedValue[TypeExpr], hidden_slots)
ResultProtocol = (core: ResultProtocolCore,
                  shape: GuardedValue[ShapeState])
CallPlanTargetIdentity = InternalProcedureIdentity(EntityID)
                          | ExternalProcedureIdentity(ExternalTargetID)
                          | ProcedurePointerComponentIdentity(
                                component_entity: EntityID,
                                component_access: AccessPlanID)
CallPlanTarget = InternalProcedureTarget(ProcedurePlanID)
               | ExternalProcedureTarget(ExternalContractID)
               | ProcedurePointerComponentTarget(
                     interface_procedure_plan_id: ProcedurePlanID,
                     component_access: AccessPlanID)
ProcedurePointerComponentSpec = (component_entity: EntityID,
    owner_type: TypeID, interface_procedure_plan_id: ProcedurePlanID,
    pass: ProcedureComponentPass, declaration: DeclarationID,
    source_guard: GuardID)
ProcedureComponentPass = NoComponentPass
                       | DefaultPassedObject(EntityID)
                       | NamedPassedObject(EntityID)
ExternalContract = (id: ExternalContractID, external_target_id: ExternalTargetID,
                    guard: GuardID, fixed_abi_target: FixedABITarget,
                    interface_link: GuardedValue[ExternalProcedureInterfaceLink],
                    argument_contract: ExternalArgumentContract,
                    result: ResultProtocol|NoResult, dependencies)
ExternalArgumentContract = (formal_facts: GuardedValue[ExternalFormalFacts],
                            prototype: GuardedValue[ExternalPrototypePolicy])
ExternalFormalFacts = KnownExternalFormals(interface_procedure_plan_id: ProcedurePlanID)
                    | NoKnownExternalFormals
ExternalPrototypePolicy = TypedExternalPrototype
                         | AllVoidPointerFallback(FallbackSlotBudgetID)
ExternalProcedureInterfaceLink = ExplicitFortranProcedureInterface(
                                    procedure_plan_id: ProcedurePlanID,
                                    source: ExplicitInterfaceSource)
                                | NoExplicitProcedureInterface
ExplicitInterfaceSource = InterfaceBodySource(NodeID)
                         | ExplicitProcedureDeclarationSource(DeclarationID)
NonNegativeOrdinal = integer n where n >= 0
SourceActual = (actual_id: NodeID, source_ordinal: NonNegativeOrdinal,
                keyword: NoActualKeyword|ActualKeywordToken,
                value: SourceActualValue, parenthesized: bool)
ActualKeywordToken = (spelling: source token text, origin: OriginID)
NoActualKeyword = NoActualKeywordCase
SourceActualValue = ExpressionActual(expression_node: NodeID)
                   | PercentValueActual(expression_node: NodeID,
                                        introducer_origin: OriginID)
SourceDummyArgument = (node_id: NodeID, value: SourceMappingValue,
                       source_tokens: tuple[SourceToken, ...],
                       source_guard: GuardID)
SourceGuardedOrdinalTerm = (source_choice_key: tuple[str|int, ...],
    guard: GuardID, increment: PositiveOrdinal)
SourceGuardedOrdinal = (base: PositiveOrdinal,
                        increments: tuple[SourceGuardedOrdinalTerm, ...])
SourceFieldValueAlternative = (arm_id: SourceAlternativeID, guard: GuardID,
    origin: OriginID, source_tokens: tuple[SourceToken, ...],
    value: SourceSyntaxValue, diagnostic: SourceDiagnostic)
SourceFieldValueChoice = (node_id: NodeID, origin: OriginID,
    continuation_key: tuple[str|int, ...], source_guard: GuardID,
    alternatives: tuple[SourceFieldValueAlternative, ...])
SourceSyntaxValue = SourceToken|SourceChild|SourceChoice|SourceScalarValue|
    SourceSequenceValue|SourceMappingValue|NoSourceValue|SourceActual|
    SourceUnitBodySyntax|SourceDummyArgument|SourceGuardedOrdinal|
    SourceFieldValueChoice
SourceRootItem = SourceChild(NodeID)|SourceChoice
SourceUnitBodyPhase = Specification|Execution|ContainedUnit|SourceDirective|Guarded
SourceUnitBodyAlternativePhase = (guard: GuardID,
                                  item_phases: tuple[SourceUnitBodyPhase, ...])
SourceUnitBodyItem = (phase: SourceUnitBodyPhase, child: SourceRootItem,
                      alternative_phases: tuple[SourceUnitBodyAlternativePhase, ...])
ParserSyntaxNode = one registered parser AST dataclass instance
GuardedSyntaxItem = ParserSyntaxNode|GuardedSyntaxChoice
SourceDiagnostic = NoSourceDiagnostic | SourceSyntaxDiagnostic(origin: OriginID,
                                                                  message: str)
NoSourceDiagnostic = NoSourceDiagnosticCase
GuardedSyntaxAlternative = (guard: GuardID, items: tuple[GuardedSyntaxItem, ...],
                            diagnostic: SourceDiagnostic)
SourceUnitBodySyntax = (specification_items: tuple[SourceRootItem],
                        execution_items: tuple[SourceRootItem],
                        contained_units: tuple[SourceRootItem],
                        source_directives: tuple[SourceRootItem],
                        source_order: tuple[SourceUnitBodyItem])
SourceProgramProjection(Call|FunctionCall) = replace AST `args` by `actuals`
  and omit keyword_args/paren_args/by_val_args position-index sidecars;
  the raw parser-AST registry still includes its declared fields.
SourceProgramProjection(Program|Subroutine|Function|BlockData|Module|Submodule)
  = replace AST body/contains payloads by the `body: SourceUnitBodySyntax` field.
SourceProgramProjection(Subroutine|Function).params preserves each ordinary
  header dummy as SourceDummyArgument; a guarded dummy-list payload is one
  SourceFieldValueChoice within the ordered params sequence. Subroutine's
  parser-derived `alternate_returns` aggregate is omitted because each `*`
  slot and its index are represented at the source dummy slot that owns it.
The parser's legacy `Subroutine.alternate_returns` is only a compatibility
projection (the maximum count across guarded dummy-list arms); it is not a
source or semantic fact and MUST NOT be copied into `SourceProgram`. The
ordered `params` values, including each guarded `SourceFieldValueChoice`, are
the sole source-level authority for per-configuration alternate-return slots
and indices. Any later semantic consumer must derive its guarded count from
those typed parameter records or a separately sealed typed projection.

Macro-expansion choices use `MacroExpansionArmID(invocation_origin,
macro_epoch, macro_name, alternative_ordinal)`. `alternative_ordinal` is the
original index in that epoch's canonical slot bindings: filtering impossible
guards or skipping a function-like binding without an invocation MUST NOT
renumber it. `SourceTokenDAG` and `SourceProgram` both retain the same ordered
`macro_invocations: tuple[SourceMacroInvocation, ...]` evidence. Each record is
`SourceMacroInvocation(invocation_origin, macro_name, context, token_offset)`,
where `context` is explicitly `SourceMacroInvocationRoot(event_origin)` or a
parent `MacroExpansionArmID`. It references a token at its original absolute
offset in a source text event or the parent's raw single-binding replacement;
it does not copy the remaining scan suffix or store a second epoch/guard.
The original token and epoch are derived from that context and checked against
the invocation identity. Suffix rescans advance the offset within the same
context; recursive replacement rescans use their parent binding as context.
Records for single-arm expansions survive even when normalization elides their
choice, because nested calls may depend on that parent.

Strict decode and production `validate_source_program` first validate the
ordered typed source events, including repeated/conditional include expansion
order. The initial external environment and every guard-local define/undef
transition must exactly reproduce the ordered epoch delta updates, including
unknown external-candidate domains; each event/token must carry the epoch at
its actual source position. Producer and validator share the same pure
initial-environment and guarded slot-update functions. Paired raw directive
text is skipped at the same transition point as the producer; it cannot be a
macro invocation root. This consumes typed events, without reparsing Fortran
or selecting/enumerating macro configurations.

Invocation evidence is resolved recursively with explicit cycle, duplicate
identity, invalid offset, wrong source/parent identity and missing-parent
rejection. A root invocation obtains its effective domain from its original
source event. A nested invocation obtains the already proven parent invocation
domain intersected with the parent's canonical binding guard. Only a
rescan-capable definition can be a parent. The same pure single-binding
substitution algorithm used by the producer reconstructs the parent's raw
replacement, including function actuals, stringification and token pasting;
the evidence cannot supply replacement tokens or an independent parent guard.
Thus invocation domains can be strictly smaller than global binding domains.

Provenance validation starts at source roots under true, recursively validates
source choices and propagates their proven arm domains through syntax children
and field values. A node's retained guard must equal its independent inherited
syntax domain; it cannot define that domain. Each `SourceDummyArgument` must
also have a `source_guard` equivalent to that independently inherited domain,
including ordinary/shared slots and slots nested under macro or CPP arms.
Recomputing its guard-dependent NodeID does not establish this equivalence;
validation propagates the trusted ancestor domain through its payload.
`SourceActual` carries no independent guard: its referenced expression node
receives the same trusted inherited domain and the SourceNode guard check.
Every source node must be reached
from those roots, so detaching a node cannot bypass provenance validation.
Each macro choice must have the
exact expected original binding identities and guards, intersected with that
inherited syntax domain, and its `source_guard` must equal their full union.
Its continuation key must also be the canonical key of that invocation, and
alternatives retain canonical binding order. Its listed arms/guard/NodeID, and
even the owning node guard, cannot be shrunk
together to produce their own proof. Conditional choices retain their
independent `SourceConditionalArmEvent` identity/guard check. All proof
requirements reject UNKNOWN. These checks establish source provenance only;
they do not close the remaining R1 grammar or normalization coverage gaps.
Independent same-physical-line dummy choices are subject to the R1-C3c
normalization contract above; their DAG/field sharing must be validated through
the actual parser and SourceProgram. Epoch/checkpoint sharing follows R1-C3d
below; no overall linearity follows when the canonical guard/binding graph
itself has more than linear edge growth.
SourceChoice = (alternatives: tuple[SourceAlternative, ...],
               continuation_key: tuple[str|int, ...], source_guard: GuardID)
SourceAlternative = (arm_id: SourceAlternativeID, guard: GuardID,
                     items: tuple[SourceRootItem, ...], diagnostic: SourceDiagnostic)
CallPlan = (id: CallPlanID, operation_id: OperationID,
            target_case_guard: GuardID, target_identity: CallPlanTargetIdentity,
            target: CallPlanTarget,
            slots: tuple[GuardedValue[CallArgumentSlot]],
            passed_object: GuardedValue[PassedObject|NoPassedObject],
            hidden_bundles: tuple[GuardedValue[CallHiddenBundle]],
            result: CallResultProtocol,
            continuation: CallContinuation, dependencies)
CallHiddenBundle = (dummy_entity: EntityID|NoDummyEntity,
                    slots: tuple[GuardedValue[CallHiddenSlotReference]],
                    dependencies: tuple[CallSlotOrdinal|CallHiddenSlotID|HiddenSlotID|NodeID|ReferenceID|EntityID|AccessPlanID|PlanID|GuardID, ...])
CallHiddenSlotID = (CallPlanID, call_slot_position: CallSlotOrdinal,
                    kind: HiddenSlotKind, positive_ordinal: PositiveOrdinal,
                    guard: GuardID)
CallHiddenSlotReference = (id: CallHiddenSlotID,
                           call_slot_position: CallSlotOrdinal,
                           kind: HiddenSlotKind,
                           formal_hidden_slot: HiddenSlotID|NoFormalHiddenSlot,
                           payload: CallHiddenSlotPayload,
                           physical_position: PhysicalArgumentPosition)
HiddenSlotKind = CharacterLengthSlot|DescriptorSlot|OptionalPresenceSlot|ResultSlot
PhysicalArgumentPosition = PositiveOrdinal
CallHiddenSlotPayload = CharacterLengthPayload(CharacterLengthValue)
                      | DescriptorPayload(AccessPlanID)
                      | OptionalPresencePayload(EntityID,
                          OptionalPresent|OptionalAbsent|RuntimeOptionalPresence)
                      | ResultPayload(ArgumentTemporaryID)
OptionalPresent = OptionalPresentCase
OptionalAbsent = OptionalAbsentCase
RuntimeOptionalPresence = RuntimeOptionalPresenceCase(EntityID)
CharacterLengthValue = DummyDeclaredCharacterLength(EntityID)
                      | ActualCharacterLength(NodeID)
                      | ZeroLengthForNoncharacterActual(NodeID)
CharacterLength = ExplicitCharacterLength(ConstExpr)
                 | AssumedCharacterLength(EntityID)
                 | DeferredCharacterLength(EntityID)
                 | RuntimeCharacterLength(CharacterLengthRuntimeSource)
CharacterLengthRuntimeSource = DummyHiddenCharacterLength(HiddenSlotID)
                              | DescriptorCharacterLength(AccessPlanID)
                              | CharacterExpressionResultLength(NodeID)
NoDummyEntity = NoDummyEntityCase
NoFormalHiddenSlot = NoFormalHiddenSlotCase
ProcedureCallOperation = (operation_id: OperationID, source_node: NodeID,
                          source_guard: GuardID,
                          call_plan_ids: tuple[GuardedValue[CallPlanID]],
                          dependencies)
OperationPlanIndex = tuple[OperationPlan]  # unique by operation_id
CallPlanStore = tuple[CallPlan]  # unique by CallPlanID
BoundProgram.operation(OperationID) -> OperationPlan
BoundProgram.call_plan(CallPlanID) -> CallPlan
BoundProgram.expression(BoundExpressionID) -> BoundExpr
BoundProgram.write_plan(NodeID) -> tuple[GuardedValue[WriteTransferPlan]]
BoundProgram.procedure_plan(ProcedurePlanID) -> ProcedurePlan
BoundProgram.storage(StorageID) -> tuple[GuardedValue[StoragePlan]]
BoundProgram.storage_location(StorageID, EntityID, GuardID) -> StorageLocation
BoundProgram.storage_initialization(StorageInitializationActionID) -> StorageInitializationAction
BoundProgram.lifecycle_plan(CompilationID) -> LifecyclePlan
CallResultProtocol = NoResult | CallValueResultProtocol
CallValueResultProtocol = (core: ResultProtocolCore,
                           shape: GuardedValue[ShapeState], dependencies)
CallArgumentBinding = DummyActualBinding(actual_id: NodeID|SyntheticSiteID,
                        dummy_entity, dummy_position)
                    | AbsentDummyBinding(dummy_entity, dummy_position)
                    | OpaqueExternalActualBinding(actual_id: NodeID|SyntheticSiteID,
                        external_target_id, source_position)
                    | AlternateReturnBinding(source_label_id, dummy_entity,
                        dummy_position, alternate_return_index: PositiveOrdinal)
                    | OpaquePaddingBinding(OpaquePaddingSlot)
CallArgumentSlot = (binding: CallArgumentBinding,
                    argument_plan: ArgumentPlanPresence)
ArgumentPlanPresence = PlannedArgument(GuardedValue[ArgumentPlan])
                     | NoArgumentPlan
CallContinuation = NormalContinuation
                  | AlternateReturnDispatch(tuple[AlternateReturnDispatchEntry])
AlternateReturnDispatchEntry = (call_argument_slot_position: CallSlotOrdinal,
                                alternate_return_index: PositiveOrdinal,
                                source_label_id: SourceLabelID)
ArgumentPlan = (representation: GuardedValue[ArgumentRepresentation],
                adaptation_steps: tuple[GuardedValue[ArgumentAdaptation]],
                prefix_actions: tuple[GuardedValue[ArgumentAction]],
                expression_access: GuardedValue[AccessPlanID|NoAccessPlan],
                suffix_copyback: tuple[GuardedValue[ArgumentAction]],
                hidden_slots: GuardedValue[ArgumentHiddenSlotSet],
                temporary_lifetime: tuple[GuardedValue[ArgumentTemporary]])
ArgumentHiddenSlotSet = (character_length:
                             NoCharacterLengthSlot
                             | CharacterLengthSlotID(CallHiddenSlotID),
                         other_slots: tuple[CallHiddenSlotID])
NoCharacterLengthSlot = NoCharacterLengthSlotCase
ArgumentRepresentation = ScalarObjectAddress
                        | ArrayDataAddress
                        | CharacterDataAddress
                        | NullCharacterDataAddress
                        | NativeClassDescriptorAddress(ClassDescriptorSource)
                        | TaggedClassDescriptorAddress(ClassDescriptorSource)
                        | ContainedProcedureCodeAddress(ProcedurePlanID)
                        | PointerOrAllocatableDescriptorAddress(AccessPlanID)
                        | ProcedureDummyValue(ReferenceID)
                        | ExternalFunctionCodeAddress(ReferenceID)
                        | MaterializedValueAddress(ArgumentTemporaryID)
                        | UnlimitedPolymorphicDescriptorAddress(
                            UnlimitedDescriptorProjection)
                        | ProcedurePointerObjectAddress(AccessPlanID)
ArgumentAdaptation = MaterializeValue(ArgumentTemporaryID)
                    | PackNoncontiguousSection(AccessPlanID, ArgumentTemporaryID)
                    | CharacterDummyAssociationCopy(ArgumentTemporaryID,
                        dummy_entity: EntityID)
                    | PercentValueCopy(ArgumentTemporaryID)
DynamicTypeSource = DeclaredDynamicType(TypeID)
                   | RuntimeDynamicType(AccessPlanID)
ClassDescriptorABIForm = NativeNullTagDescriptor|ConvertedDynamicTagDescriptor
ClassDescriptorSource = ForwardExistingClassDescriptor(
                            AccessPlanID, ClassDescriptorABIForm)
                      | BuildClassDescriptorFromObject(
                            AccessPlanID, DynamicTypeSource)
                      | BuildParentPartDescriptor(
                            parent_access: AccessPlanID,
                            whole_object_dynamic_type: DynamicTypeSource)
UnlimitedDescriptorProjection = ForwardExistingUnlimitedDescriptor(AccessPlanID)
                               | BuildUnlimitedScalarDescriptor(
                                     AccessPlanID, DynamicTypeSource)
                               | BuildAssumedRankScalarArrayDescriptor(
                                     AccessPlanID, DynamicTypeSource)
                               | BuildUnlimitedArrayView(
                                     AccessPlanID, DynamicTypeSource,
                                     FormalDescriptorShape)
                               | PackUnlimitedArrayValue(
                                     AccessPlanID, DynamicTypeSource,
                                     FormalDescriptorShape)
FormalDescriptorShape = NoStatedShape
                       | DummyDescriptorShape(ProcedurePlanID,
                           dummy_entity: EntityID, shape: ShapeSpec)
NoStatedShape = NoStatedShapeCase
ArgumentAction = EvaluateArgumentOnce(NodeID)
                | InitializeTemporary(ArgumentTemporaryID)
                | CopyBackTemporary(ArgumentTemporaryID, AccessPlanID)
ArgumentTemporaryID = (CallPlanID, CallSlotOrdinal, GuardID, PositiveOrdinal)
ArgumentTemporary = (id: ArgumentTemporaryID, source_node: NodeID,
                     type: TypeExpr, initialized_from: NodeID,
                     lifetime: CallScopedTemporary(CallPlanID)
                             | ThroughPostCallActions(CallPlanID))
CallScopedTemporary = CallScopedTemporaryCase(CallPlanID)
ThroughPostCallActions = ThroughPostCallActionsCase(CallPlanID)
UnsupportedArgumentCase = UnsupportedLegacyPercentValueArray(
                              source_actual: NodeID,
                              actual_shape: ShapeSpec)
PassedObject = (call_argument_slot_position: CallSlotOrdinal,
                object_access_id, dummy_position)
StorageOwner = EntityStorage(EntityID)
              | LocalEquivalenceStorage(EquivalenceRegionID)
              | CommonBlockStorage(CommonBlockID)
StorageID = (CompilationID, StorageOwner)
CommonBlockID = (CompilationID, CommonBlockIdentity)
EquivalenceRegionID = (ScopeID, canonical_sorted tuple[EquivalenceSetID])
StorageLocationID = (StorageID, EntityID, GuardID)
StorageInitializationActionID = (StorageID, NodeID, PositiveOrdinal, GuardID)
StorageLayoutConfigID = (CompilationID, FixedABITarget,
                         StorageLayoutRuleVersionID, GuardID)
StoragePlan = (id: StorageID,
               lifetime: GuardedValue[StorageLifetime],
               layout: GuardedValue[StorageLayout],
               initializations: tuple[GuardedValue[StorageInitializationAction]],
               dependencies: tuple[NodeID|ReferenceID|EntityID|DeclarationID|TypeID|PlanID|GuardID|StorageID|CommonBlockID|EquivalenceSetID|EquivalenceRegionID|StorageLayoutConfigID, ...])
StorageLifetime = AutomaticStorage
                | SavedStorage(SaveEvidence)
                | NamedCommonLifetime(CommonBlockID, SavedCommon|MayBecomeUndefinedOnReturn)
                | BlankCommonLifetime(CommonBlockID)
SaveEvidence = ExplicitSave(DeclarationID)
             | SaveAll(DeclarationID)
             | InitializationImpliesSave(NodeID)
             | EquivalencePropagatedSave(EquivalenceSetID)
             | SavedCommonDeclaration(DeclarationID)
StorageLayout = (extent: GuardedValue[NonNegativeByteCount],
                 alignment: GuardedValue[PositiveByteCount],
                 layout_config_id: StorageLayoutConfigID,
                 locations: tuple[GuardedValue[StorageLocation]],
                 common_declarations: tuple[GuardedValue[CommonDeclarationLayout]],
                 equivalence_sets: tuple[GuardedValue[EquivalenceAliasSet]])
StorageLocation = (id: StorageLocationID, entity_id: EntityID,
                   byte_offset: GuardedValue[NonNegativeByteCount],
                   byte_extent: GuardedValue[NonNegativeByteCount],
                   alignment: GuardedValue[PositiveByteCount],
                   representation_dependencies: tuple[TypeID|PlanID|EntityID, ...])
CommonBlockIdentity = NamedCommonBlock(FortranIdentifierKey)|BlankCommonBlock
CommonDeclarationLayout = (common_block_id: CommonBlockID,
                           unit_variant_id: UnitVariantID, scope_id: ScopeID,
                           declaration_ids: tuple[DeclarationID, ...],
                           source_guard: GuardID,
                           ordered_members: tuple[StorageLocationID, ...],
                           declared_extent: NonNegativeByteCount)
EquivalenceAliasSet = (id: EquivalenceSetID, scope_id: ScopeID,
                       source_guard: GuardID, anchor: StorageLocationID,
                       members: tuple[StorageLocationID, ...],
                       common_block_id: CommonBlockID|NoCommonBlock)
StorageInitializationSource = DataStatementSource(UnitVariantID, NodeID)
                             | BlockDataStatementSource(UnitVariantID, NodeID)
StorageInitializationAction = (id: StorageInitializationActionID,
                               source: StorageInitializationSource,
                               source_guard: GuardID,
                               writes: tuple[StorageInitializationWrite, ...],
                               dependencies: tuple[StorageLocationID|EntityID|TypeID|PlanID|GuardID, ...])
StorageInitializationWrite = (target: StorageLocationID,
                              byte_offset: GuardedValue[NonNegativeByteCount],
                              value: ConstExpr,
                              expanded_source_ordinal: PositiveOrdinal)
StorageLifecycleSite = (id: SyntheticSiteID, storage_id: StorageID,
                        guard: GuardID, phase: BeforeMainProgramEntry,
                        initialization_ids: tuple[StorageInitializationActionID, ...],
                        execution: InitializeOnceBeforeMain,
                        once_domain: InitializationOnceDomainID)
InitializationOnceDomainID = (CompilationID, StorageID, InitializationGuardCellID, BeforeMainProgramEntry)
InitializationGuardCellID = GuardID
LifecyclePlan = (compilation_id: CompilationID,
                 object_actions: tuple[GuardedValue[LifecycleAction]],
                 storage_initialization_sites: tuple[GuardedValue[StorageLifecycleSite]],
                 dependencies: tuple[PlanID|AccessPlanID|CallPlanID|TypeFinalProcedureID|DefaultInitializationPlanID|DeallocationPlanID|StorageID|StorageInitializationActionID|GuardID|InitializationOnceDomainID, ...])
StorageLayoutConfiguration = (id: StorageLayoutConfigID,
                              guard: GuardID,
                              fixed_abi_target: FixedABITarget,
                              rule_version: StorageLayoutRuleVersionID,
                              scalar_representations: tuple[GuardedValue[ScalarStorageRepresentation]],
                              dependencies: tuple[TypeID|PlanID|GuardID, ...])
ScalarStorageRepresentation = (key: FortranStorageTypeKey,
                              byte_size: PositiveByteCount,
                              byte_alignment: PositiveByteCount)
FortranStorageTypeKey = IntrinsicStorageTypeKey(IntrinsicTypeCategory, KindSelector)
                       | CrayPointerStorageTypeKey
                       | DerivedStorageTypeKey(TypeID)
FortranIdentifierKey = CaseFoldedFortranIdentifier
NonNegativeByteCount = int where n >= 0
PositiveByteCount = int where n >= 1
BeforeMainProgramEntry = BeforeMainProgramEntryCase
InitializeOnceBeforeMain = InitializeOnceBeforeMainCase
NoCommonBlock = NoCommonBlockCase
SavedCommon = SavedCommonCase
MayBecomeUndefinedOnReturn = MayBecomeUndefinedOnReturnCase
LifecycleAction = (id: SyntheticSiteID, event: LifecycleEvent,
                   guard: GuardID, object_access_path: AccessPlanID,
                   rank_loop: GuardedValue[ShapeState|NoRankLoop],
                   action: GuardedValue[LifecycleActionPayload],
                   dependencies: tuple[AccessPlanID|CallPlanID|TypeFinalProcedureID|DefaultInitializationPlanID|DeallocationPlanID|PlanID|GuardID, ...])
LifecycleActionPayload = LifecycleCall(CallPlanID)
                       | FinalizationCall(CallPlanID, TypeFinalProcedureID)
                       | DefaultInitializationAction(DefaultInitializationPlanID)
                       | DeallocationAction(DeallocationPlanID)
                       | NoFinalizerCall | NoAction
LifecycleEvent = CreateObject|ProcedureEntry|ProcedureExit|AssignmentEvent|ScopeExit|ReturnEvent
               | DeallocateEvent|FinalizeEvent|DefaultInitializeEvent
NoRankLoop = NoRankLoopCase
NoAction = NoActionCase
OperationPlan = IntrinsicCallPlan | ProcedureCallOperation
              | UserElementalApplicationPlan
              | IntrinsicOperatorPlan | DefinedOperatorPlan
              | IntrinsicAssignmentPlan | DefinedAssignmentPlan
BoundOperationOperand = (source_node: NodeID,
                         source_reference: ReferenceID|NoReference,
                         access: GuardedValue[AccessPlanID|NoAccessPlan],
                         type: GuardedValue[TypeExpr],
                         shape: GuardedValue[ShapeState],
                         source_position: PositiveOrdinal)
BoundOperationResult = (type: TypeExpr, shape: ShapeState)
WritePlanIndex = tuple[WriteTransferPlan]  # unique by source_node/guard
WriteTransferPlan = (id: WriteTransferPlanID, source_node: NodeID,
                     source_guard: GuardID,
                     internal_file: AccessPlanID|NoInternalFile,
                     items: tuple[GuardedValue[WriteOutputItemPlan]],
                     dependencies: tuple[NodeID|OperationID|CallPlanID|ReferenceID|AccessPlanID|WriteValueTemporaryID|PlanID|GuardID, ...])
WriteOutputItemPlan = (source_node: NodeID, source_position: PositiveOrdinal,
                       value_source: BoundExpressionID,
                       evaluation: GuardedValue[WriteItemEvaluation])
WriteItemEvaluation = EvaluateDuringItemProcessing
                    | PreEvaluateUserFunctionBeforeWrite(
                          call_operation: OperationID,
                          temporary: WriteValueTemporaryID)
WriteValueTemporaryID = (WriteTransferPlanID,
                         output_item_node: NodeID, guard: GuardID)
WriteValueTemporary = (id: WriteValueTemporaryID, type: TypeExpr,
                    source_node: NodeID, call_operation: OperationID,
                    lifetime: ThroughWriteTransferCompletion)
NoInternalFile = NoInternalFileCase
ThroughWriteTransferCompletion = ThroughWriteTransferCompletionCase
IntrinsicOperatorKind = UnaryPlus|UnaryMinus|Add|Subtract|Multiply|Divide|Power
                      | Concatenate|Equal|NotEqual|Less|LessEqual|Greater|GreaterEqual
                      | LogicalNot|LogicalAnd|LogicalOr|LogicalEquivalence
                      | LogicalNonEquivalence
IntrinsicOperatorPlan = (operation_id: OperationID, source_node: NodeID,
                         source_guard: GuardID,
                         operator: GuardedValue[IntrinsicOperatorKind],
                         operands: tuple[BoundOperationOperand],
                         result: GuardedValue[BoundOperationResult],
                         evaluation: GuardedValue[IntrinsicOperatorEvaluationPlan],
                         output_projection: GuardedValue[IntrinsicOperatorOutputProjection],
                         dependencies: tuple[NodeID|ReferenceID|EntityID|TypeID|PlanID|GuardID])
DefinedOperatorPlan = (operation_id: OperationID, source_node: NodeID,
                       source_guard: GuardID,
                       operator_reference: GuardedValue[ReferenceID],
                       call_plan_ids: tuple[GuardedValue[CallPlanID]],
                       operand_bindings: tuple[OperatorOperandBinding],
                       result: GuardedValue[BoundOperationResult],
                       dependencies: tuple[NodeID|ReferenceID|EntityID|TypeID|PlanID|GuardID])
OperatorOperandBinding = (operand_node: NodeID, source_position: PositiveOrdinal,
                          call_plan_slot: CallSlotOrdinal,
                          dummy_entity: EntityID, dummy_position: PositiveOrdinal)
IntrinsicAssignmentPlan = (operation_id: OperationID, source_node: NodeID,
                           source_guard: GuardID,
                           target: BoundOperationOperand,
                           value: BoundOperationOperand,
                           conversion: GuardedValue[IntrinsicConversion],
                           dependencies: tuple[NodeID|ReferenceID|EntityID|TypeID|PlanID|GuardID])
DefinedAssignmentPlan = (operation_id: OperationID, source_node: NodeID,
                         source_guard: GuardID,
                         target: BoundOperationOperand,
                         value: BoundOperationOperand,
                         assignment_binding: GuardedValue[ReferenceID],
                         target_binding: OperatorOperandBinding,
                         value_binding: OperatorOperandBinding,
                         execution: GuardedValue[DefinedAssignmentExecution],
                         target_lifecycle: GuardedValue[DefinedAssignmentTargetLifecycle],
                         dependencies: tuple[NodeID|ReferenceID|EntityID|TypeID|PlanID|GuardID])
UserElementalApplicationPlan = (operation_id: OperationID, source_node: NodeID,
                                form: ElementalApplicationForm,
                                source_guard: GuardID,
                                target: GuardedValue[ElementalApplicationTarget],
                                per_element_call_plan_ids: tuple[GuardedValue[CallPlanID]],
                                actuals: tuple[GuardedValue[ElementalActualBinding]],
                                iteration_space: GuardedValue[ElementalIterationSpace],
                                result: GuardedValue[ElementalApplicationResult],
                                evaluation: GuardedValue[ElementalEvaluationPlan],
                                dependencies: tuple[NodeID|ReferenceID|EntityID|TypeID|PlanID|GuardID])
ElementalApplicationForm = ElementalFunctionExpression|ElementalSubroutineStatement
                         | ElementalDefinedOperatorExpression
ElementalApplicationTarget = ElementalProcedureTarget(ElementalSpecificProcedure)
                            | ElementalDefinedOperatorTarget(
                                operator_reference: ReferenceID,
                                scalar_specific: ElementalSpecificProcedure)
ElementalSpecificProcedure = (target_identity: CallPlanTargetIdentity,
                              interface_procedure_plan_id: ProcedurePlanID)
ElementalApplicationResult = ElementalFunctionResultCase|ElementalSubroutineNoResult
ElementalFunctionResultCase = (type: TypeExpr, shape: ShapeState)
ElementalActualBinding = (actual_node: NodeID, actual_reference: ReferenceID|NoReference,
                          dummy_entity: EntityID, dummy_position: PositiveOrdinal,
                          call_slot_position: CallSlotOrdinal,
                          projection: GuardedValue[ElementalActualProjection])
ElementalActualProjection = ArrayElementProjection(AccessPlanID|NoAccessPlan,
                           FortranArrayElementOrdinal)
                          | ScalarBroadcastProjection(NodeID)
ElementalIterationSpace = ScalarInvocation
                         | ArrayIteration(shape: ShapeState,
                           conformance: ElementalConformanceProof,
                           element_order: FortranArrayElementOrder)
ElementalConformanceProof = (array_actual_shapes: tuple[(NodeID, ShapeSpec)],
                             common_shape: ShapeSpec,
                             evidence: CoverageEvidence)
ElementalEvaluationPlan = (actual_events: tuple[GuardedValue[ElementalActualEvaluation]],
                           temporary_lifetimes: tuple[GuardedValue[ElementalTemporaryLifetime]],
                           element_order: FortranArrayElementOrder)
ElementalActualEvaluation = (actual_node: NodeID, event_position: PositiveOrdinal,
                             mode: MaterializeOnce|ProjectOncePerElement|BroadcastOnce)
ElementalTemporaryLifetime = (actual_node: NodeID,
                              lifetime: WholeApplication|OneElementCall)
DefinedAssignmentExecution = DirectDefinedAssignmentCall(CallPlanID)
                           | ElementalDefinedAssignment(CallPlanID,
                             ElementalIterationSpace,
                             GuardedValue[ElementalActualProjection],
                             GuardedValue[ElementalActualProjection],
                             DefinedAssignmentElementSchedule)
DefinedAssignmentElementSchedule = FortranArrayElementOrder
                                 | AnyOrderPureElemental
                                 | SimultaneousPureElemental
DefinedAssignmentTargetLifecycle = NoCompilerGeneratedResize
                                  | AllocatableTargetLifecycleDelegatedToCallee(
                                      target_dummy_entity: EntityID)
IntrinsicOperatorEvaluationPlan = (execution: ScalarIntrinsicOperation
                                    | ElementalIntrinsicOperation,
                                  operand_schedule: IntrinsicOperandSchedule)
ScalarIntrinsicOperation = ScalarOperatorExecution
ElementalIntrinsicOperation = (iteration_shape: ShapeState,
                               conformance: ElementalConformanceProof,
                               element_order: FortranArrayElementOrder)
ScalarOperatorExecution = ScalarOperatorCase
IntrinsicOperandSchedule = EvaluateOperandsInSourceOrderOnce
                         | LogicalResultDeterminateElision(LeftOperandFirstOperand)
LeftOperandFirstOperand = LeftOperand
IntrinsicOperatorOutputProjection = CppUnaryOperatorProjection(CppUnaryOperatorTag)
                                  | CppBinaryOperatorProjection(CppBinaryOperatorTag)
                                  | ElementalCppOperatorProjection(CppBinaryOperatorTag,
                                      FortranArrayElementOrder)
                                  | RuntimeOperatorProjection(OperatorRuntimeID)
OperatorRuntimeID = (OperationID, operator_case_guard: GuardID,
                     operator: IntrinsicOperatorKind,
                     operand_types: tuple[TypeExpr, ...],
                     abi_target: FixedABITarget)
CppUnaryOperatorTag = UnaryPlus|UnaryMinus|LogicalNot
CppBinaryOperatorTag = Add|Subtract|Multiply|Divide|Equal|NotEqual|Less|LessEqual
                     | Greater|GreaterEqual|LogicalAndShortCircuit
                     | LogicalOrShortCircuit|LogicalEquivalence|LogicalNonEquivalence
FortranArrayElementOrdinal = PositiveOrdinal
FortranArrayElementOrder = ColumnMajorArrayElementOrder
ScalarInvocation = SingleScalarApplication
IntrinsicCallPlan = (operation_id: OperationID, source_call_node: NodeID,
                     source_guard: GuardID,
                     intrinsic: GuardedValue[BoundIntrinsicIdentity],
                     specific: GuardedValue[IntrinsicSpecificSelection],
                     actuals: tuple[GuardedValue[IntrinsicActualBinding]],
                     operands: tuple[IntrinsicOperand],
                     omissions: tuple[GuardedValue[IntrinsicOmission]],
                     result: GuardedValue[IntrinsicValueResult],
                     evaluation: GuardedValue[IntrinsicEvaluationPlan],
                     output: GuardedValue[IntrinsicOutputAction],
                     dependencies: tuple[IntrinsicDependencyID])
BoundIntrinsicIdentity = (reference_id: ReferenceID, intrinsic_id: IntrinsicID)
IntrinsicSpecificSelection = GenericIntrinsic
                            | SelectedIntrinsicSpecific(IntrinsicSpecificID)
IntrinsicActualBinding = IntrinsicValueBinding(actual_node: NodeID,
                         source_position: PositiveOrdinal,
                         written_keyword: IntrinsicWrittenKeyword,
                         dummy_id: IntrinsicDummyID,
                         operand: IntrinsicOperandID)
                       | IntrinsicSelectorBinding(actual_node: NodeID,
                         source_position: PositiveOrdinal,
                         written_keyword: IntrinsicWrittenKeyword,
                         dummy_id: IntrinsicDummyID,
                         selector_id: IntrinsicSelectorID,
                         value: IntrinsicSelectorValue)
                       | IntrinsicProcedureBinding(actual_node: NodeID,
                         source_position: PositiveOrdinal,
                         written_keyword: IntrinsicWrittenKeyword,
                         dummy_id: IntrinsicDummyID,
                         reference_id: ReferenceID,
                         target: IntrinsicProcedureTarget)
IntrinsicOperandRole = ValueOperand | RuntimeControlOperand
                     | TypeControlOperand | ShapeControlOperand
IntrinsicCatalog = (catalog_version: IntrinsicCatalogVersion,
                    edition: FortranEdition,
                    entries: tuple[IntrinsicCatalogEntry],
                    defaults: tuple[IntrinsicDefaultSpec],
                    conversions: tuple[IntrinsicConversionSpec],
                    output_signatures: tuple[IntrinsicOutputSignatureSpec],
                    runtime_name_projections: tuple[RuntimeIntrinsicNameProjection])
IntrinsicCatalogEntry = (intrinsic_id: IntrinsicID,
                         standard_clause: StandardClauseID,
                         specifics: tuple[IntrinsicSpecificSpec],
                         dummies: tuple[IntrinsicDummySpec],
                         selectors: tuple[IntrinsicSelectorRule],
                         argument_rule: IntrinsicArgumentRuleID,
                         result_rule: IntrinsicResultRuleID,
                         evaluation_rule: IntrinsicEvaluationRuleID,
                         output_rule: IntrinsicOutputRuleID)
IntrinsicDummySpec = (id: IntrinsicDummyID,
                      keyword: IntrinsicKeywordLexeme|NoKeyword,
                      cardinality: RequiredDummy|OptionalDummy|RepeatedDummy,
                      omission_action: IntrinsicDefaultActionReference)
IntrinsicSpecificSpec = (id: IntrinsicSpecificID,
                         dummy_ids: tuple[IntrinsicDummyID])
IntrinsicSelectorRule = (id: IntrinsicSelectorID,
                         value_kind: IntegerConstantSelector,
                         compile_time_only: true)
IntrinsicSelectorValue = IntegerConstantSelector(GuardedValue[ConstExpr])
IntrinsicDefaultAction = ConstantDefault(ConstExpr)
                        | LogicalTrueDefault
                        | TreatAsOmitted
                        | PreserveDescriptorAbsence
                        | EmptyCharacterView
IntrinsicDefaultActionReference = DefaultAction(IntrinsicDefaultActionID)
                                | NoDefaultAction
IntrinsicDefaultSpec = (id: IntrinsicDefaultActionID,
                        action: IntrinsicDefaultAction)
IntrinsicConversionSpec = (id: IntrinsicConversionID,
                           conversion: IntrinsicConversion)
IntrinsicWrittenKeyword = KeywordToken(NodeID) | NoKeyword
IntrinsicOperandReference = SourceReference(ReferenceID) | NoReference
IntrinsicOperandAccess = PlannedAccess(AccessPlanID) | NoAccessPlan
IntrinsicProcedureTarget = ProcedurePlanID | IntrinsicID | ExternalContractID
IntrinsicOmission = OmittedOptionalIntrinsicDummy(dummy_id: IntrinsicDummyID,
                     action_id: IntrinsicDefaultActionID)
IntrinsicOperand = (id: IntrinsicOperandID, actual_node: NodeID,
                    source_guard: GuardID,
                    source_reference: IntrinsicOperandReference,
                    role: GuardedValue[IntrinsicOperandRole],
                    value_type: GuardedValue[TypeExpr],
                    shape: GuardedValue[ShapeState],
                    access: GuardedValue[IntrinsicOperandAccess],
                    conversion: GuardedValue[IntrinsicConversion],
                    presence: GuardedValue[IntrinsicActualPresence],
                    implicit_inputs: tuple[GuardedValue[IntrinsicImplicitInput]],
                    argument_plan: GuardedValue[ArgumentPlan],
                    dependencies: tuple[IntrinsicDependencyID])
IntrinsicImplicitInput = ContainingProcedureHiddenCharacterLength(
                            owner_procedure_id: ProcedurePlanID,
                            dummy_entity: EntityID, slot_id: HiddenSlotID)
                      | DescriptorInput(AccessPlanID)
                      | OptionalPresenceInput(EntityID)
IntrinsicActualPresence = AlwaysPresent
                         | MayBeAbsent(optional_dummy: EntityID,
                             absent_action: IntrinsicDefaultActionID)
IntrinsicConversion = NoIntrinsicConversion
                     | IntrinsicTypeConversion(target_type: TypeExpr,
                         conversion_id: IntrinsicConversionID)
IntrinsicValueResult = (type: TypeExpr,
                        shape: ShapeState,
                        dependencies: tuple[IntrinsicDependencyID])
IntrinsicEvaluationPlan = (events: tuple[IntrinsicEvaluationEvent],
                           required_before: tuple[EvaluationEdge],
                           selected_runtime_order: tuple[IntrinsicEvaluationEventID],
                           rule_id: IntrinsicEvaluationRuleID)
IntrinsicEvaluationEvent = (id: IntrinsicEvaluationEventID,
                            actual_node: NodeID,
                            condition: AlwaysEvaluate|IfPresent(EntityID),
                            action: EvaluateOperandExactlyOnce
                                  | ResolveSelectorAtAnalysis
                                  | BindProcedureDesignator)
EvaluationEdge = (before: IntrinsicEvaluationEventID,
                  after: IntrinsicEvaluationEventID)
IntrinsicEmissionPayload = (arguments: tuple[IntrinsicEmissionArgument],
                            metadata_inputs: tuple[IntrinsicEmissionMetadata],
                            result_assembly: IntrinsicResultAssembly)
IntrinsicEmissionArgument = OperandInput(IntrinsicOperandID,
                             projection: IntrinsicOperandProjection)
                           | SelectorConstantArgument(actual_node: NodeID,
                               selector_id: IntrinsicSelectorID)
                           | OptionalOperandInput(operand_id: IntrinsicOperandID,
                               optional_dummy: EntityID,
                               present_projection: IntrinsicOperandProjection,
                               absent_action: IntrinsicDefaultActionID)
                           | ProcedureDesignatorInput(ReferenceID)
                           | OmittedDefaultInput(dummy_id: IntrinsicDummyID,
                               action_id: IntrinsicDefaultActionID)
IntrinsicOperandProjection = WholeValue | DescriptorObject | CharacterBuffer
                            | HiddenCharacterLength(HiddenSlotID)
                            | OptionalPresence(EntityID)
IntrinsicEmissionMetadata = SelectorConstantMetadata(actual_node: NodeID,
                                    selector_id: IntrinsicSelectorID,
                                    value: GuardedValue[ConstExpr])
                           | OperandTypeMetadata(IntrinsicOperandID)
                           | OperandShapeMetadata(IntrinsicOperandID)
IntrinsicResultAssembly = DirectValueResult
                         | CastToPlannedResultType
                         | ArrayFromPlannedResultShape
                         | ElementalArrayFromPlannedResultShape(PlanID)
IntrinsicOutputAction = (rule_id: IntrinsicOutputRuleID,
                         emission: IntrinsicOutputEmission)
IntrinsicOutputEmission = RuntimeIntrinsicEmission(runtime_id: IntrinsicRuntimeID,
                     payload: IntrinsicEmissionPayload)
                 | CompilerIntrinsicEmission(expansion_id: IntrinsicExpansionID,
                     payload: IntrinsicEmissionPayload)
                 | CppPrimitiveEmission(primitive_id: CppIntrinsicPrimitiveID,
                     payload: IntrinsicEmissionPayload)
                 | FoldedIntrinsicEmission(ConstExpr)
                 | ForwardedIntrinsicEmission(IntrinsicOperandID)
IntrinsicOutputSignatureSpec = (rule_id: IntrinsicOutputRuleID,
                                signature: IntrinsicOutputSignature,
                                result_assembly: IntrinsicResultAssemblyKind)
IntrinsicOutputSignature = FixedOutputSignature(tuple[IntrinsicInputKind])
                         | VariadicOutputSignature(
                             fixed: tuple[IntrinsicInputKind],
                             repeated_tail: RepeatedIntrinsicInput)
RepeatedIntrinsicInput = (kind: IntrinsicInputKind,
                          minimum_count: NonNegativeSlotCount)
IntrinsicInputKind = OperandProjectionInput(IntrinsicOperandProjection)
                   | SelectorConstantInput
                   | OptionalOperandInputKind
                   | ProcedureDesignatorInputKind | OmittedDefaultInputKind
IntrinsicResultAssemblyKind = DirectValueResultKind
                             | CastToPlannedResultTypeKind
                             | ArrayFromPlannedResultShapeKind
                             | ElementalArrayFromPlannedResultShapeKind
RuntimeIntrinsicNameProjection = (runtime_id: IntrinsicRuntimeID,
                                  fixed_abi_target: FixedABITarget,
                                  result_type: TypeExpr,
                                  cpp_runtime_routine: CppRuntimeRoutineID)
IntrinsicDependencyID = NodeID|ReferenceID|EntityID|TypeID|PlanID|OperationID|GuardID
                      | IntrinsicID|IntrinsicSpecificID|IntrinsicDummyID|CallPlanID
                      | IntrinsicOperandID|IntrinsicEvaluationEventID|IntrinsicSelectorID
                      | IntrinsicRuntimeID|IntrinsicExpansionID|IntrinsicDefaultActionID
                      | IntrinsicConversionID|IntrinsicEvaluationRuleID
                      | IntrinsicResultRuleID|IntrinsicArgumentRuleID|IntrinsicOutputRuleID
                      | CppIntrinsicPrimitiveID|IntrinsicCatalogVersion
                      | HiddenSlotID|CppRuntimeRoutineID|StandardClauseID
```

`DataDummyFormal.intent` 使用闭合的 `Intent` tag；`NoIntent` 表示该 data dummy 已知没有声明 INTENT 属性，不表示缺失或未知。FormalSlot 的语义 case 缺失、冲突或未求解仍由外围 GuardedValue coverage 表达。`ProcedureDummyFormal` 保持独立的 procedure-interface 结构，不隐含或借用 `DataDummyFormal.intent` 字段。

`AccessPlan` 的唯一语义 producer 是 `OperationPlanPass`；它消费 AssociationClosurePass 的 BoundReference targets/association path 与 SemanticSolvePass 的 BoundDeclaration/TypeLayout TypeExpr、ShapeSpec 和 component identity。每个 BoundReference target 的每个 guard 恰有一个 AccessPlanID=`(ReferenceID, case GuardID)`，其 target/guard 必须与 BoundReference 对应 case 完全相同；缺少记录抛 `MissingBoundRecord`，不得由 `NoAccessPlan`、空 selectors 或 CppType 解释为“无访问”。`BoundProgram.access_plan(AccessPlanID)` 是唯一封存查找接口；`AccessPlanStore` 与 BoundReference 索引按 ID 一一闭合。BoundLoweringPass 是 CppIR 唯一 consumer；SemanticSealPass 和 BoundValidationPass 可读取但不得重做选择。CallPlan.ArgumentPlan 的 `expression_access` 只有对非-designator 的 constant/operation-result actual 才能取 `NoAccessPlan`；有 ReferenceID 的 source designator 必须引用 AccessPlanID。

AccessPlan path tuple 按源 part-reference/selector 次序保存 ComponentStep、scalar subscript、triplet、vector subscript、substring steps；每个 selector NodeID 与 SourceProgram 语法唯一对应，显示名从 NamePlan 取得而不参与实体/成员身份。ComponentStep.component_entity 必须在同 guard 的 TypeLayout.members 中属于 owner_type；其声明 TypeExpr/ShapeSpec 仍由 TypeLayout/BoundDeclaration 唯一持有。DataObjectAccessResult 的 `type`/`shape` 是该路径结果，不复制基础声明 shape：whole-object 与 component case 从 BoundDeclaration/TypeLayout 投影，section shape 按 selector 规则得到，substring 结果只用于 CHARACTER 且保留其前序 array section 的 rank。ArrayElement 必须所有维度均为 scalar selector 且结果 NoShape；ArraySection 的 rank 是 triplet 与 vector selector 数，vector selector 必须是 rank-one integer expression 并在 `definability` 中标为 NondefinableVectorSubscript。语义明示的 `AssumedSizeFinalDimension` 只用于 assumed-size 最后一维省略 upper bound，并与 ShapeSpec 的 AssumedSizeUpperBound 同维度匹配；不得降格成 DefaultArrayUpperBound 或 DescriptorBound。assumed-shape/deferred/pointer/allocatable/assumed-rank descriptor 来源与 BoundDeclaration role/shape 和同一 EntityID guard 一致。AccessStorageMode 不决定 CallPlan 参数传递；descriptor 构造/forward/pack、VALUE/reference、copy-in/out 仍唯一由 ArgumentPlan 冻结。

F2018 §9.5.3.3.3(2) 规定带 vector subscript 的 array section 不得由 nonelemental final subroutine finalization。`TypeLayout.final_procedures` 以 `TypeFinalProcedureID=(TypeID, procedure EntityID, fact GuardID)` 保存唯一 final-procedure 关联，并仅引用其 canonical `ProcedurePlanID`；elementality、dummy rank/type、guard 和 ABI 仍由 ProcedurePlan 唯一拥有，不复制到 TypeLayout 或 LifecyclePlan。`LifecycleActionPayload.FinalizationCall(CallPlanID, TypeFinalProcedureID)` 把一次封存的 finalizer 调用连接到 TypeLayout 选出的绑定；相应 CallPlan target 必须解析到该绑定的 ProcedurePlan，且 guard 覆盖该 LifecycleAction。`StorageLifecyclePlanPass` 是 `FinalizationCall` 与 `NoFinalizerCall` 的唯一 producer，使用 AccessPlan path、TypeLayout final-procedure links 和 ProcedurePlan characteristics 在 seal 前冻结选择；SemanticSealPass 只验证引用、coverage 与本条 vector-subscript exclusion，不重新挑选 finalizer。对 `FinalizeEvent`，SemanticSealPass 沿 `object_access_path` 读取 AccessPlan：若 path 含 `VectorSubscriptStep`，关联的 FinalizationCall 所引用 ProcedurePlan 必须在同一 guard 明确为 `ElementalProcedure`；若是 `NonElementalProcedure`，拒绝封存。`NoFinalizerCall` 只表示分析阶段已按 TypeLayout/ProcedurePlan facts 确定本臂没有适用的 final subroutine，不能用来掩盖一个已选中的冲突绑定。final procedure 的身份/选择仍只在 TypeLayout；LifecyclePlan 只引用 TypeFinalProcedureID 与 CallPlanID，不另存 finalizer 名称或特征。此规则在封存前完成，BoundLoweringPass 不扫描 CppIR、HIR 或运行时类型来选择/替换 finalizer。

StoragePlan 是 COMMON/EQUIVALENCE byte layout 与 alias view 的唯一 owner；BoundReference target 通过 BoundDeclaration.storage_id 和 `BoundProgram.storage_location(StorageID,EntityID,GuardID)` 定位基址，AccessPlan 不保存 alias、StorageLocation 或 byte offset。USE/host association 则只在 BoundReference.association_path；pointer/allocatable component 的 access mode 引用 TypeLayout 中的 component EntityID，不复制 `via_pointer` snapshot。函数结果及 inquiry 的 rank/shape 不属于 AccessPlan：普通 procedure function result 由 ProcedurePlan.result_protocol 与 CallPlan 的调用域 CallValueResultProtocol.shape 承载，intrinsic result 由 IntrinsicCallPlan.IntrinsicValueResult 承载。若 fixed source 需要对 operation result 再做 member access，必须先定义带 OperationID 的显式 AccessRoot variant；当前 family evidence 未证明这种链路，因此不能把该结果伪装成 EntityID designator 或回退 HIR 查找。

`OperationPlanIndex` 与 `CallPlanStore` 是两个独立的 frozen ID 索引。每个源操作 OperationID 在 OperationPlanIndex 中恰有一个顶层 source-operation variant；`CallPlan` 不属于这个 union，而由 `CallPlanStore` 按 CallPlanID 单独查找。`ProcedureCallOperation` 表示普通 procedure call；`UserElementalApplicationPlan` 表示带数组 actual 的 elemental procedure function expression 或 subroutine statement；`DefinedOperatorPlan`/`DefinedAssignmentPlan` 是各自独立的 source-operation record；它们按 guard 引用 ABI `CallPlanID` cases。`IntrinsicCallPlan` 表示 intrinsic function；`IntrinsicOperatorPlan`/`IntrinsicAssignmentPlan` 冻结 intrinsic 运算与赋值的 operands、访问、结果或转换。`CallPlan` 只表达 Fortran procedure ABI 调用：直接内部/用户过程通过 `ProcedurePlanID`，external/native target 通过 `ExternalProcedureTarget(ExternalContractID)`；procedure-pointer component 通过 `ProcedurePointerComponentTarget` 保存其绑定 component access 和 canonical interface ProcedurePlanID，而不声称静态知道 pointer 当前指向哪个过程。每个 CallPlanID 的结构键为 `(OperationID,target_case_guard,target_identity)`，在 CallPlanStore 中唯一；其 owner OperationID 必须与唯一引用它的顶层 operation 一致，target case guard 必须包含于该 operation guard；每个 CallPlanID 都必须被且仅被一个顶层 operation 引用，CallPlanStore 不得有悬空或孤立记录。ID 的三个组成部分必须与 CallPlan 记录本身逐项一致。defined wrapper 的 source operand 顺序、call slot、dummy EntityID/position 与 CallPlanStore 对应记录的 guarded slots 双向一致。一个 OperationID 恰有一个顶层 plan；每个 CallPlanID 唯一且不得有悬空/越权 owner。`IntrinsicCallPlan` 不伪造 `ProcedurePlanID`、`ExternalContract` 或 ABI dummy signature。纯访问仍由 `AccessPlan` 表达，由 `BoundExpr` 引用，不是一次调用 operation。每个 `OperationPlanIndex` 顶层 plan 都由 `OperationPlanPass` 唯一生产，`BoundLoweringPass` 通过 OperationID 读取并且只能消费封存记录；嵌套/关联的 CallPlanID 仍只从 CallPlanStore 读取。独立 actual 的 guard 保持独立，只有具体 shape、target 或 slot 约束相互依赖时才相交，禁止形成无关形参的完整签名笛卡尔积。缺失、冲突、未知或无 handler 的 case 不能由旧 lowerer/当前 CppIR fallback 补值。

`ArgumentRepresentation` 与 `ArgumentAdaptation` 是封闭的、不可变的实际槽输出约定，不保存旧 `arg_abi` 字符串。为保持迁移可审计，旧 classifier 的 14 类到目标合同逐项对应如下：

| 旧分类（仅迁移证据） | 唯一计划表示 | 规则 |
|---|---|---|
| `scalar` | `ScalarObjectAddress` | 对已绑定标量对象取地址；实际值转换或临时对象另由 typed adaptation 表达。 |
| `array` | `ArrayDataAddress` | 按已封存的 AccessPlan/descriptor adaptation 取得数组数据地址；非连续 section 必须引用 `PackNoncontiguousSection` 临时。若 actual 的字符元素需要 ABI 长度，CallHiddenBundle 另存其唯一长度 payload。 |
| `char_star` | `CharacterDataAddress` | 传字符数据并必须在同 guard 关联一个 `CharacterLengthSlot`；长度来源只能是 dummy 声明的 Character TypeExpr 或 actual 的 Character TypeExpr。 |
| `char_star_null` | `NullCharacterDataAddress` | 非 CHARACTER actual 对 CHARACTER assumed-length dummy 的旧兼容 case；同一 actual 必须关联 `ZeroLengthForNoncharacterActual` 隐藏槽，不把零与没有槽混淆。 |
| `class_descriptor` | `NativeClassDescriptorAddress(ClassDescriptorSource)` | native descriptor tag mode；source 必为 `ForwardExistingClassDescriptor`、`BuildClassDescriptorFromObject` 或 `BuildParentPartDescriptor` 中已封存的一臂。 |
| `class_descriptor_tagged` | `TaggedClassDescriptorAddress(ClassDescriptorSource)` | converted callee tagged mode；descriptor source 同样由 TypeExpr/AccessPlan facts 在 seal 前选定。 |
| `contained_proc` | `ContainedProcedureCodeAddress(ProcedurePlanID)` | 过程身份由绑定的 procedure designator/ProcedurePlan 决定；若该目标所需 closure 环境无法由已封存 procedure/name 记录完整表达，则此 case Unsupported，不得把显示名当目标。 |
| `descriptor` | `PointerOrAllocatableDescriptorAddress(AccessPlanID)` | 取 pointer/allocatable descriptor object 的地址；若 CHARACTER descriptor 需要 ABI 长度，单独链接 typed 字符隐藏槽。 |
| `external_dummy` | `ProcedureDummyValue(ReferenceID)` | 将已绑定的 external procedure dummy 值转发，不取 dummy 存储本身的地址。 |
| `external_func` | `ExternalFunctionCodeAddress(ReferenceID)` | 由绑定的 ReferenceID/ExternalTarget identity 和 NamePlan 发射函数地址；不按源名查表。 |
| `literal` | `MaterializedValueAddress(ArgumentTemporaryID)` | 表示无可寻址存储的表达式值，先在计划记录的临时对象中求值一次再传地址。 |
| `omitted` | `AbsentDummyBinding + NoArgumentPlan` | 不是 ArgumentRepresentation；保留 dummy 槽位置和 absence 事实，不构造假 actual。 |
| `poly_descriptor` | `UnlimitedPolymorphicDescriptorAddress(UnlimitedDescriptorProjection)` | 显式冻结 existing-descriptor forwarding、scalar box、assumed-rank scalar box、array view 或 array-value pack；tag 来自 actual 的 declared/runtime dynamic-type source。 |
| `proc_pointer_ref` | `ProcedurePointerObjectAddress(AccessPlanID)` | 取 procedure-pointer 对象自身地址，使 dummy 可关联该对象；不把其当前目标地址误作对象引用。 |

`ClassDescriptorSource` 的三臂是 ABI 输出所需的封闭投影，不是降低阶段的推断提示。`ClassDescriptorABIForm` 描述 actual 现有 descriptor 的 sealed tag convention。`OperationPlanPass` 依次按以下规则选择：actual 的 sealed AccessPlan 表示一个已有且可直接传递的 polymorphic descriptor 时，只有其 `ClassDescriptorABIForm` 与目标 `FixedABITarget` 对应的 tag convention 一致，才选 `ForwardExistingClassDescriptor`；若 tag mode 不一致，必须从底层对象及其 `DynamicTypeSource` 重建，不能直接转发，也不能在 lowering 中 retag。目标 ABI 为 native 时 `NativeClassDescriptorAddress` 的构造分支生成 native null-tag descriptor；目标 ABI 为 converted 时 `TaggedClassDescriptorAddress` 的构造分支生成 converted dynamic-tag descriptor。若 actual access path 是父类型 subobject/component address，且其对象身份关联到一个具有独立 dynamic-type fact 的完整对象时，选 `BuildParentPartDescriptor`；其它已证明为对象 actual 的情况选 `BuildClassDescriptorFromObject`。后两种的 `dynamic_type` 必须是由绑定 actual `TypeExpr` 得出的 `DeclaredDynamicType(TypeID)`，或由同一 actual 完整对象 access fact 得出的 `RuntimeDynamicType(AccessPlanID)`；parent case 的地址 AccessPlan 和 dynamic-type AccessPlan 必须分别指向父 subobject 与完整对象。seal 必须在同一 guard 下验证 AccessPlan 的对象/descriptor kind、组件路径、actual descriptor ABI/tag mode、TypeExpr 与 dynamic-type source 均符合目标 `FixedABITarget`；转换不可能或来源不全时拒绝封存。`BoundLoweringPass` 只按已选的一臂构造或转发 descriptor，不检查 CppType，也不重新判断 parent projection。

`UnlimitedDescriptorProjection` 同样由 `OperationPlanPass` 在封存前确定，选择只依赖 actual/formal 的 TypeExpr、ShapeSpec 与 AccessPlan：actual access 已是兼容的 unlimited descriptor，且 scalar dummy 不要求数组 extent，或 array dummy 未声明需重设的显式 extent时，选 `ForwardExistingUnlimitedDescriptor`；scalar actual 对 assumed-rank dummy 选 `BuildAssumedRankScalarArrayDescriptor`，对 scalar dummy 选 `BuildUnlimitedScalarDescriptor`；array actual 对 assumed-rank dummy 用带 rank-erased header 的 `BuildUnlimitedArrayView`；已知 rank array actual 按 AccessPlan 为保留实际 storage 的 array designator 时选 `BuildUnlimitedArrayView`，按 value expression/function result 且需 copy-in materialization 时选 `PackUnlimitedArrayValue`。两个 known-rank array arm 都携带 `DummyDescriptorShape(procedure_plan_id, dummy_entity, shape)`：它是 canonical FormalSlot `ShapeSpec` 在 call guard 上的冻结投影，含已求解的 lower-bound/extent facts 与其 EntityID/PlanID dependencies，不是另一份可独立求解的声明事实。若 dummy 为 assumed-rank 且没有静态维度，使用 `NoStatedShape`；该 tag 不表示 unknown。`BuildUnlimitedArrayView`/`PackUnlimitedArrayValue` 的 lowerer 只从该 projection 渲染 dummy lower bounds/extents，不再按名字或 HIR signature 查 ProcedurePlan。assumed-shape/assumed-size 的 descriptor/runtime bounds 仍通过 ShapeSpec 对应 typed runtime-bound variants 表达，不能伪装成显式 extent。兼容 descriptor 转发的判定必须核对 actual descriptor 的 ShapeSpec 与 dummy ShapeSpec：若 dummy 的显式 extent会改变 callee 可见范围，就重建 descriptor，不转发 caller extent。每个 projection guard 必须蕴含其 ProcedurePlan、FormalSlot 与 actual access guard；各 bound dependencies 必须纳入 ArgumentPlan/CallPlan dependencies 且与 canonical FormalSlot 一致，否则 seal failure。每一 arm 的 dynamic tag 必须由 actual TypeExpr 或 runtime dynamic-type AccessPlan 提供并覆盖同一 guard。rank、view/pack 决定缺失或有冲突时 seal failure，不得由 CppType、运行时偶然值或 CppIR shape 重新分类。

`ProcedurePointerComponentSpec` 由 `SemanticSolvePass` 唯一产生并存于拥有该 component 的 `TypeLayout`；其 component EntityID、owner TypeID、显式接口 ProcedurePlanID、declaration identity、source guard 和 `ProcedureComponentPass` 是冻结事实。`CallPlan` 的 `ProcedurePointerComponentTarget` 必须引用同一 component 的 AccessPlan 与该 canonical interface ProcedurePlanID；`passed_object` 与 `NoComponentPass`/默认 PASS/命名 PASS 在该 guard 下吻合。缺失或冲突的 interface/PASS facts 使该调用不可封存，不能由 `_slot_of_iface` 在 lowering 时回查 HIR 声明或修改 ARG_ABI。

表中旧分类只作为一次性迁移检查； sealed records 中禁止保留分类字符串、任意 wrapper name 或可执行脚本。`ArgumentPlan.representation` 的 GuardedValue domain 必须与该 CallArgumentSlot 的 binding guard 相符。`adaptation_steps`、prefix/suffix actions 和 temporary lifetime 都是上述封闭类型的有序 guarded tuple；未知 ABI case 不得落到默认 scalar/wrapper。每个 `MaterializedValueAddress` 必须引用本 ArgumentPlan 中唯一临时对象；临时对象具 TypeExpr、源 NodeID、exactly-once 初始化事件及 `CallScopedTemporary` 或 `ThroughCopyBack` 生命周期。不能由 lowering 根据 CppType、HirCallArg、callee 名或运行时值挑选 representation。

每个 `CallArgumentSlot` 仍唯一持有其 `ArgumentPlan`；actual syntax identity 通过 `DummyActualBinding.actual_id` 指向 SourceProgram `SourceActual.actual_id`。`ArgumentPlan.hidden_slots` 的 `character_length` 明确取 `NoCharacterLengthSlot|CharacterLengthSlotID(CallHiddenSlotID)`；该 ID 必须解析到本 CallPlan/guard 下唯一的 `CallHiddenSlotReference`，且其 `kind == CharacterLengthSlot`、`payload` 为 `CharacterLengthPayload(...)`。`other_slots` 是其它 hidden kind 的 ordered ID tuple；每个 ID 必须解析到同一 CallPlan/guard 的 payload record，kind 不得为 `CharacterLengthSlot`，空 tuple 表示没有其它 hidden slot。CallHiddenBundle 是所有 hidden slot payload 的唯一存储 owner。CallHiddenSlotID 结构键含 CallPlanID、对应 visible CallSlotOrdinal、HiddenSlotKind、该 actual 同类槽序号和 guard，所以一个 actual 可合法贡献不同 hidden kind，或同 kind 的多个槽。`ArgumentPlan` 只引用这些 ID，不复制 hidden 值；无任何 hidden slot 表示 `NoCharacterLengthSlot` 且 `other_slots=()`，不使用 `None`/零哨兵。

`CharacterLengthPayload` 只允许三种来源：`DummyDeclaredCharacterLength(EntityID)` 从该 guard 下所绑定 dummy 的 ProcedurePlan/ExternalContract interface formal TypeExpr 读取其 CHARACTER 长度；`ActualCharacterLength(NodeID)` 从 SourceActual 内层表达式对应已求解 TypeExpr 读取；`ZeroLengthForNoncharacterActual(NodeID)` 仅用于 `char_star_null`。常量或符号长度由所引用 TypeExpr 的既有 CharacterLength/ConstExpr facts 投影，运行时长度由该 actual TypeExpr 指向的 descriptor/access 读取；CallHiddenBundle 不重复存数值、源表达式或 cpp_type。若 TypeExpr 无法提供可投影的常量、符号或运行时长度来源，该 guard 为 unknown 并使 seal 失败。`CallHiddenSlotReference` 必须指向同一 CallPlan、同一 visible slot、同一 guard 下唯一的 CharacterLengthPayload；其 ID 必须被该 slot 的 `ArgumentHiddenSlotSet` 精确引用。非 CHARACTER 槽必须有 `NoCharacterLengthSlot`；`char_star` 必须引用一个长度 slot，`char_star_null` 必须引用携带零长度的 slot。`DummyDeclaredCharacterLength` 只能在 formal TypeExpr 为 `ExplicitCharacterLength` 时使用；assumed/deferred length 必须从 actual 的 typed CharacterLength source 投影。缺 slot、重复 slot、值源与 actual/dummy 不匹配，或无接口 opaque budget 被误作长度来源均拒绝封存。`OpaquePaddingSlot` 是物理 arity filler，沿 `OpaquePaddingBinding` 的 CallArgumentSlot 路径表达，不属于 CallHiddenBundle，也不伪装成 CHARACTER/descriptor/presence/result hidden value。

`TypeExpr` 的 CHARACTER intrinsic case 必须具有 `GuardedValue[CharacterLength]`。`ExplicitCharacterLength(ConstExpr)` 保存具名/符号依赖及必要的 folded value；`AssumedCharacterLength`、`DeferredCharacterLength` 表示声明形式，不是假定数值或缺失值；运行时长度必须指向 ProcedurePlan 的 dummy hidden length、typed descriptor AccessPlan，或已封存字符表达式结果 NodeID。actual/dummy 存在不同的 length 参数时，`CharacterLengthPayload` 只选择以上唯一来源 ID，不再复制其数值表达。运行时来源找不到唯一 record 或不覆盖该 guard 时 seal failure。

多态 descriptor 的 rank 不保存为 `poly_rank`/`poly_assumed_rank` 副本。`DummyActualBinding` 给出唯一 dummy EntityID，CallPlan target 指向该 guard 下唯一 ProcedurePlanID（外部显式接口时经 ExternalContract.interface_link），`BoundProgram.procedure_plan(id)` 读取 canonical FormalSlot，BoundDeclaration.ShapeSpec 是其 shape 的唯一事实来源。`CLASS(*)` descriptor adaptation 必须在每个相关 guard 下按该 FormalSlot 的 ShapeSpec.rank 处理 `KnownRank` 与 `RuntimeRank`；rank 缺失/冲突/未知就 seal failure。`OperationPlanPass` 在封存前选择 `NativeClassDescriptorAddress`、`TaggedClassDescriptorAddress`、`UnlimitedPolymorphicDescriptorAddress`、descriptor-object 或普通 data representation。BoundLowering 不读取 HIR snapshot，也不调用 `_slot_of_iface` 一类迟到 classifier。

SourceProgram 的 `PercentValueActual` 是源码 extension marker，不是 F2018 Fortran 构造。F2018 §15.5.2.4/.12 规定普通 actual/dummy association 和 OPTIONAL 缺席，不定义 `%VAL`；仓库 `parser.py` 与 `call_hir.py` 明确把它记录/解释为 legacy DEC/Intel extension。对 scalar `%VAL(expr)`，OperationPlanPass 产生 `PercentValueCopy(ArgumentTemporaryID)`，临时值以 SourceActual 的 expression NodeID exactly once 初始化，生命周期至少覆盖其 CallPlan，`MaterializedValueAddress` 将临时值地址放入普通 procedure ABI visible slot；不对 caller object copy-back。source marker、argument temporary、representation 和 call slot 必须在相同 guard 上封存，不能当成 Fortran `VALUE` dummy，也不能把它转换成普通按引用 actual。parser 接受任何 expression 形态，现有 lowerer 只对非数组值执行 `%VAL` 临时分支；数组形态不能据此被推断为已支持的 by-value array ABI。`%VAL` 数组 actual 必须保留 NodeID 与 ShapeSpec 并产生显式 `UnsupportedLegacyPercentValueArray` 诊断，不能静默降为 ordinary by-reference array。除 parser/lowerer 实测的 scalar domain 外，平台扩展的其它类型/目标组合若无明确 typed ABI action 同样 Unsupported。

procedure-pointer component actual 的 interface 分类同样由 OperationPlanPass 在封存前决定。CallPlan 使用 `ProcedurePointerComponentTarget(interface_procedure_plan_id, component_access)`；target identity 由声明组件 EntityID 与绑定 receiver AccessPlanID 构成，不以 pointer 当前运行时指向的 procedure 名称作 identity。该 interface ProcedurePlan 的 FormalSlot TypeExpr/ShapeSpec 决定 passed-object 与每个 actual 的 representation；CallPlan 和它的 `target_case_guard` 必须覆盖相同的 interface/receiver 域。CallHiddenBundle/ArgumentPlan 对每个 slot 也已按同一 interface case 固定。`expr_hir._proc_component_call._slot_of_iface` 的 `arg_abi` 写入以及为取得 ABI 类而复制 `HirCallArg` 的路径都删除；source actual 的 NodeID 经 BoundReference/AccessPlan 直接关联到已封存 slot。

`OperationPlanPass` 是上述 CallPlan、每个 actual slot 的 ArgumentPlan 和 CallHiddenBundle 的唯一 producer。它读取 SourceActual 的语法 tag/keyword/source position、ReferenceID 与 AccessPlan、SemanticSolvePass 的 ProcedurePlan/formal TypeExpr/ShapeSpec、ExternalContract 和 FixedABITarget；在绑定完成后调用纯 ABI 规则投影为这些 typed records。旧 `CallABIClassifierPass` 不再向 HirCallArg/HirExpr 写 `arg_abi`、`char_len`、`poly_rank`、`poly_assumed_rank`；callee formal 的 RANK/assumed-rank 只由上述 ProcedurePlan ShapeSpec 提供。所有 hidden slot payload、物理位置和每个 argument 的 hidden-slot ID tuple 必须在同一 CallPlan/guard 下双向闭合，依赖清单包含其 actual/dummy/type/shape/access/HiddenSlotID/GuardID；record/detail 引用与 dependencies 不一致时 seal 拒绝。

`SemanticSealPass` 逐项验证 legacy 14 类的闭合迁移表、CallArgumentBinding 到 SourceActual/dummy formal 的唯一映射、representation/adaptation/tag guard 覆盖、CHARACTER hidden-slot 来源与 `TypeExpr.character_length` 同域一致、poly descriptor formal ShapeSpec 来源、temporary/evaluation/copyback 的 source order 与寿命，以及 procedure-component target/interface/receiver identity 相同。`ArgumentHiddenSlotSet` 所列每个 CallHiddenSlotID 恰在 CallHiddenBundle 中有同 ID/同 guard/同 payload owner 的一个记录；`character_length` 的 slot 只在该位置引用一次，`other_slots` 不得重复或包含 CharacterLengthSlot；每个 actual 的 physical_position 唯一无冲突。若某个 old class 没有以上明确对应、source actual/target/dummy/guard 无法唯一决定、隐藏长度来源未知、或 fixed ABI target 没有对应 representation handler，seal 记录 typed unsupported/conflict/unknown 并阻止发布，不以字符串 fallback 或当前 CppIR 类型补足。

`BoundLoweringPass` 是唯一消费方：只读取 CallPlanStore 中的 CallPlan、SourceActual/BoundReference/AccessPlan/ProcedurePlan/NamePlan 被 plan 引用的 typed facts 和 hidden payload；按 prefix actions、实际参数、CallHiddenBundle 的物理序号、call、suffix copyback 发射 CppIR。它不得调用旧 `_callee_param_is_char`、`_slot_of_iface`、`_collect_hidden_char_len`、`wrap_call_arg` 的 Fortran 分类入口，不读 CallABIClassifier 生成的 HIR属性，也不通过 `HirCallArg` 重建 slot。`stmt_hir.py` 中 2410-2411、7307、7741-7750 的 wrapper copy 和 `hir/call_args.py::_ARG_ABI_FACTS` 重打包协议一并删除；计划以源 NodeID/SyntheticSiteID 引用同一 actual，故语义属性无复制/丢失路径。`CallArgCountPass`、`collect_call_arg_counts`、`call_arg_*` sidecars 和 ForwardDeclPass 的 HIR 最大值重算改由 ExternalContract/FallbackSlotBudget/CallPlan 发射事实取代。`lower_to_cppir._contained_address_refs` 对 `contained_proc` 的扫描转为对 sealed procedure-designator identities/NamePlan 依赖的读取；`hollerith_resolve_pass` 的 `arg_abi == char_star` 分类也必须在 SourceActual/TypeExpr solve 阶段完成，不让后分析 pass 再写或判 ABI 类。

以下为目标架构的封闭合同，不表示当前 legacy path 已实现或通过这些 seal checks；未具备完整 producer/handler/consumer 的合法 case 必须保持 Unsupported，不能由旧 lowering 补值。

`UserElementalApplicationPlan` 的 target identity 与每个 guard-disjoint 的 scalar-per-element CallPlan 必须一致。internal target 的 `ElementalSpecificProcedure.interface_procedure_plan_id` 必须等于 CallPlan 的 `InternalProcedureTarget(ProcedurePlanID)`；external target 的 `interface_procedure_plan_id` 必须等于对应 `ExternalContract.interface_link` 中的 `ExplicitFortranProcedureInterface.procedure_plan_id`，且其 source anchor 必须验证为该接口。外部身份通过 `ExternalProcedureIdentity(ExternalTargetID)` 与 `ExternalContractID.external_target_id` 精确相等；CallPlan 的 target-case guard 必须蕴含 contract guard，ABI target 与 contract 的 fixed ABI target 一致。该 ProcedurePlan 必须是完整显式接口，其 `ProcedureCharacteristics.elementality=ElementalProcedure`，formal slots、result protocol、guarded types/shapes 与 per-element scalar CallPlan 的 interface facts 完整一致；显式接口必须对应 `KnownExternalFormals` 对同一 ProcedurePlanID 的 canonical link；FormalSlot tuple 只由该 ProcedurePlan 持有，不在 ExternalContract 复制。`ElementalDefinedOperatorTarget` 另外保留已绑定 operator generic `ReferenceID`；其每个 scalar-specific target 必须由该 guard 下唯一选出的 elemental specific procedure 支持，关联 CallPlan 的 procedure identity/definition facts 必须与它一致。`NoExplicitProcedureInterface` 只允许适用已有 opaque external ABI policy 的普通调用；它不能证明 elemental 特征，故不能用于 `ElementalProcedureTarget` 或 `ElementalDefinedOperatorTarget`。interface link 为 missing/conflict/unknown、指向非 elemental interface、或接口/contract/CallPlan identity 与 guard 不相符时，seal 拒绝该 elemental case，不以 opaque slot budget 推导语义 interface。缺失这些事实时 application domain 是 unknown 并阻止 seal。每个 actual binding 的 `(NodeID, dummy EntityID, dummy position, CallSlotOrdinal)` 与相同 CallPlanID 的 slot 双向相符；每个非省略 dummy 恰好绑定一次，省略 optional 保留 `AbsentDummyBinding`，不压缩参数槽。seal 还必须按同一 guard 读取该 dummy 的 FormalSlot intent：intent tag 为 `IntentOut` 或 `IntentInOut` 时，present actual 必须是 array，且 projection 必须为 `ArrayElementProjection`；scalar actual 的 `ScalarBroadcastProjection` 在这些分支一律拒绝。`IntentIn` 或 `NoIntent` 仍须按对应 role 与其它语言约束验证，不能把 `NoIntent` 当作未知 intent。`ScalarBroadcastProjection` 仅在 interface intent/role facts 允许 scalar actual 的 guarded case 使用；intent/role 缺失、冲突或未知时拒绝该 case。该规则按 F2018 §15.8.1 施加于普通 elemental procedure application 和 `ElementalDefinedOperatorExpression`，二者共享同一 seal handler。
array actual 使用 `ArrayElementProjection`；array-valued 非 designator 需要时先由计划声明整值 materialization。所有 array actual shapes 在相关 guard 上必须经 `ElementalConformanceProof` 证明相同 shape，scalar 不参与该证明。`ArrayIteration` 的 shape 是函数结果 shape（标准 elemental function 的最大秩 actual shape）或 subroutine 的迭代 shape；全 scalar actual 是 `ScalarInvocation`。函数结果 TypeExpr 必须与 procedure 的 scalar ResultProtocol type 相同，结果 shape 必须与 iteration shape 一致；subroutine 使用 `ElementalSubroutineNoResult`。

唯一 producer 是 `OperationPlanPass`；`ProcedureCharacteristics` 由 `SemanticSolvePass` 按 procedure definition/interface 的 guarded facts 发布，`OperationPlanPass` 只消费它。唯一消费者是 `BoundLoweringPass`，先按 OperationID 取该 plan，再按其中的 CallPlanID 取 scalar ABI 调用；不得重新分辨 elemental target、actual 是数组还是标量、shape/conformance、数组结果 rank、optional presence、descriptor 或 hidden CHARACTER length。`FortranArrayElementOrder` 指 Fortran 数组元素顺序；source actual 表达式在生成代码中按 plan 规定的事件物化/投影一次，属于该编译器的确定性 lowering policy，不声称标准要求所有表达式以 source order 求值。F2018 §15.8.1–§15.8.3 规定 elemental scalar dummy/数组 actual、逐元素对应及结果 shape；§10.1.10 的 elemental operator scalar expansion 仅用于 operator conformability，不替代这里 procedure call 的 actual binding。

每个 per-element CallPlan 表示 scalar dummy ABI 调用。其 `ArgumentPlan` 是 optional presence、descriptor/representation 和 hidden CHARACTER length 的唯一 owner；actual projection 与调用槽逐 guard 配对，lowering 不得重新读取 HirParam、计算 hidden length、选择 descriptor 或从数组 actual 传整数组 ABI。`ElementalEvaluationPlan` 按 NodeID 声明 actual 评估事件、事件顺序、是否整值 materialize/broadcast/每元素投影及临时量寿命。重复使用一个 actual 时先 materialize，不能在 loop body 中重复执行该表达式；每元素表达式 event 和每次 scalar call 的投影都由同一计划说明。数组结果/OUT/INOUT 对应元素按 Fortran array element order 组合；异 guard 的 actual/ABI slot 只在相关域求交。seal 检查来源 NodeID、ReferenceID、AccessPlanID、dummy ID/位置、CallSlotOrdinal、target、guards、coverage、conformance、result shape/type、evaluation event exactly-once/寿命以及所有依赖 ID；任一数组 shape 未证、目标非 elemental、CallPlan 不为 scalar call、隐藏槽不完整或临时值可能提前销毁时拒绝封存。

`DefinedAssignmentPlan` 不通过普通 `ProcedureCallOperation` 或 `UserElementalApplicationPlan` 表达。它冻结 assignment generic/binding reference、左侧可写 AccessPlan、右侧 source NodeID 与左右 dummy binding；`execution` 是 CallPlanID 的唯一存储处，按 guard 选择一次普通调用、整数组 dummy 调用或 elemental 逐元素调用，并保存对应 shape/conformance 与 RHS scalar broadcast。所选接口必须满足 F2018 defined assignment 的两 dummy、intent、nonoptional 与类型/秩约束。目标访问表达式和 RHS 的求值事件必须在第一次定义任何目标部分之前完成，CallPlan 后的写入不能重读或重新降低旧 HIR。Elemental defined assignment 按数组元素序对应位置执行；只有当接口证明是 PURE ELEMENTAL 时，计划才可选 simultaneous 或 any-order schedule。`target_lifecycle` 只记录是否有 allocatable target 被传给 allocatable dummy，以及其 `target_dummy_entity`；所适用的 CallPlan 唯一由 execution 的同一 guard case 取得，不再重复存 CallPlanID。defined assignment 不自动继承 intrinsic assignment 的 allocatable reallocation 规则。没有明确的 callee allocatable dummy/linkage 时固定为 `NoCompilerGeneratedResize`；lowering 不可擅自改变 target allocation/shape。seal 验证 assignment generic 唯一解析、左右目标/实际引用和 call slot 一一对齐、rhs/target shape 与所选普通或 elemental interface 相符、execution 中的 CallPlanID 均归当前 OperationID 且其 target/guard 与 assignment binding 相符、defined-assignment 调用前计算屏障和生命周期 guard 完整。intrinsic assignment 仍由 `IntrinsicAssignmentPlan` 负责，不得交给该记录。

`OperationPlanPass` 是此记录唯一 producer；它从已绑定的 defined-assignment generic、左右 `BoundOperationOperand`、`AccessPlan`、`ProcedurePlan` 与 `CallPlanStore` 构造该 plan，并只在 `execution` 中保存 guard-disjoint 的 CallPlanID cases。每个引用必须归属于同一 OperationID、target/guard 与 assignment binding 对齐，且每个 CallPlanID 恰由唯一顶层 operation 引用。`BoundLoweringPass` 是唯一 consumer，只从 `OperationPlanIndex.execution` 和所引用的 CallPlanStore entries 读取调用/逐元素执行安排。F2018 §10.2.1.4 与 §15.4.3.4.3 约束 defined assignment 的 subroutine/generic 与 dummy 形态；§10.2.1.5 规定 elemental defined assignment 的逐元素效果，并说明 pure elemental 可按标准允许方式并行/重排。这里的“先完整求值 RHS 与 target access，再开始任何 target 写入”是封存执行安排，不能被解释成标准规定的 RHS 与 target access 两者之间固定求值先后。allocatable lifecycle 仅记录实际 dummy association 与 callee 动作；intrinsic assignment 的 §10.2.1.2 自动重分配规则不迁移到 defined assignment。

`IntrinsicOperatorPlan` 除冻结 operator identity、source-ordered operand NodeID/TypeExpr/ShapeState/AccessPlan 与结果 TypeExpr/ShapeState 外，还必须含 `evaluation` 和 `output_projection`。intrinsic binary array operation 的 operand shapes 必须在相关 guard 上 conformable；标量 operand 按 §10.1.10 视作同 shape 的常量扩展。output projection 是 closed typed tag/ID，不是运算符源拼写或 lowering 回调；direct Cpp scalar/elemental operator 及 runtime projection 都需和 operand/result type、shape、FixedABITarget 唯一匹配。不存在 projection 的 operator case 为 Unsupported 并阻止 seal。`DefinedOperatorPlan` 代表 scalar resolved user operator；它的 CallPlan 与每个 operator operand/dummy slot 必须一一对应。若 selected defined operator function 是 ELEMENTAL 且任一 operand 为 array，则该源 operation 的唯一顶层记录是 `UserElementalApplicationPlan(form=ElementalDefinedOperatorExpression, target=ElementalDefinedOperatorTarget(...))`，而不是同一 OperationID 的第二个 `DefinedOperatorPlan`。它通过已绑定 operator `ReferenceID`、逐 guard 的 scalar-specific target 与 per-element CallPlanID 闭合 overload selection、dummy binding、array projection/conformance、结果 shape 和输出。该复用的是 elemental application 记录形状及 CallPlanStore，不把 `DefinedOperatorPlan` 偷换成普通 procedure call；缺少 generic reference、specific target、elemental 特征或 scalar CallPlan 任一环时仍为 Unsupported/unknown 并阻止 seal。标准依据是 F2018 §10.1.10 对由 elemental function 定义的 defined operation 的 conformability 规则，以及 §15.8 的 elemental procedure 语义。

`OperationPlanPass` 是 intrinsic operator 唯一 producer，必须对 operator tag、operand/result type 与 shape、evaluation case、output projection 的 guarded domains 做覆盖/互斥检查；`BoundLoweringPass` 只按已封存的 output projection 构造 CppIR。`ScalarOperatorExecution` 与 `ElementalIntrinsicOperation` 是封闭执行形态，后者的 iteration shape 与每个 array operand shape/conformance proof 必须一致；每个 operand 的 AccessPlan/NoAccessPlan、guard、source position 及 evaluation event 必须能回溯同一 NodeID。`LogicalResultDeterminateElision` 仅允许用于 `.AND.`/`.OR.`，且省略右 operand 前必须从已封存的左 operand 值证明结果已确定；其它 operator 不得省略 operand evaluation。source-order exactly-once 是本 compiler 输出策略，不是语言对所有 operand 顺序的要求。F2018 §10.1.7 不保证逻辑短路；本规格选定 typed 的左先行、结果确定时可省略右侧策略。若实现不能忠实实现该策略，seal/handler 必须 Unsupported，不能临场改为 C++ 短路表达式。

F2018 §10.1.7 允许 processor 在结果已确定时不评估表达式的某个 operand；逻辑 `.AND.`/`.OR.` 是典型场景，但标准不要求 short-circuit，也不要求 eager evaluation。operation plan 不把“短路”写成 Fortran 语义要求，也不读取目前按 compiler 分支的 legacy policy。当前后端合同选择左 operand 先行、仅在左值已确定结果时省略右 operand 的 typed `LogicalResultDeterminateElision(LeftOperandFirstOperand)` 策略；这是该编译器固定的一个标准许可策略，不是编译器配置项。若未来允许不同策略，必须新增显式 typed build input 并将选择封存，不能让 LoweringContext 即时决定。其余 intrinsic operator 使用计划列出的 source-order exactly-once operand events。定义 operation 不因此采用同一规则：其解释与函数体、已绑定 `DefinedOperatorPlan`/CallPlan 有关。

`BoundIntrinsicIdentity` 的 `ReferenceID` 指向已封存的绑定引用，`IntrinsicID` 是该引用解析得到的标准 intrinsic catalog identity。对于 `USE` rename，AssociationClosurePass 在 reference inventory 中保留本地源词法位置与目标 intrinsic identity 的关联；OperationPlanPass 只消费这个已绑定结果，不能再用本地拼写或已改写拼写调用 rename resolver（F2018 §15.5.5.2 的 intrinsic-name resolution 及 §15.5.2.1 的 dummy keyword association 都依赖已绑定名称/接口）。若 reference 指向用户/模块 procedure，则建立顶层 `ProcedureCallOperation` 并在 `CallPlanStore` 建立其 ABI `CallPlan`，不能建立 `IntrinsicCallPlan`。一个 conditional reference 可有多个互斥的 intrinsic identity case；无法证明其完整、互斥绑定时以 missing/conflict/unknown 留域，seal 失败。

`IntrinsicCatalog` 是随 compiler version 和所支持的 Fortran edition 固定的 immutable tuple；它是 semantic solver 唯一读取的 intrinsic metadata owner。`IntrinsicCatalogVersion=(compiler semantic-schema revision, intrinsic-data revision, FortranEdition)`。所有 catalog ID 的完整结构键都含其 catalog version 与封闭 ordinal/tag：`IntrinsicID=(edition, generic intrinsic ordinal)`，`IntrinsicSpecificID=(IntrinsicID, specific ordinal)`，`IntrinsicDummyID=(IntrinsicID|IntrinsicSpecificID, formal ordinal)`，`IntrinsicSelectorID=(IntrinsicID, IntrinsicDummyID, selector ordinal)`，`IntrinsicDefaultActionID=(IntrinsicCatalogVersion, IntrinsicID, IntrinsicDummyID, default-action tag)`，`IntrinsicConversionID=(IntrinsicCatalogVersion, conversion tag)`；runtime/expansion/result/argument/evaluation/output/CppIR-primitive ID 分别是对应版本 catalog 中的闭合 variant tag。`IntrinsicOperandID` 与 `IntrinsicEvaluationEventID` 使用前述 OperationID/NodeID 结构键。`IntrinsicID` lookup 必须恰好命中一个 `IntrinsicCatalogEntry`；每项 specific/dummy/selector schema 和 argument/result/evaluation/output rule ID 均是 entry 的字段。每个 default/conversion ID 必须恰好解析到同一 catalog version 的 `IntrinsicDefaultSpec`/`IntrinsicConversionSpec`，每个 `IntrinsicOutputRuleID` 必须恰好命中一个含 fixed/variadic input signature 与 result-assembly kind 的 `IntrinsicOutputSignatureSpec`。runtime-name projection tuple 对 `(IntrinsicRuntimeID, FixedABITarget, result TypeExpr)` 也必须唯一命中一个 `CppRuntimeRoutineID`。rule ID 是封闭 tag，分派到同版本源码内 exhaustively matched 的 typed rule implementation，不可引用运行时注册表、反射 callback、任意 dict 或字符串脚本；rule implementation 只消费 catalog entry 与 typed semantic inputs，并返回本节的 typed payload。所有 catalog/payload record 是 frozen、slots、tuple-backed；静态检查要求每个 variant tag 恰有且仅有一个 record/handler，所有引用 ID 都同版本闭合。`IntrinsicKeywordLexeme` 只作为 catalog 中将 SourceProgram keyword token 匹配到 dummy ID 的语法元数据，绝不作 identity。Catalog 缺项、重复 ID、悬空 rule/default/conversion/output-signature/runtime-name-projection ID、无效 dummy/selector、或 rule handler 未实现时，相关 case 为 Unsupported/unknown 并阻止 seal。

有效 keyword 由 SourceProgram 的 keyword token 对应到 `IntrinsicDummyID`；source spelling 继续只留在语法树/SourceProgram，不作实体 key。`IntrinsicSpecificSelection` 中 `GenericIntrinsic` 仅表示 catalog 证明当前 generic contract 本身已足以确定实参规则、result TypeExpr/ShapeState 与 output action；只要 generic 的语义、结果或 runtime/output 选择依赖具体 specific，就必须发布 `SelectedIntrinsicSpecific(IntrinsicSpecificID)`，不得把待选状态伪装成 generic case。不能证明上述完整性就保留 unknown 并 seal 失败。`IntrinsicSelectorID` 只标识标准明确要求在 analysis 阶段解析、且不作为运行期 value operand 传递的 compile-time selector（当前 contract case 为 integer constant selector，如 KIND）；DIM、MASK、BACK、SHAPE、MOLD 等参与运行值或 result control 的 actual 仍是 `IntrinsicValueBinding`，不能因其影响结果类型/shape 而折成 selector。Catalog 若证明某 selector 实际需运行期传值，则它必须用 value-operand case 表达。`IntrinsicRuntimeID`、`IntrinsicExpansionID`、`IntrinsicDefaultActionID`、`IntrinsicConversionID`、`CppIntrinsicPrimitiveID` 与 `IntrinsicEvaluationRuleID` 分别指向版本化且封闭类型的 lowering/conversion/求值项；它们是稳定 typed ID，不是源码名称、C++ 拼写、脚本或 callback。`IntrinsicOperandID=(OperationID, actual NodeID)`；`IntrinsicEvaluationEventID=(OperationID, actual NodeID, event kind)`，同一 actual 不得由遍历顺序再次分配新身份。

每个实际参数恰有一个 `IntrinsicActualBinding`。`source_position` 是源实际序号；`written_keyword` 是 SourceProgram 中 keyword token 的 `NodeID` 或 `NoKeyword`，keyword binding 解析成 catalog `IntrinsicDummyID`，位置 binding 按对应 formal ordinal 解析。`IntrinsicValueBinding` 指向同一 `IntrinsicCallPlan.operands` tuple 中唯一的 `IntrinsicOperand`；该 tuple 是 operand record 的唯一权威存储，`IntrinsicOperandID` 是该计划内的确定性查找键，不能另建 sidecar。seal 需证明所有 value binding 的 operand ID 均在本 tuple 中恰出现一次、其 actual NodeID/dummy/guard 与 binding 一致，且不存在未引用的 operand record。`IntrinsicOperand.role` 是该 actual role 的唯一语义 owner；binding 不重复存 role，避免两个来源分歧。`IntrinsicSelectorBinding` 仅用于 catalog 标记为 compile-time-only 的 integer constant selector，保留实际 NodeID 和 GuardedValue[ConstExpr]，不会作为运行期 value operand 传给 helper。所有运行时 DIM/MASK/SHAPE 控制及 type/shape 控制 actual 都使用 `IntrinsicValueBinding` 与 `IntrinsicOperandRole`，operand 本身仍保留 TypeExpr/ShapeState/AccessPlan、presence 与运行期求值；若 intrinsic dummy 接收 procedure actual，则使用 `IntrinsicProcedureBinding` 和已绑定 `ReferenceID` 与 target。procedure target 每个 binding case 是一个确定的 ProcedurePlanID、IntrinsicID 或 ExternalContractID；该普通字段完全受外层 `GuardedValue[IntrinsicActualBinding]` case 的 guard 约束。如果由条件化关联造成多种 target，则拆成互斥的 GuardedValue cases，而不留裸多目标集合。未支持的 actual 形态不得塞入字符串、None 或通用 value slot。每个源 actual 均有且仅有一个 binding，binding 中的 dummy 必须属于对应 intrinsic identity/specific，不能重复占用非重复 dummy。源码 omitted optional dummy 以 `IntrinsicOmission` 显式表示，并携带 catalog 规定的 default action；`IntrinsicDummySpec.cardinality` 必须与 omission 一致，`OptionalDummy` 必须给出有唯一 ID 的 action，而 `RequiredDummy` 不得有 omission action。省略 required dummy、无效 keyword、重复/不唯一 dummy 绑定、或无法求值的 selector 使相应域缺失/冲突并阻止 seal。

每个值 operand 的 `IntrinsicOperand` 锚定 actual NodeID，可选 source `ReferenceID` 必须用 `NoReference` 显式区分。其 guarded TypeExpr、ShapeState、AccessPlan、转换、optional presence 与 ArgumentPlan 是该 actual 自己的语义域；`implicit_inputs` 是独立的 `GuardedValue[IntrinsicImplicitInput]` tuple，显式关联随声明/ABI 臂变化的 hidden CHARACTER length、descriptor 与 presence 来源；不能以无条件 tuple 假设所有声明臂相同。`ContainingProcedureHiddenCharacterLength` 指向 intrinsic 表达式所在的 containing procedure 的 formal hidden slot（不是 intrinsic 的调用 target）：其 `owner_procedure_id` 必须由 source ScopeID 找到，且该 ProcedurePlan 的 dummy EntityID/hidden bundle 必须包含相同 HiddenSlotID；非 procedure scope 或无此槽时不得构造该 input。不得只保存 lowered CppIR type 或 expression text。通过 optional dummy 传入的 actual，其潜在 absence 由 `MayBeAbsent` 和 intrinsic catalog 的 absent action 表达；其求值 event 以 `IfPresent(optional_dummy)` 限定，而 output 需要该槽时用 `OptionalOperandInput` 将 present projection 与 absent action 一并冻结。源代码中省略 optional dummy 则用 `IntrinsicOmission` 与静态 `OmittedDefaultInput` 表达，两种情形不可混淆。类型/shape/guard/转换依赖不相关的 actual 不得被展开成交叉乘积；仅在结果、selected specific 或输出 action 确实依赖多个 actual 时对这些依赖域求交并保留相关 variant。

`IntrinsicValueResult` 对每个已知域显式给出 Fortran `TypeExpr` 与 `ShapeState`；intrinsic function 的结果不是 procedure ABI `ResultProtocol`，也不通过 `NoResult`/`NoShape` 混淆。TypeExpr 是 Fortran 结果类别/kind 的唯一语义事实。固定 ABI 默认宽度参与 semantic solving 时必须形成该 TypeExpr/ConstExpr 的具名、guarded 结果；后端不能用 `ctx.int_width`/`ctx.real_width` 临时替代或改变结果 kind。`IntrinsicOutputAction` 的 runtime/expansion/CppIR-primitive case 都携带 `IntrinsicEmissionPayload`：有序 `arguments` 明确列出每个输出实参的 operand projection/selector constant/procedure/default 来源；compile-time selector 可依 output signature 作为 C++ literal 参数，也可只进入 `metadata_inputs`，两种均来自同一个已绑定 SelectorID/ConstExpr，不是运行期表达式求值。operand 的 type/shape metadata 通过 `metadata_inputs` 引用 IntrinsicOperandID，不冒充运行时实参，也不丢弃该 operand 的必要求值。runtime call 的物理参数顺序是 tuple 顺序，必须与同一 `IntrinsicOutputRuleID` 唯一对应的 `IntrinsicOutputSignatureSpec.signature` 的 1-based position 和 input kind 逐槽一致；variadic tail 也须满足已冻结的 minimum count。expansion/primitive 同样按照其 closed signature 顺序消费 inputs。每个 selector constant 参数必须由 `SelectorConstantArgument` 指回唯一源实际/SelectorID；optional dummy 运行时可缺席的槽必须用带 EntityID/action 的 `OptionalOperandInput`，不能将静态 omitted optional 与运行时 absent 混同；每个 character buffer/hidden length/descriptor/presence slot 必须由 `OperandInput` 中的显式 projection 指向该 operand 的 `ArgumentPlan`/`implicit_inputs`，不由 lowering 临场拆分。`result_assembly` 只选择 CppIR 形态（direct/cast/array/elemental-array），不重复保存结果 TypeExpr/ShapeState；其 kind 与唯一 `IntrinsicValueResult` 一致，必要的类型或 shape 从该 record 读取。该 payload 由 OperationPlanPass 从已绑定 actual/dummy/operand/result facts 完整生成；不能留给 lowering 再重排、补 optional 默认或选择临时结果策略。`FoldedIntrinsicEmission` 与 `ForwardedIntrinsicEmission` 也携带其完整 typed value/operand ID。`BoundLoweringPass` 仅可将 `IntrinsicRuntimeID`、已封存 result TypeExpr 和 `FixedABITarget` 纯投影为 `CppRuntimeRoutineID`；固定 ABI 宽度只影响 runtime C++ 名称映射，不改变 Fortran 结果类型、argument role/顺序/个数或 conversion。缺少 runtime projection 时 bound validation 失败。其它 output action 同样是已定的；lowering 不再根据 intrinsic 名称、参数数目、HIR cpp_type 或 global symbol 查表。

`IntrinsicEvaluationPlan` 的 event 必须一一对应每个 actual 的语言规定求值/绑定动作；value、runtime-control、type-control、shape-control operands 在其 presence condition 满足时按 typed rule exactly once；optional dummy 缺席时实际表达式不求值，改用已计划 absent action。compile-time-only selector 的 constant resolution 是分析事件而非运行期 actual value，procedure designator 的关联不执行目标过程。Fortran F2018 §15.5.3 规定 function reference 的所有 actual argument expressions 在 argument association/函数执行前求值；该条款不规定这些 actual 间的一般从左到右次序。因此 `required_before` 只记语言/表达式依赖确实要求的先后，`selected_runtime_order` 是实现选择且满足约束的稳定拓扑序；lowering 以临时量明确该序，不能依赖 C++ 参数表达式的偶然求值次序。对具体 intrinsic 的 selector/inquiry actual 是否需要 runtime evaluation，catalog `evaluation_rule` 必须给出确定规则；规则未知或无法证明时留为 unknown 并 seal 失败，不能统一假定评估或省略。所有 runtime events 完成后才执行 result/output action。

Seal 对每个 `IntrinsicCallPlan` 检查：operation/source NodeID 与源 call 一致；intrinsic reference 身份已唯一解析且未二次解析；每个实际/selector/procedure actual 与 SourceProgram 语法一一对应；dummy association、specific selection、optional/default、operand role/type/shape/access/conversion/presence、result type/shape、evaluation schedule、output action 的 guarded domains 完整覆盖其各自依赖域；runtime optional-presence condition 与 `MayBeAbsent` dummy identity/action 必须一致；`IntrinsicCallPlan.operands` 内所有 ID 唯一且与 bindings 双向无孤儿；output payload arguments 仅引用该计划中已绑定的 operand/selector/procedure/default，顺序与 output rule 一致且没有 lowering 时补槽；每个被引用 operand/implicit input 的 guarded domain 覆盖其 output-action case guard，若不同域需要不同 projection/output signature 则拆成互斥的 GuardedValue action cases；result assembly 的类型/shape 与 `IntrinsicValueResult` 一致；dependencies 与细节中引用的 NodeID/ReferenceID/EntityID/TypeID/PlanID/GuardID/catalog ID 精确一致且同 CompilationID；选定求值序列满足依赖并保持 exactly-once；每个结果与输出 variant 在相同 guard 上一致。缺项、冲突、互相矛盾的 guard、未知 catalog 语义或不支持的 intrinsic case 都不能降级为普通 CallPlan 或旧 lowering 回退。

封存后，BoundLoweringPass 先通过 OperationID 取得唯一 `OperationPlan`；intrinsic 按 `IntrinsicCallPlan` 构建 CppIR，普通/defined procedure operation 再以其 `CallPlanID` 从 `CallPlanStore` 取得 ABI slot 事实后发射。不得再读 `HirFunctionCall.name/keyword_args/cpp_type`、`raw_args`、`ctx.global_symbols`、external-module sidecar 或 intrinsic helper 的旧配置表来决定语义。纯 C++ runtime-name 投影只消费 typed runtime ID、result TypeExpr 与 FixedABITarget；源名仅可用于诊断/SourceSpan。CallPlan/ExternalContract 路径继续专门消费 procedure call target、dummy interface 与 opaque ABI contract，不承接 intrinsic 函数语义。

`ExternalContract` 记录原有未定义接口策略或固定原生接口，不是空 ProcedurePlanID 后允许重新推断；它必须显式携带 `result: ResultProtocol|NoResult`，结果类型、shape 与固定接口事实一致。dummy hidden slots 由 ProcedurePlan/CallPlan 的 typed hidden bundles 唯一承载，不在 ExternalContract 重复存储。bundle 的槽顺序、长度/descriptor 来源、存在域必须完整。`adaptation_steps` 为 ABI 层定义的枚举动作，不是供 lowering 任意解释的字符串脚本；copy-in/out、optional 转发和 descriptor 对象类别均在计划中决定。

`LinkageDomain` 是封闭值：`FortranExternalLinkage`、`BindCLinkage(bind_c_label: GuardedValue[ConstExpr])`、`NativeModuleLinkage(module_entity: EntityID)`。`ExternalTargetAnchor=ExternalDeclarationAnchor(DeclarationID)|TargetReferenceAnchor(ReferenceID)`。`ExternalTargetIdentity = ResolvedExternalProcedure(EntityID) | BindCExternal(DeclarationID, LinkageDomain) | ScopedExternalSymbol(FileID, ScopeID, ExternalTargetAnchor, LinkageDomain)`，且 `ExternalTargetID=(CompilationID, LinkageDomain, ExternalTargetIdentity)`。最后一种只在关联闭包已证明这些站点指向同一外部链接实体时共享；若两个候选不能唯一判同一 target，必须保留不同 identity/guard 或在 seal 前报冲突，不按同名合并。`FixedABITarget=(CompilationID, LinkageDomain, calling_convention: FortranProcedureABI|BindCABI, return_convention: VoidSubroutine|AlternateReturnIndex|ValueResult|HiddenResultSlot)`；这些 tag 和其 guard 在 ABI configuration 中固定。`FortranProcedureABI` 的 `AlternateReturnIndex` 返还一个整数分支 index；它不同于 `ValueResult` 和 `HiddenResultSlot`，且只适用于带 AlternateReturnFormal 的 subroutine。`NonNegativeSlotCount` 是满足 `n >= 0` 的整数值；`PositiveOrdinal` 是满足 `n >= 1` 的整数值。`FallbackBudgetKind=NoKnownFormalsOpaqueABI|KnownFormalsOpaqueABI`。

`ExternalContractID=(ExternalTargetID, contract_case_guard)`；每个 guard case 唯一对应一个不可变 `ExternalContract`，同一目标/guard 恰有一个 ABI/interface contract，否则必须拆分互斥 guard 或作为 conflict 拒绝。`ExternalContract.external_target_id` 与其 ID 中的目标相等，`ExternalContract.guard` 与 contract-case guard 相等；`CallPlan.target=ExternalProcedureTarget(ExternalContractID)`、`CallPlan.target_identity=ExternalProcedureIdentity(ExternalTargetID)` 必须引用同一个 contract/目标，且其 `target_case_guard` 必须蕴含 contract guard。`interface_link` 表达 Fortran 显式接口来源：`ExplicitFortranProcedureInterface(procedure_plan_id, source)` 将完整 ProcedurePlanID 与 SourceProgram 中的 `InterfaceBodySource(NodeID)` 或 `ExplicitProcedureDeclarationSource(DeclarationID)` 一起冻结；seal 验证 source anchor 是该 ProcedurePlan 的接口来源；`NoExplicitProcedureInterface` 表示没有可消费的 Fortran dummy/interface facts。它与后续的 opaque ABI 发射策略正交，不能仅因 ABI prototype 使用 all-void* 就丢弃已知接口，也不能从 opaque budget 反造接口。`OperationPlanPass` 是调用侧 ExternalContract 的唯一 producer，消费 SemanticSolvePass 发布的显式接口 ProcedurePlan（若存在）及 ABI classification；ProcedurePlan/接口 source facts 由 SemanticSolvePass 提供。contract/CallPlan 目标、guard、fixed ABI target、result 与相应 ProcedurePlan 的 interface facts 必须 seal 对齐。普通的无显式接口调用可按既有 ExternalContract policy 表达；任何声明需要 elemental 特征的外部 target 都必须具有完整 explicit-interface link 和 `ProcedureCharacteristics.elementality=ElementalProcedure`，opaque/no-interface 外部 target 不得进入 elemental application。

`ExternalContract` 不重复存储 hidden argument bundle。定义侧 hidden slots 的唯一 owner 是 `ProcedurePlan.hidden_bundles: tuple[GuardedValue[ProcedureHiddenBundle]]`；每个 bundle 按 dummy EntityID 分组该 dummy 的 HiddenSlotID。调用侧语义 hidden slots 的唯一 owner 是 `CallPlan.hidden_bundles: tuple[GuardedValue[CallHiddenBundle]]`；每个 `CallHiddenSlotReference.call_slot_position` 必须唯一解析到同 CallPlan 的 CallArgumentSlot，kind、payload 与其 ArgumentPlan 链接和 formal HiddenSlotID 相符。显式 interface 下，ProcedurePlan 的定义侧 hidden slots 与 ExternalContract 的 `result.hidden_slots` 必须完整，CallPlan bundle 逐 guard 投影这些定义事实并与对应 ArgumentPlan/actual 一致；无显式接口时不得伪造 formal HiddenSlotID，只能以 `NoFormalHiddenSlot` 标记逐 call 隐含实参。opaque slot budget 只决定 emitted prototype/call 需要多少物理 ABI padding，不是 hidden semantic bundle 的来源；padding 只由 `OpaquePaddingBinding`/`OpaquePaddingSlot` 与 budget 验证。

`ExternalArgumentContract` 是两个独立但各自 guarded 的事实维度的 product：`formal_facts` 取 `KnownExternalFormals(ProcedurePlanID)|NoKnownExternalFormals`，`prototype` 取 `TypedExternalPrototype|AllVoidPointerFallback(FallbackSlotBudgetID)`。合法组合为 explicit interface + 指向同一个 ProcedurePlanID 的 known formals + typed prototype、explicit interface + 同一 canonical ProcedurePlanID + all-void* fallback，或 no explicit interface + no-known-formals + all-void* fallback；其它组合均为 conflict/unsupported。typed prototype 在没有 explicit Fortran interface 时不合法。接口 ProcedurePlan 是 FormalSlot、result 与 hidden definition facts 的唯一 owner，ExternalContract 只存 ID 引用，不复制 tuple。若将来要描述不等于 Fortran interface 的已知 ABI prototype，必须新增独立 non-semantic typed prototype metadata；当前 schema 没有该 metadata record，该 target case 暂为 Unsupported。`AllVoidPointerFallback(FallbackSlotBudgetID)` 只引用一个 `FallbackSlotBudget`；budget 仅决定外部 prototype/call 的物理补槽，不创建或覆盖 `FormalSlot`、ProcedurePlan、dummy identity 或 elemental characteristic。`FallbackSlotBudget` 是 frozen typed record：`(id, external_target_id, guard, maxima: GuardedValue[FallbackSlotMaxima], observations, coverage_evidence, dependencies)`；`FallbackSlotMaxima=(max_total_slots: NonNegativeSlotCount, max_visible_slots: NonNegativeSlotCount, max_hidden_length_slots: NonNegativeSlotCount)`，`FallbackBudgetObservation=(CallPlanID, call_guard, visible_count, hidden_count, physical_total)`。每个最大值都由同一 target/guard 下的 call observations 归约并保留覆盖证据；总数不得由另两个最大值相加推导。预算必须覆盖每个站点的 visible actuals、passed-object（若有）及尾随 hidden bundle，且每个调用 guard 的 arity 都可由该预算验证。无 known formal 的隐式接口原型和调用均使用 `max_total_slots`。已知 formal 时，令 `n_visible_decl`/`n_hidden_decl` 为 formal 中声明的可见/隐藏槽数，sealed prototype 与每个调用点必须使用同一物理总槽数 `max(n_visible_decl,max_visible_slots) + max(n_hidden_decl,max_hidden_length_slots)`；callee definition padding 与外部原型发射共享此公式。source guard/target identity 不同的站点不得合并预算。

`OpaquePaddingSlot=(budget_id: FallbackSlotBudgetID, external_target_id: ExternalTargetID, guard, kind: VisibleVoidPointerPadding|HiddenLengthPadding, zero_based_ordinal: CallSlotOrdinal, physical_argument_position: PhysicalArgumentPosition)`，是预算生成的 ABI 槽身份，所有索引在一个 target/guard/slot kind 内稳定。尾随补槽表示为 `OpaquePaddingBinding(OpaquePaddingSlot)`，属于 `CallArgumentBinding` union 的 ABI-only 变体：它不对应 SourceProgram actual、dummy、`ArgumentPlan` 或 Fortran 引用，只可在 `CallArgumentSlot` 中携带 `NoArgumentPlan`。`DummyActualBinding` 和 `OpaqueExternalActualBinding` 必须在同一 `CallArgumentSlot` 携带其 `GuardedValue[ArgumentPlan]`；`AbsentDummyBinding`、`AlternateReturnBinding`、`OpaquePaddingBinding` 必须携带 `NoArgumentPlan`。因此 binding 与 plan 通过同一个 slot 配对，不存在两条独立 tuple 按偶然索引对齐。`PassedObject` 只引用其 `CallArgumentSlot`，对象访问/ dummy identity 必须与对应 binding 相等，不复制第二份 `ArgumentPlan`。`OpaqueExternalActualBinding` 只用于没有 known formals 的隐式接口位置实参；无 dummy identity 的接口不能伪造 dummy `EntityID`，也不能接受未能解决的 keyword 关联。每个调用点的 `CallPlan` 保留源实际的有序 slots，然后按该 variant 的 hidden bundle 追加隐藏槽及必要 padding。known native formals 的 all-void* prototype 仍由 `DummyActualBinding`/`AbsentDummyBinding` 表达语义 dummy 槽，发射适配按 formal visible/hidden layout 执行。sealed lowering 只消费上述 contract/plan，不运行时扫描其它调用、不按名称查最大 arity，也不把未解析 actual list 原样交给旧 lowering。

`AlternateReturnFormal(dummy_entity, source_position, alternate_return_index)` 是独立 formal 变体，不带普通 data representation、INTENT、OPTIONAL 或 VALUE 字段。Fortran `*label` actual 用 `AlternateReturnBinding(source_label_id, dummy_entity, dummy_position, alternate_return_index)` 表示并占一个 `CallArgumentSlot`，但其 plan 必须是 `NoArgumentPlan`，不得伪装为表达式 `NodeID` 或普通 `ArgumentPlan`。index 是按 formal 顺序从 1 开始计数的 alternate-return dummy ordinal，而非普通 C ABI slot index。`SourceLabelID` 是 caller-scope label definition identity（scope、label 定义语句 NodeID、源 label number）；`ControlPlan` 将它解析为唯一控制目标。`AlternateReturnDispatchEntry` 只引用同一个 CallPlan 中的 slot position、alternate-return index 与 `SourceLabelID`，不得重复建立另一份 dummy binding。Seal 校验每一个 AlternateReturnBinding 恰有一个 continuation entry，index、dummy EntityID 与 label identity 一致；ProcedurePlan 含 AlternateReturnFormal 当且仅当其固定 ABI return convention 和所有对应 CallPlan variant 使用 `AlternateReturnIndex`；此时 Fortran semantic result/CallResultProtocol 均为 `NoResult`，continuation 消费返回的整数 index 并按 entry 分支。没有 AlternateReturnFormal 时不得使用该 return convention；无 alternate-return actual 的调用显式使用 `NormalContinuation`，并且没有 dispatch entry。BoundLowering 可将已定返回 index 发射为 CppIR 条件 goto，但不能从裸整数/label 字符串重新绑定。

过程结果的 `shape` 不得由 `TypeExpr` 或 C++ array type 推断。`ProcedurePlan.result_protocol: ResultProtocol|NoResult`；`ResultProtocol.shape` 保存定义侧声明的 guarded `ShapeState`，subroutine 的定义侧明确为 `NoResult`。调用点的 result protocol 保存已按 `DummyActualBinding` 投影到调用域的 guarded shape。其 dimension bounds 仍引用 `ReferenceID`/`NodeID`，dummy 依赖通过同一 `CallPlan` 的 `DummyActualBinding` 集合闭合；计划必须登记这些引用与依赖。这样 array result temporary 的 rank、bounds、descriptor form 与 ABI hidden result 来源在封存前确定，lowering 不读取 `array_result_shapes`、`array_result_dims` 或 callee HIR dimensions，也不把 callee dummy 名称渲染进 caller scope。

Shape 的封闭值结构如下。guard 由外层 `GuardedValue[ShapeState]` 表示；每一个已知 case 都是完整且自洽的 `NoShape` 或 `ShapeSpec`。`NoShape` 是 resolved scalar。`ShapeSpec` 表示 array：`form` 是单一 shape class，`rank` 是 `KnownRank(n)` 或 `RuntimeRank(descriptor_entity)`；`dimensions` 在已知 rank 时恰有 `n` 项，assumed-rank 时为空，实际维度由 descriptor 在运行时携带。每个维度的上下界均是 tagged value，而不是 `None`、空字符串或依赖 C++ type 推断：

```text
ShapeState = NoShape | ShapeSpec
RankValue = KnownRank(int) | RuntimeRank(EntityID)
BoundExpression = (source: ReferenceID|NodeID,
                   dependencies: tuple[EntityID|ReferenceID|PlanID, ...])
FoldedBound = FoldedBoundValue(int) | NoFoldedBoundValue
ExpressionBound = (expression: BoundExpression,
                   folded: GuardedValue[FoldedBound])
DefaultLowerBound = (value: 1)
DescriptorBound = (entity: EntityID, dimension_position: int,
                    side: LOWER|UPPER,
                    source: ASSUMED_SHAPE|DEFERRED_SHAPE|ALLOCATABLE|POINTER)
AssumedSizeUpperBound = (dimension_position: int)
LowerBound = ExpressionBound | DefaultLowerBound | DescriptorBound
UpperBound = ExpressionBound | DescriptorBound | AssumedSizeUpperBound
DimensionPlan = (position: int, lower: GuardedValue[LowerBound],
                 upper: GuardedValue[UpperBound],
                 dependencies: tuple[EntityID|ReferenceID|PlanID, ...])
ShapeSpec = (form: ShapeForm, rank: RankValue,
             dimensions: tuple[DimensionPlan, ...],
             codimensions: tuple[DimensionPlan, ...])
```

`ExpressionBound` 保留源表达式的 `ReferenceID`/`NodeID` 和完整 EntityID/PlanID 依赖；`folded` 是同一 shape guard 下可用的静态整数，或者显式 `NoFoldedBoundValue`。`DimensionPlan.dependencies` 是 lower/upper 引用依赖的并集，seal 还要核对该并集与表达式中实际引用一致。未折叠但运行期合法的规格表达式仍是有界表达式，不是 unknown。assumed-shape/deferred-shape/allocatable/pointer 的运行期上下界使用 `DescriptorBound`，引用其实体 descriptor 与维度位置；assumed-size 的最后上界必须是 `AssumedSizeUpperBound`，不能伪装成 descriptor 可查询 extent。省略的下界按 Fortran 默认值用 `DefaultLowerBound(1)` 表达。assumed-rank 使用 `RuntimeRank` 且没有静态维度项；它与 unknown rank 不同，前者是已知的语言语义，后者只能出现在 `GuardedValue.unknown` 域。

每个 `DimensionPlan` 的 lower/upper guarded domains 必须覆盖其 containing shape case 的 guard；`ShapeSpec.form`、rank、维度数量与界限 tag 必须相容。outer shape cases 的 guards 在同一 source/compilation domain 中互斥且完整。所有 bound expression 引用及 descriptor EntityID 都必须出现在其所属 ShapeSpec/ResultProtocol 的 dependencies 中，并由 seal 验证存在、同 compilation、归属正确。source guard 上缺失、冲突或未知的声明 shape 维持为外层 GuardedValue 对应的 coverage 域，不能变成 `NoShape` 或空 dimensions。

`ProcedurePlan.result_protocol` 保存定义域的 `ResultProtocolCore` 和 callee-scope shape；shape 表达式继续引用 callee dummy 的 EntityID。调用侧的 `CallValueResultProtocol` 只含一个 shape，且它是唯一被消费的调用域 shape。producer 使用同一 CallPlan 的 `DummyActualBinding` 集合将定义侧 shape 每个 bound dependency 中的 dummy EntityID 投影到 actual `ReferenceID`/`NodeID`；其它依赖（如 module PARAMETER）保留其 EntityID。投影后表达式、actual slots、result protocol 和 CallPlan dependencies 的 guards 取交集，结果 shape 覆盖该 call variant 的 guard。Seal 必须验证 CallValueResultProtocol 的 kind、entity、type 与 hidden ABI slots 在相同 guard 上等于目标 ProcedurePlan 或 ExternalContract 的定义侧 `ResultProtocolCore`；不得另存或消费定义域 shape，不得重解析 dummy 名称。对 deferred/assumed/runtime bounds，调用域 shape 保留 descriptor 来源而不是伪造静态 extent。`NoResult`/无结果的 call case 没有 shape 字段，不能用 `NoShape` 代替。

`NoResult` 表示 subroutine/无值过程，没有 result shape。函数 scalar result 则有 `ResultProtocol.shape = NoShape`。`ExternalContract.result` 不因 `known_procedure = NoKnownProcedure` 而免除结果协议：外部 subroutine 明确使用 `NoResult`；外部 scalar function 显式提供 `NoShape`；外部 array function 必须提供其 guarded `ShapeSpec`、bounds 及 dependencies。无法从固定外部接口事实确定结果 shape 时，相关 coverage 留在 `missing`/`unknown` 并使 seal 失败；不得按“没有 shape”解释成 scalar。

### 6.2 public API

```text
build_source(parse_input, source_events) -> SourceProgram
collect(source, fixed_target, input_domain) -> SemanticBuilder
solve(builder) -> SolvedProgram
bind_and_plan(solved) -> PlannedProgram
allocate_and_export(planned) -> PlannedProgram
validate_and_seal(planned) -> BoundProgram

BoundProgram.entity(EntityID) -> FrozenEntity
BoundProgram.declaration(EntityID) -> BoundDeclaration
BoundProgram.reference(ReferenceID) -> BoundReference
BoundProgram.access_plan(AccessPlanID) -> AccessPlan
BoundProgram.operation(OperationID) -> OperationPlan
BoundProgram.call_plan(CallPlanID) -> CallPlan
BoundProgram.type_layout(TypeID) -> TypeLayout
BoundProgram.restrict(existing_result, source_guard) -> FrozenResultView

lower_program(BoundProgram, EmissionContext) -> CppProgram
```

BoundProgram 没有按名称的 get/lookup/resolve、推断或 classify 方法。索引缺失抛 MissingBoundRecord，不返回 None。显式无对象、无 hidden、空参用 tagged 值表达；缺字段不能解释成“没有”。

`EmissionContext` 使用 slots、明确字段和具体协议；不继承旧 LowerContext，不提供 `__getattr__`、任意 extras map 或 builder callback。允许的内容仅为 BoundProgram、固定 ABI target、输出文件/节点位置、private CppIR temporary allocator、输出已发射集合。formatter/ABI wrapper 只能接受计划中的表示和已降低的表达式，不能接收名字解析能力。

## 7. ABI、独立参数和条件操作

### 7.1 权威与双端一致

所有 ABI 规则保留在 `src/abi/` 和 `src/type_mapping.py`。分析期的纯 classifier 只将显式 TypeExpr/ShapeSpec、ProcedurePlan formal、AccessPlan 和 FixedABITarget 映射为已定义的 ArgumentRepresentation/ArgumentAdaptation 候选；它不创建 HirCallArg 字符串快照。`OperationPlanPass` 是 actual-to-dummy/opaque-slot 绑定、typed ArgumentPlan/CallHiddenBundle 和调用点 arity budget 的唯一 producer；它消费 `SemanticSolvePass` 发布的 ProcedurePlan formal/hidden slots、ExternalContract 接口事实及 typed SourceActual/BoundReference。`BoundLoweringPass` 和 `ForwardDeclPass` 只读封存的 `CallPlan`/`ProcedurePlan`/`ExternalContract`：后者据 ExternalContract 已冻结的 budget 产生外部原型，前者按同一 CallPlan 的 ArgumentPlan 与 CallHiddenBundle 发射 visible/semantic-hidden slots，并按 `OpaquePaddingBinding` 发射显式物理 padding。旧 `CallABIClassifierPass` 对 HIR 的原地标注、`CallArgCountPass`/`collect_call_arg_counts` 对 `HirCallArg` 重新计数、裸/qualified name maxima、`ctx.call_arg_*` sidecars 及各 lowering helper 的跨站点补槽必须删除。封存前须证明本次 CompilationID 下目标 call-site inventory 完整；缺失、冲突或无法解析 target 的预算留在 `GuardedValue` 的非-known coverage，seal 失败而不采用默认槽数。

ProcedurePlan 是 formal、原型、definition、ENTRY/native adapter 的共同输入。CallPlan 引用对应的 ProcedurePlan，并保存 actual 转换。ProcedurePlan 必须有完整 dummy/result/hidden/恢复字段，不能只保存 variants，而由 HirParam 提供基础类型/属性。

每个 call variant 联合保存 target、keyword mapping、optional/absent、PASS/NOPASS、对象位置/类别、visible/hidden slots、result。不同 variant 的 dependencies 取并集；合并时 guard 取交集，不用 `outer_guard or row_guard`。

### 7.2 正交表示

CallPlan 分成相关组件：target/signature/返回协议的变化组成联合 variant；独立实际槽各持 GuardedValue[ArgumentPlan]。只有共享依赖或槽数/相关协议发生联动时才联合，不把所有 dummies 展成 full signature product。

lowering 对一个实际槽发射该槽的预处理表达式选择；相应 formal slot 在参数列表中有相同源条件。条件结果/隐藏槽的相关 bundle 联合处理。多参数整条调用仍只发一次，除非整个 target/协议确实必须分派。即使多个臂策略同叫 call，也比较完整计划。

条件包装包含 prefix temporary、表达式、suffix/copy-back 的完整 bundle。保持求值次数、临时量寿命和写回；传引用不得换成值拷贝，VALUE 临时对象不能在被调过程使用前销毁。CppIR 负责将预处理 directive 发射在合法行首，不能用运行时 ternary 替代 CPP。

CppIR 的 choice 节点保存纯 C++ 条件、各分支 CppExpression/CppStatement 及已选定的输出 bundle，不保存 GuardID/EntityID 或 Fortran 回调。低层 wrapper 可以按已定 adaptation 构造 C++，不能接收 HirParam/原表达式类型再判别 ABI。临时量名称可在发射时从预留域分配，临时量类型、初始化动作、求值和销毁位置必须已在 ArgumentPlan 中。

共享站点指向不同实体/操作时，先使用语义阶段已定 AccessPlan/CallPlan；在最小绑定/操作位置发射带源条件的 choice。lowering 不捕获某段诊断文字后重新 resolve，也不逐臂查询活表。

### 7.3 合成操作

所有合成语义工作在封存前完成：ENTRY wrapper、passed object、procedure-pointer component、defined assignment/operator、默认初始化、finalization、隐式 deallocate、I/O helper。

`SyntheticSiteID=(源/容器 NodeID, 合成种类, 结构路径)` 在 inventory 中分配。运行时数组元素数量不要求生成逐元素语义实体：预先冻结一个带对象访问路径和 rank/循环参数的动作模板。lowering 可实例化 CppIR 临时量、循环与访问表达式，不构造未绑定 HirCall 再送给旧 lowerer。

### 7.4 WRITE item evaluation

`OperationPlanPass` 是 `WritePlanIndex` 的唯一 producer，按 WRITE statement NodeID 建立 `WriteTransferPlan`。这只为 WRITE evaluation closure 增加一个 typed record，不把其它 FORMAT、NAMELIST、READ、OPEN/CLOSE 等职责改名或压入该 record；它们仍属于 §6.1 所列的广义 IOPlan family。每个输出 item 保留 NodeID、源序号及其已绑定值来源；`EvaluateDuringItemProcessing` 表示按正常 WRITE item 路径求值，`PreEvaluateUserFunctionBeforeWrite` 则是一个明确的 compiler/runtime compatibility action，保存直接用户函数的 OperationID 和唯一 `WriteValueTemporaryID`。该 action 只适用于 sealed source plan 确认 WRITE 有一个输出 item、不是 internal-file WRITE，且该 item 本身是具有结果的非 intrinsic procedure call 的 guard。不得因生成后 CppIR 恰好是函数调用而反推此语义选择。临时值类型来自该 CallPlan 的 `CallValueResultProtocol`；源表达式恰执行一次，临时生命周期覆盖完整 WRITE transfer。其他 item 数、internal-file 或 intrinsic/复合表达式调用形态均不满足该 action 的条件，保留 `EvaluateDuringItemProcessing`。

每个 output item 的 `value_source` 必须查到唯一 `BoundExpr`，其 `value` 是 `BoundAccessValue`、`BoundOperationValue` 或 `BoundConstantValue` 的完整 typed case；字面/常量值不得留作只有 NodeID 的占位，复合表达式根必须引用其 bound OperationID。`PreEvaluateUserFunctionBeforeWrite` 仅可引用 root `BoundOperationValue(call_operation)`，并且该 OperationID 必须查到带 value result 的 `ProcedureCallOperation`/CallPlan；intrinsic call、operator result、常量、access、嵌套于更大表达式的 procedure call 都不能匹配此 direct-call case。`BoundExpr` 的 type/shape/value guard 与 item/WRITE guard 逐域覆盖，并把实际 access/operation/constant dependencies 纳入 WriteTransferPlan。

此时序选择是显式计划事实，不宣称是 Fortran 标准要求的通用函数调用重排。F2018 §12.6.4.5.1 规定 output-list item 的处理顺序及每项开始处理时确定其所指定实体所需的值；§12.12(2) 将嵌套 I/O 定义为 recursive I/O，并限制其识别外部 unit（含允许的 child transfer 情况）。仓库的 `write.h` 另有 `f2c_write_depth`，会抑制写入过程中调用函数所触发的 nested WRITE；旧 `WriteFuncHoistPass` 因此在特定 WRITE 形态下将函数求值移到 transfer 开始前。该改动改变函数执行时所处的 I/O context，不能归类为仅由 CppIR 节点种类证明等价的纯优化。保留这一行为时，OperationPlanPass 必须将其显式写入 `WriteTransferPlan`；若缺少直接 call identity、结果协议、guard 或临时类型，seal 失败，不做启发式 hoist。

`BoundLoweringPass` 是 `WritePlanIndex` 的唯一语义消费者：它按计划产生临时初始化与 `CppWriteStmt` 的 item 引用，不在 lowering 后根据 `CppFunctionCall`/`CppF2CAbiCall` 重新选择 hoist。旧 `WriteFuncHoistPass` 的 single-item/non-intrinsic/internal-file predicate 和从调用节点合成临时量必须删除。若 CppIR 仍需要把已计划的临时声明与 WRITE 放入避免 goto 跨越初始化的复合语句，那只是按既有 CppIR `CppGoto`/`CppLabel` 结构做词法作用域投影，不得改变或重新判定 `WriteTransferPlan` 的 evaluation action。

## 8. 类型、存储、命名及语言容器

TypeLayout 的 subject 是 TypeID；parent、component、binding owner 都使用稳定身份。条件 parent 链按 `(TypeID, restricted guard)` 遍历，跨层 guard 取交；不能用 source_name、emitted name 或 last-wins 去重，也不能用 `g or inherited_g` 替代条件相交。

parent alternatives 的依赖也必须入 TypeLayout.dependencies；查找绑定、构造、默认初始化和 final 选择必须消费同一父链结果。某个消费者新增递归不等于所有父链消费者已经迁移。visited 保留实际类型身份和域；同 owner、同拼写的两个条件类型也不能互相去重。

默认初始化和 final 选择由 LifecyclePlan 给出。某臂有默认初始化不能无条件触发其它臂；UNKNOWN 大小不是零。对对象/成员/父对象的 descriptor、rank 和 final 过程已联合确定。

`StoragePlan` 是一个物理 storage region 的唯一所有者；owner 只保存在其 `StorageID` 的 tagged identity 中，不在 plan payload 复制。StorageID 的 owner 按以下互斥规则确定：普通非关联实体使用 `EntityStorage(EntityID)`；不连接 COMMON 的本地 EQUIVALENCE 连通分量使用 `LocalEquivalenceStorage(EquivalenceRegionID)`；含有 COMMON 成员的整个关联分量使用 `CommonBlockStorage(CommonBlockID)`。因此，一个本地实体经一条或多条 EQUIVALENCE 关联到 COMMON 后，归属于该 COMMON 的同一个 StorageID；不再为它另建本地 region。该分量中的每个实体在同一 guard 下恰有一个 `StorageLocationID=(StorageID,EntityID,guard)`，offset 指向同一字节区域。相交的 EQUIVALENCE 语句先按实体关联求传递闭包，形成一个 EquivalenceRegionID；若闭包连接 COMMON，则 StorageOwner 提升为对应 CommonBlockID。跨两个不同 COMMON 块的 EQUIVALENCE 无效并使 seal 失败。

`CommonBlockID` 以 CompilationID 和 Fortran common-block 名称身份键建立，blank common 在该编译单元内单独身份化。所有文件、主机/内部单元和声明变体中的同名 COMMON 声明进入同一 StorageID；`CommonDeclarationLayout` 为每个 UnitVariantID/ScopeID 保留独立 source guard、DeclarationID 顺序、按源次序排列的成员 StorageLocationID 和该声明的 `declared_extent`。它们不是互相覆盖的声明缓存。相交 guard 下具名 COMMON 必须具有标准要求的相同 storage-unit sequence 和总大小；该比较以 ABI storage unit 归一化，不能错误要求不同作用域中的实体声明身份/拼写相同。互斥 guard 下保留各自布局臂。blank common 按标准允许不同作用域大小不同；其声明视图保留各自长度，而共享 StoragePlan 的区域 extent 覆盖最大声明范围和 EQUIVALENCE 扩展范围，所有同名/blank 声明从共同首 storage unit 起始。EQUIVALENCE 扩展只加在相应声明/guard 的 common sequence 末尾；跨作用域共同存储区最终长度按这些扩展后的 range 计算。该区分依据 F2018 §8.10.2.3–§8.10.2.5。blank common 不允许初始定义。输出名只由 NamePlan 统一分配，StoragePlan 不保存 emitted C++ name。

每个 StorageLocation 的 byte_offset、byte_extent、alignment 由同一 guard 下的 TypeExpr/ShapeSpec、TypeLayout 和 `StorageLayoutConfiguration` 得出。配置含固定 ABI target 及由 ABI/type-mapping 输入冻结的 intrinsic/Cray-pointer 表示尺寸和对齐；派生类型布局引用对应 TypeLayout。类型 kind/character length、数组 extent 或 ABI 表示尺寸缺失/冲突/未知时，不能把它当作零、默认宽度或当前编译器偶然值，StorageLayout seal 必须失败。每个被使用的 storage guard 必须恰有一个完整 `StorageLayoutConfiguration` case，配置与 StoragePlan/BoundProgram 的 FixedABITarget 相同；尺寸或对齐覆盖不完整时拒绝 seal。EQUIVALENCE 中每个成员相对锚点的位移必须满足该类型的 storage association 要求；COMMON 只可由 EQUIVALENCE 扩展到末尾之后，不得向首对象之前扩展，也不得连接两个 COMMON 块。各适用标准约束分别按 F2018 §8.10.1.2、§8.10.2.2–§8.10.2.5 校验。引用的物理基址由 `BoundReference` 的 EntityID/guard，经其 `BoundDeclaration.storage_id` 和 `BoundProgram.storage_location(StorageID,EntityID,GuardID)` 唯一取得；`AccessPlan` 再应用 component/index/section/substring 选择。EQUIVALENCE alias view 指向同一个 StorageLocation 和 byte offset，读写都对原字节生效，不复制或同步值，也不属于初始化生命周期。

`StoragePlan.initializations` 唯一持有静态 DATA 语义动作。每个 action 以源 NodeID、动作序号和 guard 稳定身份化，`writes` 按 Fortran 源顺序保存已展开的目标/常量配对；DATA implied-do 按控制变量迭代次序展开，数组对象按 Fortran 元素次序展开，不能在 lowering 中重建顺序。每项写入通过 StorageLocationID 和 guard 下的 byte offset 写入 region；ConstExpr 的转换类型来自 DATA 目标实体自己的 BoundDeclaration/TypeExpr，即使该目标经 EQUIVALENCE 与另一种类型的 COMMON 对象重叠也不改用别名实体的类型。目标/常量、repeat/implied-do、shape、偏移或值转换任何一项未解时 seal 失败，不生成部分初始化。

`SAVE` 和静态存储时长属于 StoragePlan：显式 SAVE、SAVE 全部、声明或 DATA 初始化隐含 SAVE，以及 EQUIVALENCE 关联带来的 SAVE 传播分别由 `SaveEvidence` 表达。named COMMON 未保存时，RETURN/END 可能使其数据对象 undefined；blank COMMON 的非 pointer data object 不因 RETURN/END 变为 undefined，按 F2018 §8.10.2.4–§8.10.2.5。pointer-definedness 仍由相应对象生命周期/定义状态规则处理，不借本 storage-duration tag 推断。初始化本身不被误作 alias 动作。Block DATA 只能为具名 COMMON 提供初始定义，且同一个具名 COMMON 不得由多个 BLOCK DATA program unit 重复拥有；一个 BLOCK DATA unit 可以为多个具名 COMMON 提供有序 action。DATA 与 BLOCK DATA 来源保持不同 Source variant，但写入进入同一受影响 StoragePlan。

`StorageLifecyclePlanPass` 是完整 `LifecyclePlan` 的唯一 producer。它将已求解的对象创建、procedure entry/exit、finalization、默认初始化、隐式 deallocation 及相关 OperationPlan/AccessPlan facts 固定为 `object_actions`；不重做类型、final target、CallPlan 或对象访问解析。`AssignmentEvent` 只记录已确定赋值操作前后需要的对象生命周期副作用，不替代或重新分类其 `OperationPlan`。它同时读取已完成、等待 SemanticSealPass 验证的 StoragePlan actions，对每个 StorageID 仅根据该 region 的初始化动作 guards 划分互斥且覆盖完整的 `InitializationGuardCellID`；不得引入与该 region 无依赖的条件变量。每个 cell 恰产生一个 `(CompilationID,StorageID,cell,BeforeMainProgramEntry)` once domain 和一个 site。该 cell 的 `initialization_ids` 恰含在整个 cell 上生效的所有 DATA/BLOCK DATA action ID，保留其 tuple 次序并各执行一次；guard 不相交的 sites 不会在同一构建臂重复执行，部分重叠的 action guards 在 seal 前被精确划分，而不是各自生成重叠初始化器。若无法建立互斥、完整 coverage 或确定每个 cell 的 active action 集，seal 失败。相同来源按语句/数据对象顺序保持次序；不同来源只有在写入不重叠时才可按稳定 Source ID 次序合并。对同一具名 COMMON，标准限定至多一个 BLOCK DATA owner；该 owner 中多个 DATA 语句仍聚合到该 StorageID/cell 的单一 site 和 once domain。若相交 guards 下 source action 冲突或违反初始化约束，seal 拒绝该 cell。不同 StorageID 可各自初始化，不通过共享 guard 隐式扩大依赖。`LifecyclePlan` 只引用已定 object action dependencies、StorageID、StorageInitializationActionID、guard 和 once domain，不复制 offset、alias、ConstExpr 或 SAVE 事实。BoundLoweringPass 是对象 lifecycle 和 storage schedule 的唯一 CppIR consumer：按 object action 的 guarded event/访问路径/循环和已解析 effect 发射 final/default-init/deallocate 等动作；根据 storage site 引用的 StoragePlan 初始化动作构造 CppIR 全局初始化器/保护。NamePlan 提供生成名称。StoragePlan/StorageLocation 用于声明和读写，LifecyclePlan 只用于按时机执行动作。

Storage seal 的一致性检查是结构性的：StoragePlan 的 StorageID owner 必须与唯一 owner rule 一致；StorageLocationID 的 StorageID/EntityID/guard 必须等于其 payload 和所属布局臂；相同 EntityID/guard 只能解析到一个 StorageID/StorageLocation，EQUIVALENCE 的传递分量不得分裂。CommonBlockID 的 CompilationID/名称身份、declaration guard、ordered members 和 declared extent 必须覆盖每个 SourceProgram COMMON 声明；区域 extent 必须覆盖所有 location 与 EQUIVALENCE extension。StorageInitializationActionID 必须逐项等于 action payload 的 StorageID、source NodeID、ordinal 和 guard；每个 write 的 target 属于同 region，offset 在对应 layout guard 内有效，expanded source ordinal 唯一且保序。StorageLayoutConfigurationID 与配置 payload、StoragePlan 和 FixedABITarget 一致，并对布局依赖的每种 storage representation 有完整 guard coverage。`LifecyclePlan.object_actions` 中每个 event、guard、AccessPlanID、CallPlanID/DefaultInitializationPlanID 和 rank loop 都须存在并满足 coverage；每个合成 action 在每个有效 guard case 恰出现一次，final/default-init/deallocate 不得在封存后重新选择。`storage_initialization_sites` 中每个 action ID 恰在其有效 guard cells 下执行一次，不能缺漏、重复、悬空或在不生效的 guard 下执行。任何 ID/guard 不匹配、布局不全、目标未知、无法证明的 COMMON/EQUIVALENCE 合法性、冲突或未解析值都使 seal 失败；不得由 legacy lookup、默认尺寸、零 offset 或 CppIR 构造补齐。

名字先收集完整实际 C++ 命名域，再统一分配，最后发布一份 NamePlan：TU definitions、固定过程/模块 ABI 名、局部/hoist 名、C 库/关键字与 runtime/helper/temp 名。复用 AbiTarget 和既有 CLIB 规则；不复制清单。固定 ABI 名不改；可改内部名避让全部占用，二次分配幂等、遍历顺序不改变结果。ENTRY 排除按 owner 身份，不按显示名。

命名域键包含实际 TU、C++ lexical owner 和未限定名称可见性。已限定的 `f2c::` 成员不会无条件占用所有局部名称；只有实际 using/未限定引用和头文件注入进入相应域。由固定 ABI 产生且不可改名的真实冲突必须准确诊断，不能悄悄改变链接名。内部 helper/temp 名经同一分配器的预留域产生，不能在 freeze 后临时决定一个实体的新名字。

FORMAT、label、NAMELIST、I/O、ASSOCIATE/SELECT TYPE/RANK、statement function、intrinsic/operator/assignment 均有显式实体或操作计划。纯控制流保留源语法，涉及变量/类型/存储的问题从计划读取；不因看似低频而留给旧 helper 查询。

## 9. 输出源条件、模块与支持头

输出优先级固定：源臂内直接生成 → 保留符号类型/界限表达式 → 一次性 typed alias/存储引用绑定 → 独立 slot choice → 必需的相关操作 choice。不得在每个无关使用点重新复制全部条件。

例如具名 kind 的预期结构如下，`f2c_real<K>` 的具体拼写由 ABI/type-mapping 层定义：

```cpp
#ifdef WIDE
inline constexpr auto F2C_ABI_MODULE(m, selected_kind) = 8;
#else
inline constexpr auto F2C_ABI_MODULE(m, selected_kind) = 4;
#endif
extern f2c_real<F2C_ABI_MODULE(m, selected_kind)> F2C_ABI_MODULE(m, x);
```

参数常量在消费者可见的受保护声明中，变量定义在源文件；保持模块 ABI 拼写，不用 namespace 或把 selected_kind 从模型/产物中吞掉。

提升到头文件的接口必须在原宏 epoch 上求值。ExportPlan 逆向提取相关宏事件切片，生成单独支持头：私有宏一致改名、保留所需条件 define/undef/include 展开副作用、在原顺序捕获 selector。源文件和公共头在相关声明前包含同一支持头。支持头有独立 include guard；跨 TU 不引用另一 TU 私有未定义 selector。

普通源事件继续按源顺序发射；已进入支持头的接口依赖事件用映射避免重新求值为另一个 epoch。不得重放无关宏/include 副作用。外部接口宏要求同一生成目标使用一致构建入口配置；无法获得依赖切片则准确诊断。

## 10. 无效域、未知与诊断

`DomainState` 区分 Resolved、SourceInvalid、AnalysisIncomplete、InputMissing、Unsupported、ProofUnknown。UNKNOWN 不等于无效源，不等于没有候选，也不触发 scalar/default/type=0。

判定 SourceInvalid 必须同时具备：该 scope 的声明、合法关联、隐式规则与必要 provider 均收集/求解完成，guard 有有效证明，且违反明确语言约束。这个批量 readiness 由阶段完成状态和结构验证产生；不要求通用细粒度 revision 证书系统。

仅部分组合无效时保留有效域；无效域可以让源结构自然编译失败，必要时在已有操作分派位置输出带来源的 unresolved 节点。不得在缺类型时造假值/假原型。没有任何可支持域且确有源约束错误时诊断源错误；分析未完成则诊断转换器缺口。

例：IMPLICIT NONE 下 HAVE_X 声明 x、USE_X 使用 x，仅 `USE_X && !HAVE_X` 无效；若可能存在未完成的 USE provider，不能作该结论。

诊断必须带源 span、可读 scope、源条件、候选声明、事实/操作家族及缺少输入/实现的具体原因。内部 selector 能反查源 directive。异常类型是结构化状态，不能匹配英文报错子串决定语义。

## 11. 文件落点与依赖

下列是确定的职责落点；新文件尚未存在不代表允许在其它层实现同一权威：

| 路径 | 职责 |
|---|---|
| `src/hir/source_model.py` | Origin/Node/Scope/Arm 等 ID、SourceProgram、源结构 registry |
| `src/hir/guards.py` | GuardArena、CPP 条件值、来源、证明与 immutable restriction |
| `src/hir/semantic_values.py` | TypeExpr/Shape/Const/Role/GuardedValue 等不可变值 |
| `src/hir/semantic_builder.py` | collect/solve 的私有 cells、依赖/SCC、阶段断言 |
| `src/hir/associations.py` | scope/name 类别、USE/host/IMPORT 闭包与声明归属 |
| `src/hir/semantic_plans.py` | Access/Procedure/Call/TypeLayout/Storage/Lifecycle/IO/Export 计划 |
| `src/hir/bound_program.py` | BoundHIR、封存验证、只按 ID 的 public 读取器 |
| `src/abi/plan_types.py` | 无 HIR 依赖的 ABI spec / slot / representation 值 |
| `src/abi/classify.py` | 显式事实输入的唯一 ABI classifier，重构既有规则 |
| `src/passes/` | 一个文件一个 pass；收集/求解/计划编排，不发射 C++ |
| `src/lowering/bound_context.py` | 无活表的 EmissionContext、output-only 临时量 |
| `src/lowering/bound_*.py` | 按家族消费 BoundHIR；完整替换旧消费链 |
| `src/cpp_ir/` | 与 Fortran 无关的 C++ choice/参数 bundle/发射和验证 |
| `src/steps/step2_preproc.py`、`step3_parse.py`、`src/parser/` | 源事件、token DAG、语法续接和序列化入口 |
| `src/passes/pipeline_def.py` | 唯一生产路径；已封存模型是 lowering 的必需输入 |

semantic 模块可依赖 source HIR 与 ABI 的纯值/规则；不得导入 lowering。ABI 不导入 HIR；CppIR 不导入 Fortran/HIR。规则和中间值分离避免反向层依赖。

### 11.1 生产 pass 顺序和字段契约

预处理和 parse 步骤先完成源模型序列化。step6 将源事件包传入 PassContext；raw dict AST 仍只有首 pass 可以读取。前八个 pass 后保留 `purge_ast_after_n_passes=8`，第二至第八个也从 SourceProgram 读取，不从 raw AST 取补充语义。

| 顺序 | pass / 文件 | 主要输入字段 | 发布字段 |
|---|---|---|---|
| 0 | FortranASTToHIRPass / ast_to_hir.py | raw input_data、source_event_bundle | source_program |
| 1 | SourceValidationPass / source_validation.py | source_program | source_validated |
| 2 | ScopeCollectPass / scope_collect.py | source_program、source_validated、abi_target | semantic_builder、scopes_collected |
| 3 | DeclarationCollectPass / declaration_collect.py | source_program、semantic_builder、scopes_collected | declarations_collected |
| 4 | AssociationClosurePass / association_closure.py | semantic_builder、declarations_collected | associations_closed |
| 5 | ImplicitEntityPass / implicit_entity.py | semantic_builder、associations_closed | implicit_entities_collected |
| 6 | ReferenceInventoryPass / reference_inventory.py | source_program、semantic_builder、implicit_entities_collected | reference_inventory |
| 7 | CollectionValidationPass / collection_validation.py | semantic_builder、reference_inventory | collection_ready |
| 8 | SemanticSolvePass / semantic_solve.py | semantic_builder、collection_ready、abi_target | solved_program |
| 9 | OperationPlanPass / operation_plan.py | solved_program、reference_inventory、abi_target | operation_plan_index、call_plan_store、write_plan_index、planned_program |
| 10 | StorageLifecyclePlanPass / storage_lifecycle_plan.py | planned_program | storage_lifecycle_ready |
| 11 | NameExportPlanPass / name_export_plan.py | planned_program、storage_lifecycle_ready、abi_target | export_ready |
| 12 | SemanticSealPass / semantic_seal.py | planned_program、export_ready | bound_program |
| 13 | BoundValidationPass / bound_validation.py | bound_program | bound_validated |
| 14 | BoundLoweringPass / bound_lowering.py | bound_program、bound_validated、abi_target、WritePlanIndex | cpp_program |
| 15+ | 纯 CppIR validation/变换与 EmitPass | cpp_program、固定输出选项 | cpp_program / emitted |

表中的 ready 字段是成功阶段 token，验证其输入身份后才产生；设置 bool=True 不能代替实际检查。metadata 必须另外列出所有实际 ctx 读取和原地修改，例如 collect pass 对 semantic_builder 的写也算 produces。纯函数细分 family handler，不增加绕过主链的 pipeline factory。

SemanticSolvePass 的 family handlers 为 declarations/constants/types/layout/signatures，拥有规范 property 并按依赖/SCC 调度。其中 `StorageLayoutHandler` 是 StoragePlan 的唯一 producer：它消费已收集的 COMMON/EQUIVALENCE/DATA/SAVE/BLOCK DATA 源事实、完成的 TypeExpr/ShapeSpec/TypeLayout/ConstExpr、FixedABITarget 与有完整覆盖的 StorageLayoutConfiguration，发布唯一 storage owner、位置、alias/layout、SAVE lifetime 和静态初始化动作。COMMON 声明、EQUIVALENCE 连通关系、DATA 初始化列表等输入事实可在 builder 中分阶段收集，但不得形成另一份可供 lowering 查询的 layout/offset/initializer sidecar。StorageLifecyclePlanPass 是完整 LifecyclePlan 及 storage initialization synthetic sites 的唯一 producer；它消费已求解的对象生命周期/Final/DefaultInit facts 和已解析的 OperationPlan/AccessPlan call/action IDs，以及已完成、待 seal 的 StoragePlan action IDs，冻结 object action order 与 per-storage once-domain schedule，不重做上游语义选择。它不决定 StoragePlan 的类型、尺寸、位置、别名、值或 SAVE 语义。`SemanticSealPass` 验证每个 StorageID owner 唯一、每个实体/guard 下恰有一个位置、EQUIVALENCE 关联闭包/COMMON 约束成立、布局配置覆盖、LifecyclePlan 两个 payload 的 coverage 完整以及初始化 action 与生命周期 site 恰好关联一次且无悬空引用。`BoundLoweringPass` 是 StoragePlan/LifecyclePlan 的唯一 CppIR consumer：声明、COMMON storage、reference access、object lifecycle actions 和初始化器均只按已封存 plan IDs/StorageLocationID/StorageInitializationActionID 投影，并由 NamePlan 取得 emitted names。

`CommonLayoutPass`、`EquivAnalyzerPass`、`BlockDataPass` 等旧 pass 仅作为 SourceProgram事实入口迁移到收集器/handler，不再拥有可变的二次语义表。旧 `CommonLoweringPass`/`CommonDataInitPass`/`BlockDataGenPass` 和 `src/cpp_ir/blockdata.py` 的分工严格拆开：前者的符号/类型/COMMON membership/size/offset/alignment/EQUIVALENCE 决策移入 StorageLayoutHandler；DATA/BLOCK DATA 值解析和目标存储位置也移入该 handler；原 helper 的 CppIR 节点拼装可保留为 BoundLowering 的纯投影。旧 `ctx.common_layouts`、`global_symbols`、参数侧表、从 HIR 重算 offset/initializer/once guard 的行为在封存后删除。缺少具体编译器 byte-size/alignment、guarded storage association、常量或目标 identity 时不得调用旧 helper 回退，StoragePlan 不可 seal。

OperationPlanPass 唯一生产 `OperationPlanIndex`、`CallPlanStore` 与 `WritePlanIndex`：普通过程调用发布 `ProcedureCallOperation` 并将 ABI 记录单独存入 CallPlanStore；user-elemental application、intrinsic operator/function/assignment、defined operator/assignment 分别发布对应顶层 OperationPlan variant，关联的 procedure ABI 调用只进 CallPlanStore。SemanticSealPass 验证每个 OperationID 恰有一个顶层 plan、每个 CallPlanID 在 store 唯一、owner/guard/target 一致且无悬空引用。BoundLoweringPass 是这些 operation records 的唯一 CppIR consumer，只读已封存索引与所引用的 CallPlanStore 记录；尚无闭合 payload/handler 的 operator/assignment case 在实现中必须 Unsupported。Intrinsic runtime helper 名称投影是 CppIR 构造映射，不能回写或替代 Fortran type/shape。缺少任意 intrinsic catalog entry、rule handler 或 output signature 时 OperationPlanPass/Seal 失败，不存在 `CallPlan`、ExternalContract 或旧 lowering 的兜底。NameExportPlanPass 一次分配名称并建立产物依赖。SemanticSealPass 检查 source 与 synthetic 两类库存均完整；任何需要晚改上游类型/签名的情形都回到该分析家族修正，不向后移动冻结点。

不在表中的旧 pass 逐一将语义职责迁入对应 handler；只有已证明不读写 Fortran 语义的 CppIR 变换可以留在 15+。例如原 SAVE/PARAMETER 后置注册必须进入收集/求解，原 COMMON/类型 CppIR 构造必须进入 BoundLowering，而非把旧 pass 原样插回新链。

## 12. 防止新旧双通道的门禁

第一条 BoundHIR 生产路径接入时，`create_full_pipeline()` 即使用新路径；不引入用户可见模式开关、文件级自动回退、旧 pipeline 备用分支。未完成家族明确 Unsupported，开发分支在全部家族退出前不能发布。

每个家族交付包含：唯一 producer → 记录字段 → 全部直接和间接消费者 → 删除旧路径 → 定向行为及拒错证据。只增加字段、API、helper、投影或减少扫描计数均不算交付。

门禁分三层同时存在：

1. **接口**：新 lowering 不能获得活表/旧 LowerContext；构造器、类型检查、包导入依赖阻断能力传递。
2. **静态用途**：检查 post-seal 可达函数与 shared helper；活表别名、闭包、字段访问、HirParam/类型重新分类都在范围，不能只 grep 方法名或豁免整个 src/hir。每个允许项有 output-only/ID 索引的用途证明。
3. **真实 pipeline 定向门禁**：在 seal 后使 builder API 拒读拒写，检查模型摘要与深层别名修改；故意注入一次 lookup/分类/嵌套写必须失败。每个已迁移家族有这一证据，不能等最后再启用。

未执行的已确认语义写在静态门禁中同样失败。尚未分类的用途保持未完成，不改标签凑零。最终 gate 测试不得 xfail/skip；源节点处理 registry 与实际节点类、引用/操作 inventory 集合必须相等。

## 13. 验证矩阵与完成定义

| 轴 | 必须覆盖的边界 |
|---|---|
| A 源与宏 | nested/elif/else、define/undef/redefine、同名宏不同 epoch、条件与重复 include、私有 selector 跨 TU |
| B 语法 | 完整/多个 unit、声明/执行、dummy/header、member/interface/BLOCK、token 宏、跨语句/END 分叉后合流 |
| C 名称 | 同名不同 file/host/construct、条件局部回退、USE/ONLY/rename/re-export/diamond、IMPORT、generic 冲突 |
| D 常量类型 | PARAMETER 依赖链、kind/length/bounds、数组/substring/procedure、编译期 inquiry、保留具名 ABI 常量 |
| E 调用 | caller/prototype/definition/ENTRY/native 一致；keyword/optional/VALUE/CHARACTER/descriptor/CLASS、PASS(name)/NOPASS、result |
| F 类型存储 | 条件成员/多层父类/final、SAVE/DATA/BLOCK DATA、COMMON/EQUIV 对齐与写穿别名 |
| G 其它语言 | FORMAT/label/NAMELIST/I/O、intrinsic/defined operator/assignment、construct entities、statement function |
| H 正交性 | 多个独立声明和参数线性增长、加入无关组不改变计划；加入真实依赖后局部关联 |
| I 异常域 | 稀疏有效域、缺宏输入、未定义外部接口、proof UNKNOWN、未完成 provider 不误判源无效 |
| J 产物 | 一次转换、多宏编译；头文件独立/重复/交换包含；相同支持头；原生 Fortran 混合链接 |
| K 边界 | 全部必需记录齐全、同 CompilationID、missing 立即失败、post-seal lookup/推断/分类/深层写被拒 |
| L 声明归属 | 属性前后顺序、互斥完整定义共享属性、同一 dummy 条件 CLASS/TYPE、ENTRY owner |

开发期间仅运行受影响的必要单元测试与 `test.py` 定向行为验证。继承用户授权：无需先从既有运行失败中发现问题才允许实现设计；新增能力仍需能区分错误实现的测试。测试与源码分开提交。

完整功能内部自洽后，统一运行既有无过滤 `python3 scripts_v2/test.py run`，并运行项目发现的全部既有 corpus 验收。已有 `regression_test.sh` 若完整包含这些步骤，执行它一次，不另重复整套 pytest/test.py。具体本地命令、版本与日志在 ignore 中记录。

不改编译器、`--cc`、宽度/发现规则、超时、黑名单、PASS 标准或测试基础设施参数。未执行项不能当通过；corpus 的 TOTAL 来自发现，FAIL 必须为零。旧版归因仅对实际失败项按 archive/rebuild 工具定向复验，不为建立基线提前全跑旧版。

完成要求：A–L 每项有结构和必要行为证据，全部家族迁移、所有旧消费链退出、生产 gate 真正启用、全部发现的验收项实际执行、无新增 FAIL/DIFF 且新增需求通过。存在的既有失败不能豁免本规格要求。只有这些条件同时成立才能报告完整 branch aware。

## 14. 变更规则与依据

语义取舍先更新本规格相应契约，再实施；不以 Q&A 附录保留互相冲突的规则。实现细节能从契约推导时自行推进，不反复问同一问题。若有直接证据证明需求在约定输入边界内不可达，停止并提交最小反例；工作量大、用例失败或 proof UNKNOWN 不构成不可达证明。

语义依据来自刀盾库中的 Fortran 标准及 Flang Semantics：名称解析建立 scope 树，声明与表达式分析在 lowering 前完成，最终声明检查读完成的语义结果。CPP 是源扩展层；不把其规则伪称为 Fortran 标准。ABI 以本项目既有 `src/abi/`、type mapping 和原生混合链接验证为准。
