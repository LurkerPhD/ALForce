# Branch-aware HIR：重建设计规格

本文规定 branch-aware 的目标行为、权威数据结构、分析算法、生成接口与退出条件。它是实现约束，不是完成声明。源码是否已实现、审计、命令结果和排程均放在 `docs/ignore/`。实现不得以旧分支历史上的“部分完成”替代本文的退出条件。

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
| MacroEpochID | 源事件身份及前驱宏环境；guarded 宏写操作均入事件链 |
| MacroCandidateSetID | SourceID、候选配置源序号、完整宏操作集合摘要；一个 ID 只标识一个不可变候选配置集 |
| ArmID | 条件组 OriginID 和源 arm 序号 |
| GuardID | 条件 arena 中的规范表达式身份，关联 epoch/来源 |
| ScopeID | FileID、父 ScopeID、scope 种类、建立节点 NodeID |
| UnitVariantID | 程序单元头 NodeID、owner ScopeID、源条件路径 |
| DeclarationID | owner ScopeID、声明 NodeID、声明项位置 |
| EntityID | 实体种类、定义 ScopeID、建立 DeclarationID/头部 anchor |
| ReferenceID | owner、语法 NodeID、引用字段位置；复制保留源 ID，另有 OutputInstanceID |
| OperationID | 语法 NodeID、操作种类、源内子操作位置 |
| IntrinsicID / IntrinsicSpecificID / IntrinsicDummyID | 标准 edition + 封闭 catalog 中的 generic/specific/formal ordinal；不以源拼写、别名或发射名为身份 |
| IntrinsicRuntimeID / IntrinsicExpansionID / IntrinsicDefaultActionID / IntrinsicSelectorID | 版本化 intrinsic lowering catalog 中的 runtime routine、typed expansion、标准缺省动作及 selector 规则；不保存 C++ 名称或任意脚本 |
| IntrinsicResultRuleID / IntrinsicArgumentRuleID / IntrinsicOutputRuleID | 版本化 intrinsic catalog 中封闭的结果/实参/输出规则 tag；lookup 返回 frozen typed rule，不是字符串命令或 callback |
| IntrinsicCatalogVersion / IntrinsicEvaluationRuleID | compiler intrinsic catalog 内容版本及其中的 per-intrinsic 求值规则 tag；与标准 edition 一起锁定 |
| IntrinsicConversionID / CppIntrinsicPrimitiveID | 封闭转换 catalog 项及 CppIR primitive variant tag；不承载 lowering 脚本 |
| IntrinsicOperandID / IntrinsicEvaluationEventID | OperationID、源 actual NodeID 和对应的封闭 payload/event kind；不依赖 Python 对象地址或列表遍历序号 |
| HiddenSlotID | ProcedurePlanID、dummy EntityID、hidden slot kind 与该 dummy 下的 slot ordinal |
| CppRuntimeRoutineID | CppIR runtime symbol catalog 的版本化 routine identity；C++ 字符串只由 emitter 的闭合投影表产生 |
| StandardClauseID | Fortran edition 与该版标准中的条款位置 |
| IntrinsicKeywordLexeme | Catalog 中 dummy keyword 的源拼写匹配元数据，不是实体 identity |
| SourceLabelID | caller ScopeID、定义该 label 的语句 NodeID、该 scope 内的源 label number；label number 是局部拼写组成，不可单独作 identity |
| ExternalTargetID | 结构键见 §6.1 的 `ExternalTargetIdentity` tagged cases |
| FallbackSlotBudgetID | ExternalTargetID、source guard、`FallbackBudgetKind`；不使用裸过程名或输出符号名 |
| TypeID / StorageID | 定义实体/建立声明和必要结构参数；不含 C++ 拼写 |
| PlanID | OperationID 或过程实体 ID、计划种类 |
| CallPlanID | OperationID、target identity 与 target guard；同一次 defined operation 的 ABI 细节用此结构键唯一关联 |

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

### 4.2 解析算法

token DAG 的边是普通顺序、guarded arm 和 endif 合流。parser 工作项键为 `(continuation, token_position, open_construct_stack)`，guard 作为工作项值；不得把所有已见独立条件塞进键而复制后续全程序。

1. 对当前语法实际遇到的分叉建立局部 continuation；每臂使用同一已有 Fortran production 解析。
2. 相同位置、continuation 和栈可合流，guard 求 OR，保留带来源的语法替代。
3. 完整 declaration/statement/unit 完成后立即共享后继 continuation。共同前后缀共享，不复制无关 unit。
4. 无法在当前 production 合流时提升到最小完整祖先；包括 header、dummy 列表、表达式、成员、END/CONTAINS 边界。
5. 语法错误保留在其域。合法但 production/宏输入尚未支持标 Unsupported；不得归为无效 Fortran 以绕过实现。

AST→HIR 是唯一读取原 dict AST 的位置。SourceProgram 中区分有序 specification、execution、contained units、source directive/event；声明不通过执行 body 的偶然位置推断归属。AST 按既有 purge 边界销毁。

SourceProgram 有封闭的 child-field registry：每个现存节点类的结构字段、引用字段、scope 字段和条件容器均登记。registry 与 dataclass 字段集有静态一致性检查；新增节点未登记立即失败。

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
| BoundReference | ReferenceID、源域、GuardedValue[EntityID]、关联路径、AccessPlanID、结果/对象类型 |
| AccessPlan | 变量/array/section/substring/member/procedure 分类、组件 ID 路径、rank、bounds、descriptor、可写目标/别名 |
| ProcedurePlan | 过程身份、owner/ENTRY、固定 ABI target、dummy source names/顺序、guarded formal slots、result type/shape、hidden slots、入口恢复 |
| CallPlan | target/ProcedurePlanID、written actual→dummy、每个实际槽及转换、passed-object 有无/位置、hidden/result type/shape、native/pointer/dispatch 类别 |
| OperationPlanIndex | 每个源操作 OperationID 恰有一个顶层 variant：`IntrinsicCallPlan | ProcedureCallOperation | IntrinsicOperatorPlan | DefinedOperatorPlan | IntrinsicAssignmentPlan | DefinedAssignmentPlan`；由 OperationID 唯一查找 |
| CallPlanStore | 独立的 `CallPlanID → CallPlan` 只读索引；仅保存过程调用的 target/ABI/dummy-slot 事实 |
| TypeLayout | TypeID、guard、parent alternatives、成员身份/源顺序/Type/Shape、bindings/generics/finals、size/alignment 状态 |
| StoragePlan | owner、storage identity、生命周期、SAVE/DATA/BLOCK DATA、COMMON/EQUIV offset/alignment/别名、初始化动作 |
| LifecyclePlan | 创建/入口/赋值/退出/RETURN/DEALLOCATE 的动作、对象路径、rank/循环、已定 final 调用及默认初始化 |
| IOPlan / ControlPlan | FORMAT/label/NAMELIST 实体、I/O 方向与列表元素表示；construct/control binding。运算符和赋值由 OperationPlan 所有，不属于 I/O/control |
| NamePlan | 实体/存储/过程的实际 C++ 域、固定 ABI 名或分配名、source guard、可见性 |
| ExportPlan | 模块导出、原型、definition、header/源依赖、支持头及源事件切片 |

Bound node 含 `NodeID`、结构化语法、源 guard 和对应记录 ID。不同 kind 有封闭 payload 类型；不通过一个任意 dict/Any 将活语义对象带入后端。每个必须查询语义的节点都必须有非空关联，纯语法节点有明确的无需计划分类。

所有计划记录输入 EntityID/TypeID/PlanID 依赖。封存校验 ID 存在、归属正确、覆盖域正确、没有 Pending/旧结果；同一次 CompilationID 下引用均有效。不能只校验声明了的 dependencies 存在，而漏检 detail 中实际引用但未登记的目标。

记录的核心组合关系固定如下，均为 tagged/frozen value；方括号表示 ID 引用，不表示延迟名称查询：

```text
BoundExpr = (NodeID, source_guard, value_type: GuardedValue[TypeID],
             object_type: GuardedValue[TypeID], value_category, AccessPlanID|OperationID)
FormalSlot = DataDummyFormal | ProcedureDummyFormal | AlternateReturnFormal
DataDummyFormal = (dummy_entity, source_position, representation, intent,
                   optional, value_mode, presence_rule, entry_restore)
ProcedureDummyFormal = (dummy_entity, source_position, procedure_interface,
                        optional, value_mode, presence_rule, entry_restore)
AlternateReturnFormal = (dummy_entity, source_position,
                         alternate_return_index: PositiveOrdinal)
ProcedurePlan = (procedure_entity, guard, tuple[GuardedValue[FormalSlot]],
                 result_protocol: ResultProtocol|NoResult, hidden_bundles,
                 fixed_abi_target: FixedABITarget, dependencies)
ResultProtocolCore = (kind, entity, type: GuardedValue[TypeExpr], hidden_slots)
ResultProtocol = (core: ResultProtocolCore,
                  shape: GuardedValue[ShapeState])
CallPlanTargetIdentity = InternalProcedureIdentity(EntityID)
                          | ExternalProcedureIdentity(ExternalTargetID)
CallPlanTarget = InternalProcedureTarget(ProcedurePlanID)
               | ExternalProcedureTarget(ExternalContract)
CallPlan = (id: CallPlanID, operation_id: OperationID,
            target_case_guard: GuardID, target_identity: CallPlanTargetIdentity,
            target: CallPlanTarget,
            slots: tuple[GuardedValue[CallArgumentSlot]],
            passed_object: GuardedValue[PassedObject|NoPassedObject],
            hidden_bundles, result: CallResultProtocol,
            continuation: CallContinuation, dependencies)
ProcedureCallOperation = (operation_id: OperationID, source_node: NodeID,
                          source_guard: GuardID,
                          call_plan_ids: tuple[GuardedValue[CallPlanID]],
                          dependencies)
OperationPlanIndex = tuple[OperationPlan]  # unique by operation_id
CallPlanStore = tuple[CallPlan]  # unique by CallPlanID
BoundProgram.operation(OperationID) -> OperationPlan
BoundProgram.call_plan(CallPlanID) -> CallPlan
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
ArgumentPlan = (representation, adaptation_steps, prefix_actions,
                expression_access, suffix_copyback, temporary_lifetime)
PassedObject = (call_argument_slot_position: CallSlotOrdinal,
                object_access_id, dummy_position)
LifecycleAction = (SyntheticSiteID, event, object_access_path, rank_loop,
                   GuardedValue[CallPlanID|DefaultInitAction|NoAction])
OperationPlan = IntrinsicCallPlan | ProcedureCallOperation
              | IntrinsicOperatorPlan | DefinedOperatorPlan
              | IntrinsicAssignmentPlan | DefinedAssignmentPlan
BoundOperationOperand = (source_node: NodeID,
                         source_reference: ReferenceID|NoReference,
                         access: GuardedValue[AccessPlanID|NoAccessPlan],
                         type: GuardedValue[TypeExpr],
                         shape: GuardedValue[ShapeState],
                         source_position: PositiveOrdinal)
BoundOperationResult = (type: TypeExpr, shape: ShapeState)
IntrinsicOperatorKind = UnaryPlus|UnaryMinus|Add|Subtract|Multiply|Divide|Power
                      | Concatenate|Equal|NotEqual|Less|LessEqual|Greater|GreaterEqual
                      | LogicalNot|LogicalAnd|LogicalOr|LogicalEquivalence
                      | LogicalNonEquivalence
IntrinsicOperatorPlan = (operation_id: OperationID, source_node: NodeID,
                         source_guard: GuardID,
                         operator: GuardedValue[IntrinsicOperatorKind],
                         operands: tuple[BoundOperationOperand],
                         result: GuardedValue[BoundOperationResult],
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
                         call_plan_ids: tuple[GuardedValue[CallPlanID]],
                         assignment_binding: GuardedValue[ReferenceID],
                         target_binding: OperatorOperandBinding,
                         value_binding: OperatorOperandBinding,
                         dependencies: tuple[NodeID|ReferenceID|EntityID|TypeID|PlanID|GuardID])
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
IntrinsicProcedureTarget = ProcedurePlanID | IntrinsicID | ExternalContract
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

`OperationPlanIndex` 与 `CallPlanStore` 是两个独立的 frozen ID 索引。每个源操作 OperationID 在 OperationPlanIndex 中恰有一个顶层 source-operation variant；`CallPlan` 不属于这个 union，而由 `CallPlanStore` 按 CallPlanID 单独查找。`ProcedureCallOperation` 表示普通 procedure call 并引用其一个或多个 guard-disjoint CallPlanID；`DefinedOperatorPlan`/`DefinedAssignmentPlan` 也是唯一顶层操作记录，按 guard 引用其 ABI `CallPlanID` cases。`IntrinsicCallPlan` 表示 intrinsic function；`IntrinsicOperatorPlan`/`IntrinsicAssignmentPlan` 冻结 intrinsic 运算与赋值的 operands、访问、结果或转换。defined variants 冻结 source operation、绑定 reference 与 operand-to-dummy position。`CallPlan` 只表达 Fortran procedure ABI 调用：内部/用户过程通过 `ProcedurePlanID`，external/native target 通过 `ExternalContract`。每个 CallPlanID 的结构键为 `(OperationID,target_case_guard,target_identity)`，在 CallPlanStore 中唯一；其 owner OperationID 必须与唯一引用它的顶层 operation 一致，target case guard 必须包含于该 operation guard；每个 CallPlanID 都必须被且仅被一个顶层 operation 引用，CallPlanStore 不得有悬空或孤立记录。ID 的三个组成部分必须与 CallPlan 记录本身逐项一致。defined wrapper 的 source operand 顺序、call slot、dummy EntityID/position 与 CallPlanStore 对应记录的 guarded slots 双向一致。一个 OperationID 恰有一个顶层 plan；每个 CallPlanID 唯一且不得有悬空/越权 owner。`IntrinsicCallPlan` 不伪造 `ProcedurePlanID`、`ExternalContract` 或 ABI dummy signature。纯访问仍由 `AccessPlan` 表达，由 `BoundExpr` 引用，不是一次调用 operation。当前 intrinsic/operator/assignment variants 的规则细化和 handlers 尚未全部完成；无已闭合规则的 case 必须 Unsupported 并阻止 seal，不能据此声称该语义家族已交付。

`BoundIntrinsicIdentity` 的 `ReferenceID` 指向已封存的绑定引用，`IntrinsicID` 是该引用解析得到的标准 intrinsic catalog identity。对于 `USE` rename，AssociationClosurePass 在 reference inventory 中保留本地源词法位置与目标 intrinsic identity 的关联；OperationPlanPass 只消费这个已绑定结果，不能再用本地拼写或已改写拼写调用 rename resolver（F2018 §15.5.5.2 的 intrinsic-name resolution 及 §15.5.2.1 的 dummy keyword association 都依赖已绑定名称/接口）。若 reference 指向用户/模块 procedure，则建立顶层 `ProcedureCallOperation` 并在 `CallPlanStore` 建立其 ABI `CallPlan`，不能建立 `IntrinsicCallPlan`。一个 conditional reference 可有多个互斥的 intrinsic identity case；无法证明其完整、互斥绑定时以 missing/conflict/unknown 留域，seal 失败。

`IntrinsicCatalog` 是随 compiler version 和所支持的 Fortran edition 固定的 immutable tuple；它是 semantic solver 唯一读取的 intrinsic metadata owner。`IntrinsicCatalogVersion=(compiler semantic-schema revision, intrinsic-data revision, FortranEdition)`。所有 catalog ID 的完整结构键都含其 catalog version 与封闭 ordinal/tag：`IntrinsicID=(edition, generic intrinsic ordinal)`，`IntrinsicSpecificID=(IntrinsicID, specific ordinal)`，`IntrinsicDummyID=(IntrinsicID|IntrinsicSpecificID, formal ordinal)`，`IntrinsicSelectorID=(IntrinsicID, IntrinsicDummyID, selector ordinal)`，`IntrinsicDefaultActionID=(IntrinsicCatalogVersion, IntrinsicID, IntrinsicDummyID, default-action tag)`，`IntrinsicConversionID=(IntrinsicCatalogVersion, conversion tag)`；runtime/expansion/result/argument/evaluation/output/CppIR-primitive ID 分别是对应版本 catalog 中的闭合 variant tag。`IntrinsicOperandID` 与 `IntrinsicEvaluationEventID` 使用前述 OperationID/NodeID 结构键。`IntrinsicID` lookup 必须恰好命中一个 `IntrinsicCatalogEntry`；每项 specific/dummy/selector schema 和 argument/result/evaluation/output rule ID 均是 entry 的字段。每个 default/conversion ID 必须恰好解析到同一 catalog version 的 `IntrinsicDefaultSpec`/`IntrinsicConversionSpec`，每个 `IntrinsicOutputRuleID` 必须恰好命中一个含 fixed/variadic input signature 与 result-assembly kind 的 `IntrinsicOutputSignatureSpec`。runtime-name projection tuple 对 `(IntrinsicRuntimeID, FixedABITarget, result TypeExpr)` 也必须唯一命中一个 `CppRuntimeRoutineID`。rule ID 是封闭 tag，分派到同版本源码内 exhaustively matched 的 typed rule implementation，不可引用运行时注册表、反射 callback、任意 dict 或字符串脚本；rule implementation 只消费 catalog entry 与 typed semantic inputs，并返回本节的 typed payload。所有 catalog/payload record 是 frozen、slots、tuple-backed；静态检查要求每个 variant tag 恰有且仅有一个 record/handler，所有引用 ID 都同版本闭合。`IntrinsicKeywordLexeme` 只作为 catalog 中将 SourceProgram keyword token 匹配到 dummy ID 的语法元数据，绝不作 identity。Catalog 缺项、重复 ID、悬空 rule/default/conversion/output-signature/runtime-name-projection ID、无效 dummy/selector、或 rule handler 未实现时，相关 case 为 Unsupported/unknown 并阻止 seal。

有效 keyword 由 SourceProgram 的 keyword token 对应到 `IntrinsicDummyID`；source spelling 继续只留在语法树/SourceProgram，不作实体 key。`IntrinsicSpecificSelection` 中 `GenericIntrinsic` 仅表示 catalog 证明当前 generic contract 本身已足以确定实参规则、result TypeExpr/ShapeState 与 output action；只要 generic 的语义、结果或 runtime/output 选择依赖具体 specific，就必须发布 `SelectedIntrinsicSpecific(IntrinsicSpecificID)`，不得把待选状态伪装成 generic case。不能证明上述完整性就保留 unknown 并 seal 失败。`IntrinsicSelectorID` 只标识标准明确要求在 analysis 阶段解析、且不作为运行期 value operand 传递的 compile-time selector（当前 contract case 为 integer constant selector，如 KIND）；DIM、MASK、BACK、SHAPE、MOLD 等参与运行值或 result control 的 actual 仍是 `IntrinsicValueBinding`，不能因其影响结果类型/shape 而折成 selector。Catalog 若证明某 selector 实际需运行期传值，则它必须用 value-operand case 表达。`IntrinsicRuntimeID`、`IntrinsicExpansionID`、`IntrinsicDefaultActionID`、`IntrinsicConversionID`、`CppIntrinsicPrimitiveID` 与 `IntrinsicEvaluationRuleID` 分别指向版本化且封闭类型的 lowering/conversion/求值项；它们是稳定 typed ID，不是源码名称、C++ 拼写、脚本或 callback。`IntrinsicOperandID=(OperationID, actual NodeID)`；`IntrinsicEvaluationEventID=(OperationID, actual NodeID, event kind)`，同一 actual 不得由遍历顺序再次分配新身份。

每个实际参数恰有一个 `IntrinsicActualBinding`。`source_position` 是源实际序号；`written_keyword` 是 SourceProgram 中 keyword token 的 `NodeID` 或 `NoKeyword`，keyword binding 解析成 catalog `IntrinsicDummyID`，位置 binding 按对应 formal ordinal 解析。`IntrinsicValueBinding` 指向同一 `IntrinsicCallPlan.operands` tuple 中唯一的 `IntrinsicOperand`；该 tuple 是 operand record 的唯一权威存储，`IntrinsicOperandID` 是该计划内的确定性查找键，不能另建 sidecar。seal 需证明所有 value binding 的 operand ID 均在本 tuple 中恰出现一次、其 actual NodeID/dummy/guard 与 binding 一致，且不存在未引用的 operand record。`IntrinsicOperand.role` 是该 actual role 的唯一语义 owner；binding 不重复存 role，避免两个来源分歧。`IntrinsicSelectorBinding` 仅用于 catalog 标记为 compile-time-only 的 integer constant selector，保留实际 NodeID 和 GuardedValue[ConstExpr]，不会作为运行期 value operand 传给 helper。所有运行时 DIM/MASK/SHAPE 控制及 type/shape 控制 actual 都使用 `IntrinsicValueBinding` 与 `IntrinsicOperandRole`，operand 本身仍保留 TypeExpr/ShapeState/AccessPlan、presence 与运行期求值；若 intrinsic dummy 接收 procedure actual，则使用 `IntrinsicProcedureBinding` 和已绑定 `ReferenceID` 与 target。procedure target 每个 binding case 是一个确定的 ProcedurePlanID、IntrinsicID 或 ExternalContract；该普通字段完全受外层 `GuardedValue[IntrinsicActualBinding]` case 的 guard 约束。如果由条件化关联造成多种 target，则拆成互斥的 GuardedValue cases，而不留裸多目标集合。未支持的 actual 形态不得塞入字符串、None 或通用 value slot。每个源 actual 均有且仅有一个 binding，binding 中的 dummy 必须属于对应 intrinsic identity/specific，不能重复占用非重复 dummy。源码 omitted optional dummy 以 `IntrinsicOmission` 显式表示，并携带 catalog 规定的 default action；`IntrinsicDummySpec.cardinality` 必须与 omission 一致，`OptionalDummy` 必须给出有唯一 ID 的 action，而 `RequiredDummy` 不得有 omission action。省略 required dummy、无效 keyword、重复/不唯一 dummy 绑定、或无法求值的 selector 使相应域缺失/冲突并阻止 seal。

每个值 operand 的 `IntrinsicOperand` 锚定 actual NodeID，可选 source `ReferenceID` 必须用 `NoReference` 显式区分。其 guarded TypeExpr、ShapeState、AccessPlan、转换、optional presence 与 ArgumentPlan 是该 actual 自己的语义域；`implicit_inputs` 是独立的 `GuardedValue[IntrinsicImplicitInput]` tuple，显式关联随声明/ABI 臂变化的 hidden CHARACTER length、descriptor 与 presence 来源；不能以无条件 tuple 假设所有声明臂相同。`ContainingProcedureHiddenCharacterLength` 指向 intrinsic 表达式所在的 containing procedure 的 formal hidden slot（不是 intrinsic 的调用 target）：其 `owner_procedure_id` 必须由 source ScopeID 找到，且该 ProcedurePlan 的 dummy EntityID/hidden bundle 必须包含相同 HiddenSlotID；非 procedure scope 或无此槽时不得构造该 input。不得只保存 lowered CppIR type 或 expression text。通过 optional dummy 传入的 actual，其潜在 absence 由 `MayBeAbsent` 和 intrinsic catalog 的 absent action 表达；其求值 event 以 `IfPresent(optional_dummy)` 限定，而 output 需要该槽时用 `OptionalOperandInput` 将 present projection 与 absent action 一并冻结。源代码中省略 optional dummy 则用 `IntrinsicOmission` 与静态 `OmittedDefaultInput` 表达，两种情形不可混淆。类型/shape/guard/转换依赖不相关的 actual 不得被展开成交叉乘积；仅在结果、selected specific 或输出 action 确实依赖多个 actual 时对这些依赖域求交并保留相关 variant。

`IntrinsicValueResult` 对每个已知域显式给出 Fortran `TypeExpr` 与 `ShapeState`；intrinsic function 的结果不是 procedure ABI `ResultProtocol`，也不通过 `NoResult`/`NoShape` 混淆。TypeExpr 是 Fortran 结果类别/kind 的唯一语义事实。固定 ABI 默认宽度参与 semantic solving 时必须形成该 TypeExpr/ConstExpr 的具名、guarded 结果；后端不能用 `ctx.int_width`/`ctx.real_width` 临时替代或改变结果 kind。`IntrinsicOutputAction` 的 runtime/expansion/CppIR-primitive case 都携带 `IntrinsicEmissionPayload`：有序 `arguments` 明确列出每个输出实参的 operand projection/selector constant/procedure/default 来源；compile-time selector 可依 output signature 作为 C++ literal 参数，也可只进入 `metadata_inputs`，两种均来自同一个已绑定 SelectorID/ConstExpr，不是运行期表达式求值。operand 的 type/shape metadata 通过 `metadata_inputs` 引用 IntrinsicOperandID，不冒充运行时实参，也不丢弃该 operand 的必要求值。runtime call 的物理参数顺序是 tuple 顺序，必须与同一 `IntrinsicOutputRuleID` 唯一对应的 `IntrinsicOutputSignatureSpec.signature` 的 1-based position 和 input kind 逐槽一致；variadic tail 也须满足已冻结的 minimum count。expansion/primitive 同样按照其 closed signature 顺序消费 inputs。每个 selector constant 参数必须由 `SelectorConstantArgument` 指回唯一源实际/SelectorID；optional dummy 运行时可缺席的槽必须用带 EntityID/action 的 `OptionalOperandInput`，不能将静态 omitted optional 与运行时 absent 混同；每个 character buffer/hidden length/descriptor/presence slot 必须由 `OperandInput` 中的显式 projection 指向该 operand 的 `ArgumentPlan`/`implicit_inputs`，不由 lowering 临场拆分。`result_assembly` 只选择 CppIR 形态（direct/cast/array/elemental-array），不重复保存结果 TypeExpr/ShapeState；其 kind 与唯一 `IntrinsicValueResult` 一致，必要的类型或 shape 从该 record 读取。该 payload 由 OperationPlanPass 从已绑定 actual/dummy/operand/result facts 完整生成；不能留给 lowering 再重排、补 optional 默认或选择临时结果策略。`FoldedIntrinsicEmission` 与 `ForwardedIntrinsicEmission` 也携带其完整 typed value/operand ID。`BoundLoweringPass` 仅可将 `IntrinsicRuntimeID`、已封存 result TypeExpr 和 `FixedABITarget` 纯投影为 `CppRuntimeRoutineID`；固定 ABI 宽度只影响 runtime C++ 名称映射，不改变 Fortran 结果类型、argument role/顺序/个数或 conversion。缺少 runtime projection 时 bound validation 失败。其它 output action 同样是已定的；lowering 不再根据 intrinsic 名称、参数数目、HIR cpp_type 或 global symbol 查表。

`IntrinsicEvaluationPlan` 的 event 必须一一对应每个 actual 的语言规定求值/绑定动作；value、runtime-control、type-control、shape-control operands 在其 presence condition 满足时按 typed rule exactly once；optional dummy 缺席时实际表达式不求值，改用已计划 absent action。compile-time-only selector 的 constant resolution 是分析事件而非运行期 actual value，procedure designator 的关联不执行目标过程。Fortran F2018 §15.5.3 规定 function reference 的所有 actual argument expressions 在 argument association/函数执行前求值；该条款不规定这些 actual 间的一般从左到右次序。因此 `required_before` 只记语言/表达式依赖确实要求的先后，`selected_runtime_order` 是实现选择且满足约束的稳定拓扑序；lowering 以临时量明确该序，不能依赖 C++ 参数表达式的偶然求值次序。对具体 intrinsic 的 selector/inquiry actual 是否需要 runtime evaluation，catalog `evaluation_rule` 必须给出确定规则；规则未知或无法证明时留为 unknown 并 seal 失败，不能统一假定评估或省略。所有 runtime events 完成后才执行 result/output action。

Seal 对每个 `IntrinsicCallPlan` 检查：operation/source NodeID 与源 call 一致；intrinsic reference 身份已唯一解析且未二次解析；每个实际/selector/procedure actual 与 SourceProgram 语法一一对应；dummy association、specific selection、optional/default、operand role/type/shape/access/conversion/presence、result type/shape、evaluation schedule、output action 的 guarded domains 完整覆盖其各自依赖域；runtime optional-presence condition 与 `MayBeAbsent` dummy identity/action 必须一致；`IntrinsicCallPlan.operands` 内所有 ID 唯一且与 bindings 双向无孤儿；output payload arguments 仅引用该计划中已绑定的 operand/selector/procedure/default，顺序与 output rule 一致且没有 lowering 时补槽；每个被引用 operand/implicit input 的 guarded domain 覆盖其 output-action case guard，若不同域需要不同 projection/output signature 则拆成互斥的 GuardedValue action cases；result assembly 的类型/shape 与 `IntrinsicValueResult` 一致；dependencies 与细节中引用的 NodeID/ReferenceID/EntityID/TypeID/PlanID/GuardID/catalog ID 精确一致且同 CompilationID；选定求值序列满足依赖并保持 exactly-once；每个结果与输出 variant 在相同 guard 上一致。缺项、冲突、互相矛盾的 guard、未知 catalog 语义或不支持的 intrinsic case 都不能降级为普通 CallPlan 或旧 lowering 回退。

封存后，BoundLoweringPass 先通过 OperationID 取得唯一 `OperationPlan`；intrinsic 按 `IntrinsicCallPlan` 构建 CppIR，普通/defined procedure operation 再以其 `CallPlanID` 从 `CallPlanStore` 取得 ABI slot 事实后发射。不得再读 `HirFunctionCall.name/keyword_args/cpp_type`、`raw_args`、`ctx.global_symbols`、external-module sidecar 或 intrinsic helper 的旧配置表来决定语义。纯 C++ runtime-name 投影只消费 typed runtime ID、result TypeExpr 与 FixedABITarget；源名仅可用于诊断/SourceSpan。CallPlan/ExternalContract 路径继续专门消费 procedure call target、dummy interface 与 opaque ABI contract，不承接 intrinsic 函数语义。

`ExternalContract` 记录原有未定义接口策略或固定原生接口，不是空 ProcedurePlanID 后允许重新推断；它必须显式携带 `result: ResultProtocol|NoResult`，结果类型、shape、hidden slots 与固定接口事实一致。隐藏 bundle 中的槽顺序、长度/descriptor 来源、存在域必须完整。`adaptation_steps` 为 ABI 层定义的枚举动作，不是供 lowering 任意解释的字符串脚本；copy-in/out、optional 转发和 descriptor 对象类别均在计划中决定。

`LinkageDomain` 是封闭值：`FortranExternalLinkage`、`BindCLinkage(bind_c_label: GuardedValue[ConstExpr])`、`NativeModuleLinkage(module_entity: EntityID)`。`ExternalTargetAnchor=ExternalDeclarationAnchor(DeclarationID)|TargetReferenceAnchor(ReferenceID)`。`ExternalTargetIdentity = ResolvedExternalProcedure(EntityID) | BindCExternal(DeclarationID, LinkageDomain) | ScopedExternalSymbol(FileID, ScopeID, ExternalTargetAnchor, LinkageDomain)`，且 `ExternalTargetID=(CompilationID, LinkageDomain, ExternalTargetIdentity)`。最后一种只在关联闭包已证明这些站点指向同一外部链接实体时共享；若两个候选不能唯一判同一 target，必须保留不同 identity/guard 或在 seal 前报冲突，不按同名合并。`FixedABITarget=(CompilationID, LinkageDomain, calling_convention: FortranProcedureABI|BindCABI, return_convention: VoidSubroutine|AlternateReturnIndex|ValueResult|HiddenResultSlot)`；这些 tag 和其 guard 在 ABI configuration 中固定。`FortranProcedureABI` 的 `AlternateReturnIndex` 返还一个整数分支 index；它不同于 `ValueResult` 和 `HiddenResultSlot`，且只适用于带 AlternateReturnFormal 的 subroutine。`NonNegativeSlotCount` 是满足 `n >= 0` 的整数值；`PositiveOrdinal` 是满足 `n >= 1` 的整数值。`FallbackBudgetKind=NoKnownFormalsOpaqueABI|KnownFormalsOpaqueABI`。

`ExternalContract.argument_contract` 将“是否有可用 dummy 接口事实”与“C++ 外部原型如何发射”分开记录。接口事实是 `KnownExternalFormals(tuple[GuardedValue[FormalSlot]])` 或 `NoKnownExternalFormals`；发射协议是 `TypedExternalPrototype` 或 `AllVoidPointerFallback`。因此 native module procedure 可以同时保留完整 known formals，却使用 all-`void*` 的外部 prototype；不能把它误建模为无接口过程。`AllVoidPointerFallback` 记录 `ExternalTargetID`、固定 ABI target、`FallbackSlotBudgetID`、预算与 dependencies，不以裸名称作为聚合身份。`FallbackSlotBudget` 是 frozen typed record：`(id, external_target_id, guard, maxima: GuardedValue[FallbackSlotMaxima], observations, coverage_evidence, dependencies)`；`FallbackSlotMaxima=(max_total_slots: NonNegativeSlotCount, max_visible_slots: NonNegativeSlotCount, max_hidden_length_slots: NonNegativeSlotCount)`，`FallbackBudgetObservation=(CallPlanID, call_guard, visible_count, hidden_count, physical_total)`。每个最大值都由同一 target/guard 下的 call observations 归约并保留覆盖证据；总数不得由另两个最大值相加推导。预算必须覆盖每个站点的 visible actuals、passed-object（若有）及尾随 hidden bundle，且每个调用 guard 的 arity 都可由该预算验证。无 known formal 的隐式接口原型和调用均使用 `max_total_slots`。已知 formal 时，令 `n_visible_decl`/`n_hidden_decl` 为 formal 中声明的可见/隐藏槽数，sealed prototype 与每个调用点必须使用同一物理总槽数 `max(n_visible_decl,max_visible_slots) + max(n_hidden_decl,max_hidden_length_slots)`；callee definition padding 与外部原型发射共享此公式。source guard/target identity 不同的站点不得合并预算。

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
BoundProgram.reference(ReferenceID) -> BoundReference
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

所有 ABI 规则保留在 `src/abi/` 和 `src/type_mapping.py`。分析阶段调用经显式类型/属性输入重构的 classifier，产出不可变 ABI spec；禁止在 semantic 或 lowering 再写一套 VALUE/descriptor/hidden-length 规则。`OperationPlanPass` 是 actual-to-dummy/opaque-slot 绑定和调用点 arity budget 的唯一 producer；它消费 `SemanticSolvePass` 发布的 `ProcedurePlan` formal/hidden slots、`ExternalContract` 接口事实、typed source actuals 及 ABI classifier 结果。`BoundLoweringPass` 和 `ForwardDeclPass` 只读封存的 `CallPlan`/`ProcedurePlan`/`ExternalContract`：后者据 ExternalContract 已冻结的 budget 产生外部原型，前者按同一预算排 visible、hidden 和显式 padding slots。旧 `CallArgCountPass`/`collect_call_arg_counts` 对 `HirCallArg` 重新计数、裸/qualified name maxima、`ctx.call_arg_*` sidecars 及各 lowering helper 的跨站点补槽必须删除。封存前须证明本次 CompilationID 下目标 call-site inventory 完整；缺失、冲突或无法解析 target 的预算留在 `GuardedValue` 的非-known coverage，seal 失败而不采用默认槽数。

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

## 8. 类型、存储、命名及语言容器

TypeLayout 的 subject 是 TypeID；parent、component、binding owner 都使用稳定身份。条件 parent 链按 `(TypeID, restricted guard)` 遍历，跨层 guard 取交；不能用 source_name、emitted name 或 last-wins 去重，也不能用 `g or inherited_g` 替代条件相交。

parent alternatives 的依赖也必须入 TypeLayout.dependencies；查找绑定、构造、默认初始化和 final 选择必须消费同一父链结果。某个消费者新增递归不等于所有父链消费者已经迁移。visited 保留实际类型身份和域；同 owner、同拼写的两个条件类型也不能互相去重。

默认初始化和 final 选择由 LifecyclePlan 给出。某臂有默认初始化不能无条件触发其它臂；UNKNOWN 大小不是零。对对象/成员/父对象的 descriptor、rank 和 final 过程已联合确定。

COMMON/EQUIVALENCE/DATA/SAVE/BLOCK DATA 的布局及别名由同一个 StoragePlan 供定义、声明、引用和初始化消费。guard 随真实依赖传播；offset/alignment 与固定 ABI 目标一致。一次性别名绑定引用原存储，行为验证必须写入后检查目标。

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
| 9 | OperationPlanPass / operation_plan.py | solved_program、reference_inventory、abi_target | operation_plan_index、call_plan_store、planned_program |
| 10 | StorageLifecyclePlanPass / storage_lifecycle_plan.py | planned_program | storage_lifecycle_ready |
| 11 | NameExportPlanPass / name_export_plan.py | planned_program、storage_lifecycle_ready、abi_target | export_ready |
| 12 | SemanticSealPass / semantic_seal.py | planned_program、export_ready | bound_program |
| 13 | BoundValidationPass / bound_validation.py | bound_program | bound_validated |
| 14 | BoundLoweringPass / bound_lowering.py | bound_program、bound_validated、abi_target | cpp_program |
| 15+ | 纯 CppIR validation/变换与 EmitPass | cpp_program、固定输出选项 | cpp_program / emitted |

表中的 ready 字段是成功阶段 token，验证其输入身份后才产生；设置 bool=True 不能代替实际检查。metadata 必须另外列出所有实际 ctx 读取和原地修改，例如 collect pass 对 semantic_builder 的写也算 produces。纯函数细分 family handler，不增加绕过主链的 pipeline factory。

SemanticSolvePass 的 family handlers 为 declarations/constants/types/layout/signatures，拥有规范 property 并按依赖/SCC 调度。OperationPlanPass 唯一生产 `OperationPlanIndex` 与 `CallPlanStore`：普通过程调用发布 `ProcedureCallOperation` 并将 ABI 记录单独存入 CallPlanStore；defined wrappers 作为各自 OperationPlan variant 引用 CallPlanID；intrinsic function/operator/assignment 发布相应 OperationPlan variant。SemanticSealPass 验证每个 OperationID 恰有一个顶层 plan、每个 CallPlanID 在 store 唯一、owner/guard/target 一致且无悬空引用。BoundLoweringPass 是这些 operation records 的唯一 CppIR consumer，只读已封存索引与所引用的 CallPlanStore 记录；尚无闭合 payload/handler 的 operator/assignment case 在实现中必须 Unsupported。Intrinsic runtime helper 名称投影是 CppIR 构造映射，不能回写或替代 Fortran type/shape。缺少任意 intrinsic catalog entry、rule handler 或 output signature 时 OperationPlanPass/Seal 失败，不存在 `CallPlan`、ExternalContract 或旧 lowering 的兜底。StorageLifecyclePlanPass 消费已定类型/过程，生成 Storage/Lifecycle 及其 synthetic plans，再完成 reference inventory。NameExportPlanPass 一次分配名称并建立产物依赖。SemanticSealPass 检查 source 与 synthetic 两类库存均完整；任何需要晚改上游类型/签名的情形都回到该分析家族修正，不向后移动冻结点。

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
