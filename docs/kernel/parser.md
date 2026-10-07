# ALForce 语法分析层（parser + AST 节点定义）逐行设计文档

> 目标读者：完全不了解本项目的 agent。
> 结论纪律：本文每条论断都以**代码本身**（类型定义、函数体、分支、常量表）为依据，并附
> `相对路径:行号`。凡 docstring/注释与代码不一致处，本文以代码为准，并显式标注
> 「注释云云，代码未证实」。凡无法从代码确定处标注 `待确认`。
> 本文只描述**语法分析层**（lexer 输出之后、HIR 之前）。涉及 lexer 内部算法时只点到边界为止。

---

## 0. 范围与边界

分析层位于整条流水线的第三步，负责把 Fortran 源文本变成一棵 AST，并序列化为 `parse.json`：

```
Fortran 文本
  → FortranLexer (src/lexer/lexer.py)          Token 列表
  → FortranParser (_ExprMixin + parser.py)     AST（@dataclass 对象 / 少量 dict）
  → ast_to_dict (src/steps/step3_parse.py)     JSON dict
  → parse.json
  → [HIR bridge] → [pass pipeline]
```

关键分层事实：

| 环节 | 代码位置 | 输入 | 输出 |
|---|---|---|---|
| 词法 | `src/lexer/lexer.py:104` `FortranLexer` | 源文本 + `free_format` 布尔 | `List[Token]` |
| 语法 | `src/parser/parser.py:100` `FortranParser`（+ `src/parser/_expr_mixin.py:66` `_ExprMixin`） | `List[Token]` + `source_file` + 可选 `diagnostics` | `List[ASTNode]`（AST dataclass 对象） |
| 序列化 | `src/steps/step3_parse.py:16` `ast_to_dict` | AST 对象 | JSON dict |
| 落盘 | `src/steps/step3_parse.py:208` | 整个批量结果 | `parse.json` |

- **续行、注释、固定/自由格式的换行处理全部在 lexer 完成**，不在 parser。
  `src/lexer/lexer.py:123`（自由格式分派）、`:133`（固定格式分派）、
  `:207` `_next_is_fixed_continuation`（固定格式第 6 列续行）、`:890` `tokenize()`
  是公开便捷入口。parser 只处理 **同一逻辑行内** 的 token。
- parser **从不读源文本**（`FortranParser.__init__` 只收 `tokens`，`src/parser/parser.py:107`），
  因此所有"空格不敏感"的重建都在 token 层完成（见 §7.2）。

---

## 1. 公共入口

### 1.1 `FortranParser` 类与构造签名

`src/parser/parser.py:100-121`：

```python
class FortranParser(_ExprMixin):
    def __init__(self, tokens: List[Token], source_file: str = "",
                 diagnostics: Optional['DiagnosticCollector'] = None) -> None:
        self.tokens = tokens
        self.pos = 0
        self.source_file = source_file
        self.errors: list = []          # 非致命、错误恢复中记录的解析错误
        self.diagnostics = diagnostics  # 为 None 时惰性 new DiagnosticCollector()
        self._param_values: Dict[str, int] = {}   # PARAMETER 折叠值 name.lower() -> int
        self._namelist_groups: set = set()        # NAMELIST 组名 name.lower()
```

要点：

1. `FortranParser` 通过多继承混入 `_ExprMixin`（`src/parser/parser.py:100`），
   表达式解析（Pratt）全部来自 `src/parser/_expr_mixin.py`。
2. 构造参数是 **token 列表**，不是文本、不是文件名。`source_file` 仅用于回填
   `ASTNode.source_file` 与诊断位置。
3. `_param_values` 是 parser 内部的**编译期常量折叠表**：`PARAMETER` 语句
   （`src/parser/parser.py:3374`）与声明属性 `PARAMETER`（`:2932`）写入它，
   用于解析 `CHARACTER*(N)`、`REAL(WP)`、`0._wp` 等依赖命名常量的写法。
4. `_namelist_groups` 用于区分 `WRITE(unit, groupname)` 的 F77 namelist 形式
   （`src/parser/parser.py:5676-5678`）。
5. `hasattr(self, '_pending_decls')` 是**动态属性**，只在多块 COMMON 出现后才存在
   （`src/parser/parser.py:3351-3353`）。`_reset_unit_state`（`:338`）在每单元边界重置它。

`_ExprHost`（`src/parser/_expr_mixin.py:24-63`）声明了 mixin 对宿主的契约
（`peek/advance/expect/match/_try_parse_implied_do/_make_member_array_ref/_param_values`），
仅用于类型检查，方法体 `raise NotImplementedError`，MRO 下永不执行
（`src/parser/_expr_mixin.py:24-63`）。

### 1.2 输入：`Token` 与 `TokenKind`

`src/lexer/lexer.py:38-47`：

```python
@dataclass
class Token:
    kind: TokenKind
    value: str
    line: int = 0
    col: int = 0
    source_file: str = ""
```

`TokenKind`（`src/lexer/lexer.py:18-35`）共 17 个取值（`auto()`，值 1..17，按声明序）：
`KEYWORD`, `IDENTIFIER`, `INTEGER_LIT`, `REAL_LIT`, `DOUBLE_LIT`, `COMPLEX_LIT`,
`STRING_LIT`, `HOLLERITH`, `HEX_LIT`, `OCTAL_LIT`, `BINARY_LIT`, `OPERATOR`,
`DELIMITER`, `LABEL`, `CPP_DIRECTIVE`, `EOL`, `EOF`。

parser 依赖的几条 token 层约定：

- **关键字集合** `FORTRAN_KEYWORDS`（`src/lexer/lexer.py:52-93`）决定一个词被 lex 成
  `KEYWORD` 还是 `IDENTIFIER`。parser 的 `_reassemble_spaced_keyword`（`:2106`）用同一个集合。
- 运算符（`+ - * / ** // .EQ. .AND. ...`）是 `OPERATOR`；分隔符（`( ) , : : % = >`）中的
  `:` `,` `(` `)` `%` 是 `DELIMITER`。注意 `=` 与 `>` 是 `OPERATOR`
  （见 `src/parser/parser.py:3013` 注释「Colon is tokenized as DELIMITER, not OPERATOR」）。
- 固定格式语句标号是 `LABEL`；自由格式前导整数是 `INTEGER_LIT`。parser 两条都接受
  （`:353`、`:628`、`:774`、`:1435`、`:2141`）。
- `CPP_DIRECTIVE` 承载整行 `#ifdef/#else/#endif`，被当作**语句级**标记
  （`src/parser/parser.py:2307-2310`，`src/ast_nodes.py:339-350`）。

### 1.3 `parse()` — 顶层循环

`src/parser/parser.py:553-591`。输入：token 流；输出：`List[ASTNode]`（顶层程序单元列表）。

算法（有序）：

1. 循环直到 `EOF`；先 `skip_eol()` 跳过 `EOL` 与 `;`（`:290-294`）。
2. **每个顶层单元开始重置单元态** `_reset_unit_state()`（`:562`），清空
   `_param_values` / `_namelist_groups` / `_pending_decls`。
3. 消费可选顶层标号 `_parse_top_level_label()`（`:351`）→ `stmt_label`。
4. 当前 token 非 `KEYWORD`：走 `parse_statement()`，成功则挂标号并
   包成**隐式程序** `_append_implied_program`（`:316`），否则 `advance()` 跳过。
5. `ELEMENTAL/PURE/RECURSIVE` 前缀 → `_parse_prefix_unit`（`:357`）。
6. 类型前缀函数头（`CHARACTER*4 FUNCTION`）→ `_parse_typed_function_header`（`:404`）。
7. 否则 `_parse_dispatch_keyword`（`:520`）；返回 `False`（顶层裸 `END`）则 break。

`_parse_dispatch_keyword`（`:520-551`）的分派：

| keyword | 动作 |
|---|---|
| `PROGRAM` / `SUBROUTINE` / `FUNCTION` / `MODULE` | `_parse_simple_unit_keyword`（`:435`） |
| `INTEGER`,`REAL`,`DOUBLE`,`DOUBLEPRECISION`,`COMPLEX`,`LOGICAL`,`CHARACTER`,`BYTE`,`DIMENSION`,`COMMON`,`PARAMETER`,`IMPLICIT`,`SAVE`,`EXTERNAL`,`INTRINSIC`,`DATA`,`EQUIVALENCE`,`POINTER` | 隐式程序内语句 `_parse_implied_stmt_keyword`（`:452`） |
| `BLOCK` | `_parse_block_keyword`（`:457`，区分 BLOCK DATA / BLOCK 构造 / 名字） |
| `TYPE` | `_parse_type_keyword`（`:472`，区分 `TYPE ::` 定义与 `TYPE(name) ::` 声明） |
| `END` | `_parse_end_keyword`（`:488`，区分 `END = expr` 赋值） |
| `CALL` | 隐式程序内语句 |
| 其它 | `parse_statement()`，None 则 `advance()` |

**隐式程序**：顶层出现非程序单元语句（赋值、声明、CALL…）时，从该语句起直到文件末尾
被包成一个 `Program(name="implied_program")`（`:333`）。这是容纳 F77 无 `PROGRAM` 头文件的关键机制。

### 1.4 异常与诊断

- `ParseError`（`src/parser/parser.py:93-97`）：携带可选 `Token`，消息尾部拼
  `at line L, col C: 'value'`。
- `expect()`（`:245-253`）在 kind 或 value 不匹配时 **先发诊断再抛 `ParseError`**。
- `_emit_parse_error`（`:264-268`）向 `DiagnosticCollector` 发 `Diagnostic.error("E010", ...)`，
  位置由 `_token_location`（`:255`）构造（`file=source_file, line, col`）。
- `_try_parse_unit`（`:593-610`）是**单元级错误隔离器**：捕获 `ParseError`，追加到
  `self.errors`，再发诊断，`skip_to_eol()`，返回 `None`。
- 部分路径**故意**抛 `ParseError` 让上层隔离（如 `parse_if` 缺 `(`：`:4947`、`:4958`；
  `_parse_select` 缺 `CASE`：`:4964-4967`；`parse_subroutine` 缺名字：`:922-923`）。

### 1.5 序列化与落盘（`parse.json`）

入口脚本 `src/steps/step3_parse.py`：

| 函数 | 行 | 职责 |
|---|---|---|
| `parse_file(file_text, source_file, free_format) -> dict` | `:87` | 单文件：lex → parse → dict |
| `_parse_file_worker(finfo) -> dict` | `:127` | 单文件 worker，可 pickle |
| `run_parse(work_dir, force, jobs) -> dict` | `:165` | 批量：并行解析全部文件，写 `parse.json` |
| `ast_to_dict(node)` | `:16` | AST → JSON dict 递归转换 |
| `_dataclass_to_dict(node)` | `:36` | dataclass 序列化 |
| `_plain_to_dict(node)` | `:72` | 普通 `__dict__` 对象序列化 |

`parse.json` 顶层结构（`src/steps/step3_parse.py:199-202`）：

```jsonc
{
  "step": "parse",
  "files": [ <每文件结果>, ... ]
}
```

每个 `<每文件结果>`（`src/steps/step3_parse.py:118-124` + `:158-161`）：

```jsonc
{
  "units": [ <AST dict>, ... ],
  "errors": [ "..." ],            // parser.errors，非致命
  "diagnostics": [ ... ],         // dc.to_json()
  "warnings": [],
  "status": "ok" | "error",
  "id": "...",                    // 由 _parse_file_worker 追加
  "source_path": "...",
  "flags": { ... }
}
```

`status` 判定（`src/steps/step3_parse.py:116`）：`units` 为空且 `errors` 非空 → `"error"`，否则 `"ok"`。
整个文件解析崩溃（顶层 `ParseError`）不终止批量：`units=[]`，记一条 error（`src/steps/step3_parse.py:102-107`）。

**落盘格式**：`write_json` 用 `json.dumps(data, ensure_ascii=False)` **无缩进**写出
（`src/pipeline_utils.py:68-79`），原因是 parse.json 可达数百 MB。

### 1.6 `__type__` 判别器的真实来源（重要勘误）

任务描述称 "NodeType 枚举…是 parse.json 的 `__type__` 判别器"。**代码事实与此不同**：

- `__type__` 是 **AST 类的类名字符串**，不是 NodeType 整数。
  证据：`src/steps/step3_parse.py:39`
  `result = {"__type__": node.__dict__.get("__type__", type(node).__name__)}`。
  例外：`PAUSE` 节点在 `__dict__["__type__"]` 里显式塞了字符串 `"PAUSE"`
  （`src/parser/parser.py:5489`），因此走该分支拿到 `"PAUSE"`。
- `node_type` 是**单独的字段**，值来自 `NodeType.value`（整数）：
  `src/steps/step3_parse.py:42-45`。
- 实测（`parse_file` 真实运行）：
  ```jsonc
  { "__type__": "Program", "node_type": 1, ... }
  { "__type__": "Declaration", "node_type": 6, ... }
  { "__type__": "VariableInfo" }          // VariableInfo 无 node_type 字段
  ```

因此下游消费方按 `__type__`（类名）分派，`node_type`（整数）是冗余的快照。
**这是本层最容易误判的一点。**

---

## 2. `NodeType` 枚举（全量，含整数值）

定义 `src/ast_nodes.py:13-70`。`Enum` + `auto()`，值按声明序 1..54。
下表「生产者」列给出**实际会把该值写进 `node_type` 的代码位置**（实测全量 grep 结果）：

| 整数值 | 名字 | 生产者（若有） |
|---:|---|---|
| 1 | `PROGRAM` | `Program.__post_init__` `src/ast_nodes.py:94` |
| 2 | `SUBROUTINE` | `Subroutine.__post_init__` `:112` |
| 3 | `FUNCTION` | `Function.__post_init__` `:130` |
| 4 | `BLOCK_DATA` | `BlockData.__post_init__` `:139` |
| 5 | `MODULE` | `Module.__post_init__` `:152` |
| 6 | `DECLARATION` | `ASTNode` 默认值 `:78`；`Declaration.__post_init__` `:316` |
| 7 | `ASSIGNMENT` | `Assignment.__post_init__` `:336`；`PointerAssignment.__post_init__` `:360`（复用） |
| 8 | `CALL` | `Call.__post_init__` `:378` |
| 9 | `IF_BLOCK` | `IfBlock.__post_init__` `:390` |
| 10 | `DO_LOOP` | `DoLoop.__post_init__` `:425`（**DO WHILE 也用它**） |
| 11 | `DO_WHILE` | **无生产者** |
| 12 | `GOTO` | `Goto.__post_init__` `:436`（**assigned GOTO 也用它**） |
| 13 | `COMPUTED_GOTO` | `ComputedGoto.__post_init__` `:445` |
| 14 | `ASSIGNED_GOTO` | **无生产者** |
| 15 | `ARITHMETIC_IF` | `ArithmeticIf.__post_init__` `:456` |
| 16 | `RETURN` | `Return.__post_init__` `:465` |
| 17 | `STOP` | `Stop.__post_init__` `:473` |
| 18 | `PAUSE` | `parse_pause` `src/parser/parser.py:5488` |
| 19 | `CONTINUE` | `_parse_continue_like` `src/parser/parser.py:2272`；`_parse_remaining_into_body` `:647` |
| 20 | `CYCLE` | `_parse_continue_like` `:2274` |
| 21 | `EXIT` | `_parse_continue_like` `:2276` |
| 22 | `WRITE` | `IoStatement.__post_init__` `src/ast_nodes.py:536`（**所有 I/O 都是它**） |
| 23 | `READ` | **无生产者** |
| 24 | `PRINT` | **无生产者** |
| 25 | `OPEN` | **无生产者** |
| 26 | `CLOSE` | **无生产者** |
| 27 | `REWIND` | **无生产者** |
| 28 | `BACKSPACE` | **无生产者** |
| 29 | `ENDFILE` | **无生产者** |
| 30 | `INQUIRE` | **无生产者** |
| 31 | `FORMAT` | `Format.__post_init__` `:549` |
| 32 | `DATA` | `DataStmt.__post_init__` `:562` |
| 33 | `ENTRY` | **无生产者**（ENTRY 解析成 `Subroutine`，`:3789`） |
| 34 | `WHERE` | `WhereConstruct.__post_init__` `:582` |
| 35 | `FORALL` | `ForallConstruct.__post_init__` `:592` |
| 36 | `SELECT_CASE` | `SelectCase.__post_init__` `:572` |
| 37 | `BLOCK_CONSTRUCT` | `BlockConstruct.__post_init__` `:408` |
| 38 | `ALLOCATE` | `Allocate.__post_init__` `:602` |
| 39 | `DEALLOCATE` | `Deallocate.__post_init__` `:616` |
| 40 | `NULLIFY` | `NullifyStmt.__post_init__` `:624` |
| 41 | `BINARY_OP` | `BinaryOp.__post_init__` `:671` |
| 42 | `UNARY_OP` | `UnaryOp.__post_init__` `:679` |
| 43 | `LITERAL` | `Literal.__post_init__` `:691`；`ArrayConstructor.__post_init__` `:634`（复用） |
| 44 | `IDENTIFIER` | `Identifier.__post_init__` `:699` |
| 45 | `ARRAY_REF` | `ArrayRef.__post_init__` `:708`；`SubstringRef.__post_init__` `:719`（复用）；`ImpliedDo.__post_init__` `:648`（复用） |
| 46 | `FUNCTION_CALL` | `FunctionCall.__post_init__` `:739` |
| 47 | `INTRINSIC_CALL` | **无生产者** |
| 48 | `STRING_CONCAT` | **无生产者** |
| 49 | `MEMBER_ACCESS` | `MemberAccess.__post_init__` `:729` |
| 50 | `TYPE_DECLARATION` | `TypeDeclaration.__post_init__` `:783` |
| 51 | `STRUCTURE_DECLARATION` | `StructureDeclaration.__post_init__` `:793` |
| 52 | `INTERFACE` | `InterfaceBlock.__post_init__` `:819` |
| 53 | `USE` | `UseStmt.__post_init__` `:659` |
| 54 | `CPP_DIRECTIVE` | `CppDirective.__post_init__` `:350` |

**实测无生产者的值**：`DO_WHILE(11)`、`ASSIGNED_GOTO(14)`、`READ(23)`、`PRINT(24)`、
`OPEN(25)`、`CLOSE(26)`、`REWIND(27)`、`BACKSPACE(28)`、`ENDFILE(29)`、`INQUIRE(30)`、
`ENTRY(33)`、`INTRINSIC_CALL(47)`、`STRING_CONCAT(48)`。

由此得到的**语义复用**（下游按 `__type__` 分派时必须知道）：

- **所有 I/O 节点** `node_type == 22 (WRITE)`，真实语句类型在 `io_type` 字段
  （`src/ast_nodes.py:478`）。`IoStatement.__post_init__` 的注释「default, overridden by io_type」
  （`src/ast_nodes.py:536`）**注释云云，代码未证实**：`parse_io`（`src/parser/parser.py:5515-5531`）
  从不改 `node_type`。实测 `OPEN`/`PRINT` 的 `node_type` 都是 22。
- **`DO WHILE`** 是 `DoLoop`，`node_type == 10`，靠 `is_do_while=True` 区分（`is_do_while` 实测为 `true`）。
- **assigned GOTO** 是 `Goto`，`node_type == 12`，靠 `is_assigned=True` 区分（`src/ast_nodes.py:431`）。
- **`SubstringRef`** 复用 `ARRAY_REF(45)`；**`ArrayConstructor`** 复用 `LITERAL(43)`；
  **`ImpliedDo`** 复用 `ARRAY_REF(45)`；**`PointerAssignment`** 复用 `ASSIGNMENT(7)`。
- **`PAUSE`** 走 `ASTNode` 默认的 `node_type`，构造后未改，实测 `__type__="PAUSE"`。

---

## 3. AST dataclass 逐字段

编号规则：`相对路径:行号`。字段一律给出 **名字 / 类型 / 默认值 / 含义 / 对应 Fortran 语法**。

### 3.0 基类 `ASTNode`

`src/ast_nodes.py:75-83`：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `node_type` | `NodeType` | `NodeType.DECLARATION` | 节点判别（整数快照，见 §2） |
| `line` | `int` | `0` | 源行号；由 `_stamp_source_position` 回填（`src/parser/parser.py:2170`） |
| `col` | `int` | `0` | 源列号，同上 |
| `source_file` | `str` | `""` | 源文件名 |
| `label` | `int` | `0` | Fortran 语句标号（0 = 无） |

位置回填规则（`src/parser/parser.py:2170-2193`）：**只在字段为 0/空时写**，且对 list/tuple 逐个递归；
`__slots__` 或只读字段静默失败（best-effort）。

### 3.1 顶层程序单元

| 类 | 位置 | 字段（名:类型=默认 — 含义） | Fortran 语法 |
|---|---|---|---|
| `Program` | `:87-94` | `name:str=""`, `body:list=[]`, `contains:list=[]` | `PROGRAM name ... END` / 隐式程序 |
| `Subroutine` | `:97-112` | `name:str=""`, `params:list=[]`, `body:list=[]`, `contains:list=[]`, `entries:list=[]`, `alternate_returns:int=0`, `is_entry:bool=False`, `is_elemental:bool=False`, `is_pure:bool=False`, `is_bind_c:bool=False`, `body_pos:int=-1` | `SUBROUTINE name(a,b,*n)`、`ENTRY` |
| `Function` | `:115-130` | `name:str=""`, `params:list=[]`, `body:list=[]`, `contains:list=[]`, `entries:list=[]`, `return_type:str=""`, `return_kind:int=0`, `is_elemental:bool=False`, `is_pure:bool=False`, `is_bind_c:bool=False`, `result_name:str=""` | `[type] FUNCTION name(a) RESULT(r)` |
| `BlockData` | `:133-139` | `name:str=""`, `body:list=[]` | `BLOCK DATA [name] ... END` |
| `Module` | `:142-152` | `name:str=""`, `body:list=[]`, `contains:list=[]`, `private_default:bool=False`, `private_names:list=[]`, `public_names:list=[]` | `MODULE name` + `PRIVATE`/`PUBLIC` |

细节：

- `Subroutine.params` / `Function.params` 的元素**不是 `VariableInfo`**，而是
  **裸 dict**：`{"type":"variable","name":...}` 或 `{"type":"alt_return","index":N}`
  （`src/parser/parser.py:956-957`、`:951`；`_parse_entry_params` 用 `{"type":"param"|"alt_return"}`
  `:3805`、`:3808`）。两处 `type` 字段取值拼写不同（`"variable"` vs `"param"`），
  下游不得假设统一。
- `entries` 由 `_extract_entries`（`src/parser/parser.py:969`）后处理填充：
  body 里 `is_entry=True` 的 `Subroutine` 被移进 `entries`；带实参的 ENTRY 还会
  `_collect_entry_body`（`:1012`）收集其后语句。
- `body_pos` 是 ENTRY 在原 body 中的下标（`:990`）。
- `is_bind_c` 来自 `_parse_bind_c_suffix`（`src/parser/parser.py:862-885`），识别
  `BIND(C)` 后缀（`bind` 被 lex 成 IDENTIFIER）。
- `Module.private_names/public_names` 由 `_parse_module_visibility`（`:1375`）填充，名字**已小写**（`:1392`）。

### 3.2 类型表示：`FortranType` 族 + `VariableInfo` / `TypeMember`

`FortranType`（`src/ast_nodes.py:157-239`）及其子类是**普通 dataclass，不是 `ASTNode`**，
因此**没有 `line/col/label`**，但有 `to_dict()/from_dict()/from_decl()`。

| 类 | 位置 | 字段 | 含义 |
|---|---|---|---|
| `FortranType` | `:157-239` | `base:str=""`, `kind:int=0`, `length:int=0`, `deferred:bool=False`, `is_array:bool=False`, `dimensions:list=[]` | 通用/未知类型 |
| `ScalarType(FortranType)` | `:242-245` | （继承） | INTEGER/REAL/DOUBLE PRECISION/COMPLEX/LOGICAL |
| `CharacterType(FortranType)` | `:248-255` | （继承） | `base` 恒为 `"CHARACTER"`，长度在 `length` |
| `ArrayType(FortranType)` | `:258-269` | `element_type:FortranType=FortranType()`；`__post_init__` 强设 `is_array=True` | 数组类型，包元素类型 + 形状 |
| `DerivedType(FortranType)` | `:272-278` | `members:dict={}` | `TYPE(name)` / `STRUCTURE` |

`FortranType.from_decl(var_type, kind, length, dimension=None, deferred=False)`
（`src/ast_nodes.py:211-239`）是**唯一**从旧式 `Declaration` 字段构造结构化类型的工厂，
分派规则：

1. `upper == "CHARACTER"` → `CharacterType`
2. `upper.startswith("TYPE(")` → `DerivedType`
3. `bool(dimension)` 为真 → `ArrayType`（元素为 `ScalarType`）
4. 否则 → `ScalarType`

`to_dict` 在结果里追加 `"__type__": type(self).__name__`（`:183-184`），
`from_dict` 用该键反查子类（`:189-209`）。

| 类 | 位置 | 字段 | 含义 |
|---|---|---|---|
| `VariableInfo` | `:319-326` | `name:str=""`, `dimension:list=[]`, `initial_value:Any=None`, `char_len:int=0`, `fortran_type:Any=None` | 声明中单个变量 |
| `TypeMember` | `:744-772` | `name:str=""`, `var_type:str=""`, `kind:int=0`, `kind_name:str=""`, `char_len:int=0`, `length_name:str=""`, `length_inquiry:bool=False`, `length_expr:Any=None`, `dimension:list=[]`, `initial_value:Any=None`, `is_pointer:bool=False`, `is_allocatable:bool=False` | 派生类型的一个成员 |

`VariableInfo` 与 `TypeMember` 都**不是 `ASTNode`**，序列化后 `__type__` 分别是
`"VariableInfo"` / `"TypeMember"`，且**没有 `node_type`**（实测确认）。

`dimension` 的**形状约定**（全 parser 统一）：`list[list[...]]`，每个元素是一个维度的界列表：

- `[lo, hi]`：`lo` 可为 int 字面量 / 符号名字符串 / 表达式的**节点或 dict**；`hi` 同上，或 `":"`。
- `[":"]`：假定形状 `( : )`（`src/parser/parser.py:3130`、`:2851`）。
- `["*"]`：假定大小 `( * )`（`:3095`、`:3742`）。
- 单个界可以只是 `[bound]`（省略下界，如 `A(10)`，`:3140`）。

### 3.3 声明与属性语句

| 类 | 位置 | 字段 | 对应语法 |
|---|---|---|---|
| `Declaration` | `:283-316` | 见下 | 全部类型声明 + 属性语句 |
| `Assignment` | `:329-336` | `target:Any=None`, `value:Any=None`, `is_assign_stmt:bool=False` | `x = e`；`ASSIGN 10 TO k`（`is_assign_stmt=True`） |
| `PointerAssignment` | `:353-360` | `target:Any=None`, `value:Any=None` | `p => t` |
| `CppDirective` | `:339-350` | `text:str=""` | `#ifdef ...`（整行） |

`Declaration` 全字段（`src/ast_nodes.py:284-313`）：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `var_type` | `str` | `""` | `INTEGER`/`REAL`/`DOUBLE PRECISION`/`COMPLEX`/`LOGICAL`/`CHARACTER`/`TYPE(name)`，或**伪类型** `"COMMON"`/`"NAMELIST"`/`"PARAMETER"`/`"IMPLICIT"`/`"EXTERNAL"`/`"PROCEDURE"`/`"SAVE"`（见下） |
| `kind` | `int` | `0` | KIND 值（0=默认） |
| `kind_name` | `str` | `""` | 解析期无法折叠的 KIND 符号名 |
| `length` | `int` | `0` | CHARACTER 长度 |
| `length_name` | `str` | `""` | 无法折叠的长度符号名 |
| `length_inquiry` | `bool` | `False` | 长度是否为 `LEN(sym)` 询问 |
| `length_expr` | `Any` | `None` | 无法折叠的长度表达式（BinaryOp/UnaryOp 树） |
| `length_deferred` | `bool` | `False` | `CHARACTER(LEN=:)`（延迟长度） |
| `variables` | `list` | `[]` | `VariableInfo` 列表 |
| `attributes` | `list` | `[]` | `INTENT(...)`/`OPTIONAL`/`SAVE`/`ALLOCATABLE`/`POINTER`/`TARGET`/`PARAMETER`/`EXTERNAL`/`VALUE`/`PRIVATE`/`PUBLIC`/`PROCEDURE(iface)` |
| `common_name` | `str` | `""` | COMMON 块名；NAMELIST 组名也存这里 |
| `dimension` | `list` | `[]` | 声明级 DIMENSION |
| `implicit_rules` | `dict` | `{}` | `{first_letter: (type, kind)}`（IMPLICIT） |
| `fortran_type` | `Any` | `None` | 结构化类型（`FortranType`） |

`Declaration` 被**复用为多种伪类型语句**（都靠 `var_type` 区分，实测）：

| `var_type` | 生产者 | 说明 |
|---|---|---|
| `"COMMON"` | `parse_common` `src/parser/parser.py:3344` | `common_name` 存块名 |
| `"NAMELIST"` | `parse_namelist` `:3367` | `common_name` 存组名 |
| `"PARAMETER"` | `parse_parameter` `:3377` | `variables[].initial_value` 存值 |
| `"IMPLICIT"` | `parse_implicit` `:3424`/`:3452` | `implicit_rules` |
| `"SAVE"` | `parse_save` `:3492`/`:3510` | 无列表 / 有列表两种 |
| `"EXTERNAL"` | `parse_external` `:3569` | 变量名列表 |
| `"PROCEDURE"` | `parse_procedure_decl` `:3550` | `attributes=["PROCEDURE(iface)"]` |
| `"DIMENSION"` | `parse_dimension` `:3296` | |
| `""` | `parse_dimension` 用；`parse_common` 的 decl 是 `"COMMON"` | — |

`parse_intrinsic`（`:3585-3589`）返回一个**空 `ASTNode(NodeType.DECLARATION)`**，不保留名字列表。

`parse_implicit` 的 `implicit_rules`：`IMPLICIT NONE` → `{}`（空 dict 是**严格模式标记**，`:3424`）；
否则 `{letter: (type, kind)}`，字母由 `_parse_implicit_letter_ranges`（`:3454`）按 `(A-Z)` / `(A-H,O-Z)` 展开，
值带 kind（`IMPLICIT REAL*8` → `("REAL", 8)`，`:3479`）。

### 3.4 赋值 / CALL

| 类 | 位置 | 字段 | 对应语法 |
|---|---|---|---|
| `Call` | `:363-378` | `name:str=""`, `args:list=[]`, `alternate_return_labels:list=[]`, `is_intrinsic:bool=False`, `keyword_args:list=[]` | `CALL name(a, *10, k=v)` |

`keyword_args` 元素是 `(local_name, arg_index)`，其中 `arg_index` 索引 `args`
（`src/parser/parser.py:4344`）。`is_intrinsic` 字段存在但 parser 从不置 True
（`_parse_keyword_statement` 分派到 `parse_call`，`Call(...)` 未传该参数，`:4353`）。

### 3.5 控制流

| 类 | 位置 | 字段 | 对应语法 |
|---|---|---|---|
| `IfBlock` | `:381-390` | `condition:Any`, `then_body:list`, `else_if_blocks:list`（`(condition, body)` 元组表）, `else_body:list`, `endif_label:int=0` | 逻辑 IF、块 IF、算术 IF 包壳 |
| `BlockConstruct` | `:393-408` | `name:str=""`, `body:list=[]` | `[name:] BLOCK ... END BLOCK` |
| `DoLoop` | `:411-425` | `var_name:str=""`, `start:Any`, `end:Any`, `step:Any`, `body:list`, `label:int=0`, `stmt_label:int=0`, `is_do_while:bool=False`, `while_condition:Any`, `construct_name:str=""` | `DO` / `DO WHILE` / 带终止标号 |
| `Goto` | `:428-436` | `target_label:int=0`, `is_assigned:bool=False`, `label_variable:str=""`, `allowed_labels:list=[]` | `GOTO n` / `GOTO var (, (l1,l2))` |
| `ComputedGoto` | `:439-445` | `labels:list=[]`, `expression:Any=None` | `GOTO (l1,l2,...) expr` |
| `ArithmeticIf` | `:448-456` | `expression:Any`, `neg_label:int=0`, `zero_label:int=0`, `pos_label:int=0` | `IF (e) l1,l2,l3` |
| `Return` | `:459-465` | `alternate_index:int=0`, `alternate_var:str=""` | `RETURN` / `RETURN n` / `RETURN var` |
| `Stop` | `:468-473` | `message:str=""` | `STOP [msg]` |
| `WhereConstruct` | `:575-582` | `mask_expr:Any`, `body:list`, `elsewhere_body:list` | `WHERE(...)` 语句/构造（`elsewhere_body` 元素是 `(cond, [stmts])` 元组，`:5171`） |
| `ForallConstruct` | `:585-592` | `indices:list`（`(var,start,end,step)` 元组表）, `mask:Any`, `body:list` | `FORALL` 语句/构造 |
| `SelectCase` | `:565-572` | `expression:Any`, `cases:list`（`(selectors, body)` 元组表）, `default_body:list` | `SELECT CASE` |
| `DataStmt` | `:552-562` | `targets:list`, `values:list`, `groups:list`, `target_groups:list`, `value_groups:list` | `DATA` |

关键语义点：

- `DoLoop.label` 是**终止标号**（`DO 55 I=1,N` 的 55）；`stmt_label` 是**DO 语句自身的标号**
  （`55 DO I=1,N`，是 GOTO 重启目标）。二者在 `_attach_label_and_name` 里严格区分
  （`src/parser/parser.py:744-759`）：若 stmt 是 DoLoop 且 `stmt.label` 已存在且不等于前导 label，
  则插入一个带 label 的 `CONTINUE`；否则把 label 记为 `stmt_label`。
- `IfBlock` 也被用于**逻辑 IF**（`IF (c) stmt`）：`then_body` 只有一个语句（`:4928-4930`）；
  算术 IF 则直接返回 `ArithmeticIf`（`:4923`）。
- `WhereConstruct` 同时承载 `WHERE` 单行语句（`body` 一元素，`:5144`）。
- `SelectCase.cases` 每项的 selector 是 `{"low":expr|None,"high":expr|None}` 列表或
  `[{"is_default":True}]`（`:5029-5062`）。
- `DataStmt` 分组：每遇到一串 targets 追加 `target_groups`（`:4019`），
  每个 `/.../` 值组追加 `value_groups` 计数（`:3970`）。`groups` 字段除声明外未见写入者。

### 3.6 I/O 与 FORMAT

`IoStatement`（`src/ast_nodes.py:476-536`）字段**很多**，逐字段列出：

| 字段 | 类型 | 默认 | 含义 / 对应 specifier |
|---|---|---|---|
| `io_type` | `str` | `""` | `"READ"`/`"WRITE"`/`"PRINT"`/`"OPEN"`/`"CLOSE"`/`"REWIND"`/`"BACKSPACE"`/`"ENDFILE"`/`"INQUIRE"`（`io_type=kw`，`src/parser/parser.py:5518`） |
| `unit` | `Any` | `None` | 单元号（int / 名字 / `"*"` / dict 表达式） |
| `fmt` | `str` | `""` | 格式字符串 / 格式变量名 |
| `fmt_label` | `int` | `0` | 格式语句标号 |
| `fmt_expr` | `Any` | `None` | 格式为函数调用时的 dict（`src/parser/parser.py:5553`） |
| `io_list` | `list` | `[]` | 输入/输出项（含 `ImpliedDo`） |
| `internal_file` | `Any` | `None` | 内部文件表达式 |
| `end_label` | `int` | `0` | `END=` |
| `err_label` | `int` | `0` | `ERR=` |
| `iostat_var` | `Any` | `""` | `IOSTAT=` |
| `rec` | `Any` | `None` | `REC=` |
| `pos` | `Any` | `None` | 流 I/O `POS=`（**输入**） |
| `file` | `str` | `""` | `FILE=` |
| `status` | `Any` | `""` | `STATUS=` |
| `access` | `str` | `""` | `ACCESS=` |
| `form` | `str` | `""` | `FORM=` |
| `recl` | `Any` | `None` | `RECL=` |
| `blank` | `str` | `""` | `BLANK=` |
| `position` | `str` | `""` | `POSITION=` |
| `action` | `str` | `""` | `ACTION=` |
| `delim` | `str` | `""` | `DELIM=` |
| `pad` | `str` | `""` | `PAD=` |
| `advance` | `str` | `""` | `ADVANCE=` |
| `nml_group` | `str` | `""` | namelist 组 / `NML=` |
| `exist_var` | `Any` | `None` | `INQUIRE(...,EXIST=)` |
| `opened_var` | `Any` | `None` | `OPENED=` |
| `name_var` | `Any` | `None` | `NAME=` |
| `named_var` | `Any` | `None` | `NAMED=` |
| `sequential_var` | `Any` | `None` | `SEQUENTIAL=` |
| `direct_var` | `Any` | `None` | `DIRECT=` |
| `number_var` | `Any` | `None` | `NUMBER=` |
| `access_var` | `Any` | `None` | `ACCESS=`（INQUIRE 查询） |
| `blank_var` | `Any` | `None` | `BLANK=`（查询） |
| `recl_var` | `Any` | `None` | `RECL=`（查询） |
| `nextrec_var` | `Any` | `None` | `NEXTREC=` |
| `formatted_var` | `Any` | `None` | `FORMATTED=` |
| `form_var` | `Any` | `None` | `FORM=`（查询） |
| `pos_var` | `Any` | `None` | `POS=`（查询，INTEGER） |
| `size_var` | `Any` | `None` | `SIZE=`（查询，INTEGER） |
| `action_var` | `Any` | `None` | `ACTION=`（查询，CHARACTER） |
| `position_var` | `Any` | `None` | `POSITION=`（查询） |
| `delim_var` | `Any` | `None` | `DELIM=`（查询） |
| `pad_var` | `Any` | `None` | `PAD=`（查询） |
| `unformatted_var` | `Any` | `None` | `UNFORMATTED=`（查询） |
| `stream_var` | `Any` | `None` | `STREAM=`（查询） |
| `iolength_expr` | `Any` | `None` | `IOLENGTH(io-list)` 结果表达式；**parser 未见写入者** |

`Format`（`src/ast_nodes.py:539-549`）：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `label` | `int` | `0` | FORMAT 语句标号 |
| `format_string` | `str` | `""` | 重建的格式串 |
| `items` | `list` | `[]` | 解析项（parser 未填充，见 `parse_format` `src/parser/parser.py:6122`） |
| `_string_lits` | `Optional[list[str]]` | `None` | 相邻 STRING_LIT 原值表（≥2 时填，`:6142-6143`） |

### 3.7 ALLOCATE / DEALLOCATE / NULLIFY

| 类 | 位置 | 字段 | 对应语法 |
|---|---|---|---|
| `Allocate` | `:596-602` | `allocations:list=[]`, `stat_var:str=""` | `ALLOCATE(...)` |
| `Deallocate` | `:606-616` | `allocations:list=[]`, `stat_var:str=""` | `DEALLOCATE(...)` |
| `NullifyStmt` | `:620-625` | `names:list=[]` | `NULLIFY(p, ...)` |

`allocations` 元素是 dict：`Allocate` 为 `{"name","shape","target","char_len"}`（`src/parser/parser.py:4387-4388`）；
`Deallocate` 为 `{"name","shape","target"}`（`:4626-4627`，**无 `char_len`**）。
`stat_var` 是**名字字符串**（不是表达式），`Deallocate` 明确按 token value 取（`:4620-4622`）。

### 3.8 派生类型 / STRUCTURE / INTERFACE / USE

| 类 | 位置 | 字段 | 对应语法 |
|---|---|---|---|
| `TypeDeclaration` | `:775-783` | `name:str=""`, `members:list=[]`（`TypeMember`）, `is_sequence:bool=False` | `TYPE :: name ... END TYPE` |
| `StructureDeclaration` | `:786-793` | `name:str=""`, `members:list=[]` | `STRUCTURE /name/ ... END STRUCTURE`（DEC 扩展） |
| `InterfaceBlock` | `:796-819` | `name:str=""`, `procedures:list=[]`, `bind_c_names:dict={}`, `proc_return_types:dict={}`, `bind_c_params:dict={}`, `uses:set=set()` | `INTERFACE ... END INTERFACE` |
| `UseStmt` | `:651-659` | `module_name:str=""`, `only_flag:bool=False`, `rename_pairs:list=[]` | `USE m [,ONLY: ...]` |

`InterfaceBlock` 的映射表：

- `bind_c_names`: `{proc_name_lower: C 符号名}`（`src/parser/parser.py:1752`）
- `proc_return_types`: `{proc_name_lower: 结果类型}`，仅类型前缀的接口函数（`:1716`）
- `bind_c_params`: `{proc_name_lower: [(param, cpp_type_str, is_value), ...]}`（`:1857`、`:1968`）
- `uses`: `set` of 小写模块名，从接口体里恢复的 `USE`（`:1885`）
- `procedures`: 名字列表（`MODULE PROCEDURE a, b` 全收，`:1689`）

`module_name` 在 `parse_use` 里**已 `.upper()`**（`src/parser/parser.py:2049`）；
`rename_pairs` 元素为 `(local_name, original_name)`，纯名字时二者相同（`:2097`）。

### 3.9 表达式节点

| 类 | 位置 | 字段 | 对应语法 |
|---|---|---|---|
| `BinaryOp` | `:664-671` | `op:str=""`, `left:Any`, `right:Any` | 二元运算（`op` 为大写串） |
| `UnaryOp` | `:674-679` | `op:str=""`, `operand:Any` | `-x` / `+x` / `.NOT. x` |
| `Literal` | `:683-691` | `value:Any`, `lit_type:str=""`, `raw:str=""`, `kind:int=0` | 字面量 |
| `Identifier` | `:694-699` | `name:str=""` | 名字 |
| `ArrayRef` | `:702-708` | `name:str=""`, `indices:list=[]` | `A(i,j)` / 段 `A(1:3, :)` |
| `SubstringRef` | `:711-719` | `target:Any`, `start:Any`, `end:Any` | `s(i:j)` |
| `MemberAccess` | `:722-729` | `target:Any`, `member:str=""` | `a%b` / `a.b` |
| `FunctionCall` | `:732-739` | `name:str=""`, `args:list=[]`, `is_intrinsic:bool=False` | `f(x)` |
| `ArrayConstructor` | `:628-634` | `values:list=[]` | `(/ ... /)` 与 `[ ... ]` |
| `ImpliedDo` | `:638-648` | `body:Any`, `var:str=""`, `start:Any`, `end:Any`, `step:Any` | `(e, i=1,n[,s])` |

`Literal.lit_type` 取值（实测自 `parse_literal`）：`"INTEGER"`, `"REAL"`, `"DOUBLE"`,
`"CHARACTER"`, `"LOGICAL"`, `"HOLLERITH"`, `"COMPLEX"`, `"DOUBLE_COMPLEX"`, `"UNKNOWN"`。
- 十六/八/二进制字面量都归为 `lit_type="INTEGER"`，并把 `raw` 设为 `0x..`/`0o..`/`0b..`
  （`src/parser/_expr_mixin.py:386-398`）。
- 复数字面量在 `_parse_expression_primary` 里用 `Literal(value=(left,right), lit_type="COMPLEX")`
  的**元组 value** 表示（`src/parser/_expr_mixin.py:150`）。
- DATA 里的复数用 `lit_type="COMPLEX"`/`"DOUBLE_COMPLEX"` + 元组 value
  （`src/parser/parser.py:3935`、`:3953`）。
- `Literal.kind` 承载 `2_8` 这类 KIND 后缀（`src/parser/_expr_mixin.py:409-415`），
  或命名 KIND（`_wp`）折叠值（`:456-460`）。

### 3.10 parser 直接产出的**非 dataclass dict 形状**

parser 在若干处直接构造 dict（不经 dataclass），`ast_to_dict` 对 dict 走 `{k: ast_to_dict(v)}`（`src/steps/step3_parse.py:31-32`）。这些必须与 dataclass 节点同样对待：

| `__type__` | 生产者 | 结构 |
|---|---|---|
| `"Equivalence"` | `parse_equivalence` `src/parser/parser.py:3622-3627` | `{"groups":[...], "line":int, "col":int}`；每组元素为 `{"name","indices"} (+ "substr_start","substr_end")`（`:3639-3663`） |
| `"PointerStmt"` | `parse_pointer` `src/parser/parser.py:3725` | `{"pairs":[{"pointer","pointee","dims"}, ...]}` |
| `"MemberArrayRef"` | `_make_member_array_ref` `src/parser/parser.py:4210-4215` | `{"target","member","indices"}` |
| `"DataRepeatCount"` | `_append_data_value` `src/parser/parser.py:3821-3822` | `{"count_name","value"}` |
| `"PAUSE"` | `parse_pause` `src/parser/parser.py:5489` | 经 `node.__dict__["__type__"]`，节点本身是 `ASTNode` |
| `"FunctionCall"` | `_parse_print_stmt` 的 `fmt_expr` `src/parser/parser.py:5553-5559` | `{"name","args"}`（args 只保留 name 或 value，**有损**） |
| `"Identifier"`/`"ArrayRef"`/`"Literal"`/`"BinaryOp"`/`"UnaryOp"`/`"FunctionCall"` | `_io_expr_to_dict` `src/parser/parser.py:5764-5789` | 用于 I/O unit/specifier 槽位 |

### 3.11 动态属性

- `loop_name`：`CYCLE name` / `EXIT name` 用 `setattr` 写到节点上
  （`src/parser/parser.py:2287-2288`），**不是声明字段**，靠 `_dataclass_to_dict` 的
  "Dynamic attributes" 分支（`src/steps/step3_parse.py:56-68`）才序列化出来。
- `_pending_decls`：parser 实例属性，不是节点字段（`:3349-3353`）。

---

## 4. 递归下降结构：statement dispatch

### 4.1 单语句核心分派 `_parse_statement_inner`

`src/parser/parser.py:2291-2372`。按**判定顺序**（早者优先）：

1. `_pending_decls` 非空 → 弹出并返回（多块 COMMON，`:2294-2295`）。
2. `EOF` → `None`（`:2299`）。
3. `CPP_DIRECTIVE` → `CppDirective(text=...)`（`:2307-2310`）。
4. 前导 `LABEL`（**只认 `TokenKind.LABEL`**）→ 吸收为 `label`（`:2314-2316`）。
5. `tok` 非 `KEYWORD` 也非 `IDENTIFIER` → `None`（`:2318-2320`）。
6. **`IDENTIFIER` 路径**（`:2325-2358`）：
   a. `_reassemble_spaced_keyword()`（`:2330`）把连续 IDENTIFIER 合并成 KEYWORD；
   b. 若合并后仍是 IDENTIFIER → 先 `parse_assignment_or_call()`；
   c. 若结果是**裸引用**（`Identifier/ArrayRef/MemberAccess/SubstringRef`，`:2375-2380`），
      尝试 `_split_statement_keyword`（`:2382`）找关键字前缀 → `_backtrace_keyword_statement`（`:2401`）
      原地改写 token 后重试关键字分派。
7. `value == "INTERFACE"` → `parse_interface`（`:2361-2362`）。
8. `KEYWORD` 且 `value not in _ASSIGNMENT_KEYWORDS` → `parse_assignment_or_call`
   （`:2364-2365`；即"非语句关键字"一定是赋值/调用）。
9. `_keyword_is_assignment(value)` 为真 → `parse_assignment_or_call`（`:2368-2369`）。
10. 否则 → `_parse_keyword_statement(value, label)`（`:2372`）。

### 4.2 `_parse_keyword_statement`

`src/parser/parser.py:2195-2220`：

1. `value in _TYPE_KEYWORDS` → `parse_declaration`（`:2198-2199`）。
2. `value in _IO_KEYWORDS` → `parse_io`（`:2200-2201`）。
3. `SAVE`：`_looks_like_assignment_after_paren` 为真 → 赋值；否则 `parse_save`（`:2202-2206`）。
4. `DATA`：`_data_after_paren_is_data` 为真 → `parse_data`；否则赋值（`:2207-2211`）。
5. `CONTINUE`/`CYCLE`/`EXIT` → `_parse_continue_like`（`:2212-2213`）。
6. `_KEYWORD_DISPATCH.get(value)` 命中 → `getattr(self, handler)()`（`:2214-2216`）。
7. 未命中 → `advance()` + `skip_to_eol()`（静默跳过，`:2217-2220`）。

### 4.3 常量分派表（逐条）

`_TYPE_KEYWORDS`（`src/parser/parser.py:6204-6205`）：
`INTEGER, REAL, DOUBLE, DOUBLEPRECISION, COMPLEX, LOGICAL, CHARACTER, BYTE, TYPE, DOUBLECOMPLEX`。

`_IO_KEYWORDS`（`:6207-6208`）：
`READ, WRITE, PRINT, OPEN, CLOSE, REWIND, BACKSPACE, ENDFILE, INQUIRE`。

`_KEYWORD_DISPATCH`（`:6217-6251`）逐条：

| keyword | 方法 | 位置 |
|---|---|---|
| `STRUCTURE` | `parse_structure_block` | `:1540` |
| `RECORD` | `parse_record_declaration` | `:1585` |
| `BLOCK` | `parse_block_construct` | `:5215` |
| `DIMENSION` | `parse_dimension` | `:3293` |
| `COMMON` | `parse_common` | `:3316` |
| `ENTRY` | `parse_entry` | `:3773` |
| `NAMELIST` | `parse_namelist` | `:3360` |
| `PARAMETER` | `parse_parameter` | `:3374` |
| `IMPLICIT` | `parse_implicit` | `:3411` |
| `EXTERNAL` | `parse_external` | `:3564` |
| `PROCEDURE` | `parse_procedure_decl` | `:3512` |
| `INTRINSIC` | `parse_intrinsic` | `:3585` |
| `EQUIVALENCE` | `parse_equivalence` | `:3591` |
| `POINTER` | `parse_pointer` | `:3700` |
| `IF` | `parse_if` | `:4933` |
| `DO` | `parse_do` | `:5331` |
| `GOTO` / `GO` | `parse_goto` | `:5386` |
| `CALL` | `parse_call` | `:4290` |
| `RETURN` | `parse_return` | `:5457` |
| `STOP` | `parse_stop` | `:5474` |
| `PAUSE` | `parse_pause` | `:5484` |
| `ALLOCATE` | `parse_allocate` | `:4358` |
| `DEALLOCATE` | `parse_deallocate` | `:4596` |
| `NULLIFY` | `parse_nullify` | `:4636` |
| `FORMAT` | `parse_format` | `:6122` |
| `ASSIGN` | `parse_assign` | `:5492` |
| `USE` | `parse_use` | `:2008` |
| `WHERE` | `parse_where` | `:5126` |
| `FORALL` | `parse_forall` | `:5193` |
| `SELECT` | `_parse_select` | `:4959` |
| `WRITE` / `READ` | `parse_io` | `:5515` |

`_ASSIGNMENT_KEYWORDS`（`:6259-6271`）是"可能是语句的关键字"白名单；**不在其中的关键字一律被当作赋值/调用**
（`:2364`）。`_TYPE_ASSIGNMENT_KEYWORDS`（`:6274-6277`）是可用作数组赋值变量名的类型关键字子集
（`TYPE(1) = expr` 等，判定见 `_keyword_is_assignment` `:2467-2483`）。

---

## 5. 表达式解析（Pratt / precedence climbing）

全部在 `src/parser/_expr_mixin.py`。

### 5.1 优先级表（逐级、结合性）

`_PREC`（`src/parser/_expr_mixin.py:79-91`），数值越大结合越紧：

| 优先级 | 运算符 |
|---:|---|
| 10 | `**` |
| 9 | `*` `/` |
| 8 | `+` `-`（二元） |
| 7 | `//`（字符串拼接） |
| 6 | `.EQ.` `.NE.` `.LT.` `.LE.` `.GT.` `.GE.` 与 `==` `/=` `<=` `>=` `<` `>` |
| 5 | `.NOT.` |
| 4 | `.AND.` |
| 3 | `.OR.` |
| 2 | `.EQV.` `.NEQV.` |
| 1 | `=` |

**结合性**由 `parse_expression` 的 `next_min_prec` 决定（`src/parser/_expr_mixin.py:120`）：

```python
next_min_prec = prec if op_val == "**" else prec + 1
```

`prec+1` 使同优先级左结合（`a-b-c` = `(a-b)-c`）；`**` 用 `prec` 使**右结合**（`a**b**c` = `a**(b**c)`）。

### 5.2 `parse_expression` 主循环

`src/parser/_expr_mixin.py:101-135`。签名：`parse_expression(*, stop_at_logical=False, min_prec=0)`。

1. `left = _parse_expression_primary(stop_at_logical, min_prec)`；None 则返回 None。
2. 外层 `while True`：
   a. **二元循环**：`while peek().kind == OPERATOR`：
      - 取 op（大写）、`prec = _get_prec(op)`；
      - `prec < min_prec` → break；`stop_at_logical` 且 op 在 `_LOGICAL_OPS` → break；`prec == 0` → break；
      - 消费 op；递归解析右操作数（`min_prec=next_min_prec`，`stop_at_logical = op in _CMP_OPS`）；
      - 构造 `BinaryOp(op, left, right)`。
   b. **成员后缀循环**（`:130-133`）：若下一个是 `%` 或 `.` 分隔符 → `advance()` 后 `_parse_member_suffix(left)`，
      然后回到 a（因此 `a + b%c` 与 `a%b + c` 都能正确链）。

`_LOGICAL_OPS`（`:93`）= `{".AND.", ".OR.", ".EQV.", ".NEQV."}`；
`_CMP_OPS`（`:95-96`）= 六个点号比较加六个符号比较。

**`_CMP_OPS` 的 `right_stop` 机制**（`:121`）：比较运算的右侧用 `stop_at_logical=True`，
从而 `a .EQ. b .AND. c` 解析为 `(a .EQ. b) .AND. c`（而非 `a .EQ. (b .AND. c)`）。

### 5.3 一元与括号

`_parse_expression_primary`（`src/parser/_expr_mixin.py:137-166`）：

| 当前 token | 处理 |
|---|---|
| `(` | 解析内部表达式；若紧跟 `,` 则再解析右半并合成 `Literal(value=(l,r), lit_type="COMPLEX")`（`:141-150`）；否则返回内部表达式 |
| OPERATOR `-` 或 `+` | 一元：`unary_min_prec = max(min_prec, prec("**"))`（`:155`），即比 `*` 紧、比 `**` 松；得 `UnaryOp(op, operand)` |
| OPERATOR `.NOT.` | `UnaryOp(".NOT.", ...)`，操作数以 `prec(".NOT.")=5` 解析（`:160-165`） |
| 其它 | `parse_primary()` |

`parse_primary`（`:186-213`）分派：

| token | 结果 |
|---|---|
| OPERATOR `.TRUE.`/`.FALSE.` | `Literal(value=bool, lit_type="LOGICAL")` |
| `HOLLERITH` | `Literal(value=..., lit_type="HOLLERITH")` |
| `INTEGER_LIT`/`REAL_LIT`/`DOUBLE_LIT`/`STRING_LIT`/`HEX_LIT` | `parse_literal()` |
| `[` | 解析表达式列表 → `ArrayConstructor`（`:199-204`） |
| `IDENTIFIER`/`KEYWORD` | `_parse_primary_name()`；后面若有 `(` → `_parse_paren_call_or_ref`；否则 `Identifier`（`:205-210`） |
| `(/` | `_parse_slash_array_constructor()`（`:211-212`） |

`_parse_primary_name`（`:215-226`）会把连续的 IDENTIFIER/KEYWORD/INTEGER_LIT token
拼成一个名字（固定格式空格不敏感），KEYWORD 部分转小写。

### 5.4 数组下标 vs 函数调用 vs 段 vs 子串

`_parse_paren_call_or_ref`（`src/parser/_expr_mixin.py:284-337`）是消歧核心，规则**按判定顺序**：

1. `(` 后第一个是 `:` → **段**，下界记 `None`（`indices[0] = [None]` 起步）；继续吃 `lo:hi:step` 与多维度（`:286-319`）→ `ArrayRef`。
2. 否则解析第一个表达式 `first`：
   - `first` 为 None（空括号）→ `FunctionCall(name, args=[])`（`:321-323`）。
   - 紧跟 `:` → `_parse_multi_dim_range(name, first)` → `ArrayRef`（`:324-325`）。
   - 紧跟 `,` → 解析剩余列表；**若任一元素是 list（即含 `:` 的段三元组）→ `ArrayRef`**，
     否则 `_maybe_substring_suffix(FunctionCall(name, args))`（`:326-334`）。
   - 否则（`）`）→ `_maybe_substring_suffix(FunctionCall(name, args=[first]))`（`:335-337`）。

`_maybe_substring_suffix`（`:228-239`）：若逗号后跟 `(lo:hi)`，把结果包成 `SubstringRef`。
因此 `f(x)(1:3)` 是"调用后取子串"。

**段/下标的数据形状**由 `_parse_expression_list`（`:465-543`）统一产出：

- 单下标 → 表达式节点本身。
- 段 `lo:hi` → `[lo, hi]`；带步长 → `[lo, hi, step]`；缺界用 `None`，**不完全用伪造的 1**
  （裸 `:` 下界保持 `None`，`:250-263`、`:293`）。
- `just_comma` 标志（`:474`）区分 `A(1,:)`（→ `[1, [None, None]]`）与 `A(1:)`（→ `[[1, None]]`）。

`_parse_multi_dim_range`（`:241-282`）处理 `name(first:second, ...)` 的多维段；
`_parse_expression_list` 处理逗号列表。两者对"裸 `:` 之后的标量维"**唯一**用伪造 `1` 的地方
是 `A(,j)` 这种非法形式（`:279-280`、`:316-317`）。

**赋值语句里的下标**由 `_parse_indexed_target`（`src/parser/parser.py:4217-4286`）处理，
路径不同：`Identifier` → `ArrayRef`（`:4233`）；`MemberAccess` → `MemberArrayRef` dict（`:4235`）。

### 5.5 字面量

`parse_literal`（`src/parser/_expr_mixin.py:371-463`）：

- kind → lit_type 映射表（`:374-382`）：`INTEGER_LIT→"INTEGER"`（`HEX/OCTAL/BINARY_LIT` 也是）、
  `REAL_LIT→"REAL"`、`DOUBLE_LIT→"DOUBLE"`、`STRING_LIT→"CHARACTER"`。
- INTEGER：`0x`/`0o`/`0b` 各自解析并写 `raw`；`2_8` 先按 `_` 拆出 kind 再 `int()`（`:407-415`）。
- REAL/DOUBLE：`D→E` 规范化；`_8` 数字后缀进 `kind`；`dp/r8/d/q/dk/rd/dble` 等命名后缀 → `"DOUBLE"`；
  其它名字查 `self._param_values`，大于 `KIND_SINGLE_REAL` 则升为 `"DOUBLE"`（`:418-461`）。
- 其余（STRING 等）→ `Literal(value=tok.value, lit_type=lit_type)`。

### 5.6 其它表达式入口

- `_parse_expression_list`（`:465`）用于括号内逗号列表。
- `_try_parse_implied_do` / `_parse_implied_do_control` / `_parse_implied_do_body_item`
  （`src/parser/parser.py:6034`/`:6098`/`:6065`）用于 `(e, i=1,n[,s])`，**回退时会还原 token 位置**
  （`:6059`、`:6062`、`:6071`、`:6095`）。
- `parse_expression` 也用于多维界的解析（`_read_dim_expr` `:3096`），保证 `MAX(2*2+6,25)` 内的逗号不被误当分隔符。

---

## 6. 各类语句的解析算法要点

### 6.1 程序单元

- `parse_program`（`:887`）：`PROGRAM [name]` → body → CONTAINS。
- `parse_subroutine`（`:918`）：`SUBROUTINE name(params)` → BIND(C) 后缀 → body → CONTAINS → `_extract_entries`。
- `parse_function`（`:1029`）：`FUNCTION [type] name(params) [RESULT(r)]`。
- `_parse_typed_function`（`:1054`）：类型前缀 + `_parse_return_type_suffix`（`:1074`，
  处理 `*n`/`*(*)`/`*(N)`；`star_suffix_kind` `:66` 对 COMPLEX 做 `/2`）。
- `parse_module`（`:1410`）：手写 body 循环，分别处理 `END`/`CONTAINS`/`TYPE` 块/`PRIVATE`/`PUBLIC`/普通语句。
- `parse_block_data`（`:1268`）。
- CONTAINS 解析：`_parse_contains_section`（`:1155`）与 `_parse_module_contains`（`:1305`）**两套**；
  两者都靠 `_BLOCK_END_KEYWORDS`（`:60-63`）区分"构造的 END"与"单元的 END"。

### 6.2 IF

`parse_if`（`:4933`）：

1. 必须有 `(`，否则抛 `ParseError`（`:4957-4958`）。
2. 解析 condition；None → 抛（`:4942-4947`）。
3. 紧跟 `THEN` → **块 IF**：`_parse_block_if_body`（`:4884`）。
4. 否则 → `_parse_logical_or_arith_if`（`:4905`）：若后面是三个整数标号（逗号分隔）→ `ArithmeticIf`；
   否则解析单条语句 → 单元素 `IfBlock`。

块 IF 的分支探测靠 `_peek_if_end`（`:4773`）/`_peek_if_end_labeled`（`:4734`），
支持带标号的 `100 ENDIF`、`ELSE IF`（拆成 `ELSE`+`IF`）。ELSE/ELSEIF 体分别由
`_parse_if_else_body`（`:4837`）/`_parse_if_elseif_body`（`:4856`）解析，每一层都用
`_parse_if_statement`（`:4821`）逐句收集（并处理语句标号，避免死循环）。

### 6.3 DO

`parse_do`（`:5331`）：

1. `WHILE` → `_parse_do_while`（`:5376`）。
2. 整数标号 + `WHILE` → `_parse_do_while(label)`。
3. `var = start, end [, step]`（变量后必须紧跟 `=`，`:5352-5355`）。
4. 无变量（无限循环 / `DO n`）。

DO 体解析 `_parse_do_body`（`:763`）：终止条件依 `end_label`；支持
`ENDDO`/`END DO`（`_parse_do_end_marker` `:819`），并处理"共享标号"嵌套
（内层 DO 的 label 命中外层终止标号，`:813-815`）。

### 6.4 SELECT CASE

`_parse_select`（`:4959`）：`SELECT CASE (expr)` → `_parse_select_branches`（`:5074`）。
分支探测 `_peek_case_or_end`（`:4981`）支持带标号的 `CASE`/`DEFAULT`/`ENDSELECT`/`END SELECT`。
**不跳过 header 之后的 EOL**，以便支持 `SELECT CASE (1); CASE (1); I=1` 的分号分隔（`:4972-4975`、`:5093-5097`）。
selector 由 `_parse_case_selector`（`:5025`）解析成 `{'low','high'}` 列表。

### 6.5 WHERE / FORALL

`parse_where`（`:5126`）与 `parse_forall`（`:5193`）用**同一判据**区分"单行语句"与"构造"：
解析完头部后，若下一个不是 `EOL` → 单行语句（`body` 一个元素）；否则走构造体
（`_parse_where_body` `:5149` / `_parse_forall_body` `:5299`）。

### 6.6 GOTO 三种形式

`parse_goto`（`:5386`）：

1. `GOTO (l1,l2,...) expr` → `ComputedGoto`；selector 用**完整表达式**解析
   （`:5411`，支持 `ABS(MODE)`）。
2. `GOTO var [, (l1,l2,...)]` → `Goto(is_assigned=True, label_variable=var, allowed_labels=[...])`
   （`:5415-5432`）。
3. `GOTO label` → `Goto(target_label=label)`（`:5435-5437`）。

`ASSIGN label TO var` 由 `parse_assign`（`:5492`）解析成
`Assignment(is_assign_stmt=True)`，value 是 `Literal(label_num, "INTEGER")`。

### 6.7 CALL

`parse_call`（`:4290`）：名字（可含空格，`:4297-4299`）→ 参数列表。参数元素处理顺序：

1. `*label` 交替返回 → `alternate_return_labels`（`:4309-4322`）。
2. **关键字参数 `NAME = expr`** 必须在 `parse_expression` 之前识别，否则会被吞成
   `BinaryOp("=",...)`（`:4323-4338`）；记录 `(name_lower, arg_index)`。
3. 其余用 `parse_expression`（`:4341`）。

### 6.8 I/O

`parse_io`（`:5515`）按 `io_type` 分派到五个子解析器：

| io_type | 子解析器 | 位置 |
|---|---|---|
| PRINT | `_parse_print_stmt` | `:5533` |
| INQUIRE | `_parse_inquire_stmt` | `:5573` |
| READ/WRITE | `_parse_read_write_stmt` | `:5605` |
| OPEN/CLOSE | `_parse_open_close_stmt` | `:5689` |
| REWIND/BACKSPACE/ENDFILE | `_parse_file_position_stmt` | `:5719` |

specifier 值由 `_parse_io_specifier_value`（`:5791`）配 `spec_map`（`:5793-5801`）写入；
INQUIRE 用 `_parse_inquire_specifier_value`（`:5882`）+ `_assign_inquire_spec`（`:5921`）配另一张 `spec_map`（`:5925-5951`）。
**两处 `spec_map` 拼写不同**：如 `"FORM"` 在 OPEN 路径映射到 `form`，在 INQUIRE 路径映射到 `form_var`。

要点：

- 括号内首参无 `unit=` 时按位置填 `io.unit`（`:5662-5666`、`:5578-5586`）。
- `FMT=<int>` 被**特判**为格式标号而非格式值（`:5852-5854`）。
- 字符串值的引号保留策略按消费方契约分三类：`file`/`name`/`fmt` 保留，其余去外层引号
  （`:5833-5835`）。
- 字符表达式 specifier（`_CHAR_EXPR_IO_SPECS`，来自 `src/io_specifiers.py`）的裸标识符记成
  `{"__type__":"Identifier",...}`（`:5866-5873`）。
- `_io_list` 由 `_parse_io_list`（`:5978`）解析，含 implied-DO 与"括号是 I/O 分组还是表达式"的
  判据（下一个运算符优先级 > 0 则回退当表达式，`:6001-6011`）。

### 6.9 FORMAT

`parse_format`（`:6122`）：把该行剩余 token 的 `value` 全部拼接；**相邻 STRING_LIT 之间补一个空格**
（`:6137-6140`），以免 `'abc' 'def'` 变成转义引号。`items` 不填。

---

## 7. 标签、续行、固定/自由格式在 parser 层的处理

### 7.1 语句标号

parser 接受两类前导标号 token：固定格式的 `LABEL` 与自由格式的 `INTEGER_LIT`。
消费点：顶层 `_parse_top_level_label`（`:351`）、`_parse_remaining_into_body`（`:628`）、
`_parse_do_body`（`:774`）、`parse_module`（`:1435`）、`_consume_stmt_label`（`:2135`，供块体使用）。

**`_parse_statement_inner` 只吸收 `TokenKind.LABEL`**（`:2314`），不吸收 `INTEGER_LIT`——
块体里的 `INTEGER_LIT` 标号由调用方先经 `_consume_stmt_label` 消费。

标号语义分歧在 `_attach_label_and_name`（`:740-762`）处理（DO 的终止标号 vs 语句标号），
`_attach_label`（`:2145`）在 list 结果上给每个元素挂同一个 label。

`_parse_remaining_into_body` 遇到**带标号但 parse_statement 返回 None** 的语句（如 `99 END PROGRAM`）
会合成一个带 label 的 `CONTINUE` 作为 GOTO 目标（`:642-649`）。

### 7.2 空格不敏感（固定格式）

固定格式里空格在名字内部无意义。parser 有**四个重建点**：

1. `_read_spaced_name`（`:900`）：读 SUBROUTINE/FUNCTION 名与哑元名。
2. `_merge_ident_name`（`:4176`）：赋值/调用目标名。
3. `parse_call` 内联循环（`:4297-4299`）。
4. `_reassemble_spaced_keyword`（`:2106`）：把连续 IDENTIFIER 合成 KEYWORD（`C O N T I N U E`），
   并在 `_parse_statement_inner` 里触发（`:2330`）。

另有 `_split_statement_keyword`（`:2382`）+ `_backtrace_keyword_statement`（`:2401`）处理
"关键字与名字被无空格拼接"（如 `DIMENSIONNUMS(2)`）的回溯。

### 7.3 续行与格式本身

**在 lexer**，不在 parser：固定格式第 6 列（`src/lexer/lexer.py:207`）、
自由格式 `&`（`:282`）、`free_format` 分派（`:123`）。parser 只见逻辑行。

### 7.4 构造名（F90 `name:`）

`_try_parse_construct_name`（`:301`）预读 IDENTIFIER + `:`，否则**还原位置**。
目前只有 `DoLoop.construct_name` 会接收它（`:760-761`）。

---

## 8. 错误恢复策略

| 机制 | 位置 | 行为 |
|---|---|---|
| 单元级隔离 | `_try_parse_unit` `:593` | 捕获 `ParseError`，记 `self.errors`，发诊断，`skip_to_eol()`，返回 `None` |
| 语句级跳过 | `_parse_keyword_statement` 末尾 `:2217-2220` | 未知关键字：`advance()` + `skip_to_eol()`，返回 None |
| 顶层跳过 | `parse` `:574-575` | `parse_statement` 返回 None 时 `advance()` |
| body 级跳过 | `_parse_remaining_into_body` `:650` | stmt 为 None 时 `skip_to_eol()`（有 label 则补 CONTINUE） |
| 块体防死循环 | `_parse_if_statement` `:4829-4835` | 未知/构造名语句：`skip_to_eol()` |
| 括号块跳过 | `_skip_paren_block` `:6021`、`_skip_allocate_unknown` `:4582` | 平衡跳过 / 跳到下个 `,` 或 `)` |
| 顶层文件级 | `src/steps/step3_parse.py:102-107` | 顶层 `ParseError` 不致命：`units=[]`、记 error |
| 读文件错误 | `src/steps/step3_parse.py:139-146` | 预处理失败 → status `"error"`，不解析 |

`self.errors`（非致命）与 `DiagnosticCollector`（结构化，`E010`）是**两条并行**的错误通道。

---

## 9. `parse.json` 落盘格式总结

- **每次运行的整批** 落一个 `parse.json`（`src/steps/step3_parse.py:208`），顶层是
  `{"step":"parse","files":[...]}`；**不是每文件一个 json**。
- 文件层级：`files[i]` 是"每文件结果"，内部 `units` 是该文件的顶层程序单元列表。
  `id` / `source_path` / `flags` 标识文件来源（`src/steps/step3_parse.py:158-161`）。
- 判别器：`__type__`（类名，字符串）+ `node_type`（NodeType 整数快照）见 §1.6。
- 字段命名：dataclass 字段名**原样**输出（snake_case）；`node_type` 转成整数，其余枚举（若有）不转换
  （`src/steps/step3_parse.py:42-45`）。
- dataclass 的**动态属性**（如 `loop_name`）也会输出（`src/steps/step3_parse.py:56-68`）。
- 无缩进写出（`src/pipeline_utils.py:68-79`）。
- 并行解析用 `multiprocessing.Pool.imap`，**结果按输入顺序收集**以保证与串行字节一致
  （`src/steps/step3_parse.py:186-197`）。

---

## 10. 不确定 / 矛盾点（需人工裁定）

以下均为**代码可支持的事实**，但要么与注释/常识相左，要么像缺陷，供后续核对：

1. **`__type__` 不是 NodeType**。任务描述与代码不符：`__type__` 是类名（`src/steps/step3_parse.py:39`），
   `node_type` 才是整数（`:42-45`）。已在 §1.6 说明。
2. **13 个 `NodeType` 值无任何生产者**（§2 表）：`DO_WHILE`、`ASSIGNED_GOTO`、`READ`、`PRINT`、
   `OPEN`、`CLOSE`、`REWIND`、`BACKSPACE`、`ENDFILE`、`INQUIRE`、`ENTRY`、`INTRINSIC_CALL`、`STRING_CONCAT`。
   `IoStatement.__post_init__` 的「overridden by io_type」注释（`src/ast_nodes.py:536`）**注释云云，代码未证实**。
3. **`_KEYWORD_DISPATCH` 里 `"COMMON": "parse_common"  # returns list; callers must handle`**
   （`src/parser/parser.py:6222`）**注释云云，代码未证实**：`parse_common` 返回
   `Optional[Declaration]`（`:3316`、`:3347-3348`），额外块进 `_pending_decls`。
4. **`_parse_indexed_target` 的 `dict` 分支可能是死码**（`src/parser/parser.py:4284-4285`）：
   该处 `target` 只可能是 dataclass 实例（`ArrayRef`/`MemberAccess`/`SubstringRef`）或
   `__type__ == "MemberArrayRef"` 的 dict，而判据是 `target.get("__type__") == "ArrayRef"`，
   两者都不满足。据此，**裸 `f(x)` 语句会落成 `ArrayRef` 而非 `FunctionCall`**（该分支是唯一的转换点）。
   `待确认`：是否有其他调用点让 `target` 真是 `ArrayRef` dict。
5. **`_parse_multi_dim_range` 与 `_parse_paren_call_or_ref` 有大量重复代码**（`src/parser/_expr_mixin.py:241-282` vs `:286-319`），
   两者对裸 `:` 的处理一致，但对"裸标量维"都伪造 `1`（`:279-280`、`:316-317`）。是否应合并 `待确认`。
6. **`parse_expression` 的 `_PREC` 含 `"="`（优先级 1）**（`src/parser/_expr_mixin.py:90`），
   意味着 `=` 可作为二元运算符被表达式解析吞掉；CALL 关键字参数靠**前置识别**规避（`src/parser/parser.py:4323`），
   其它调用 `parse_expression` 的位置若有 `A = B` 形式需自行规避。`待确认`是否有遗漏点。
7. **`ArrayConstructor.items` / `Format.items` / `DataStmt.groups` / `IoStatement.iolength_expr`
   声明了但 parser 未见写入者**（分别 `src/ast_nodes.py:631`、`:542`、`:557`、`:533`）。
8. **`Call.is_intrinsic` / `FunctionCall.is_intrinsic` 字段 parser 从不置 True**
   （`src/ast_nodes.py:370`、`:736`）。何时/由谁设置 `待确认`（可能在后续 pass）。
9. **`parse_literal` 的 OCTAL/BINARY 解析假设 token.value 以 2 字符前缀开头**（`src/parser/_expr_mixin.py:393-398`
   取 `tok.value[2:]`），而 HEX 用 `tok.value[1:]`（`:391`）——前缀宽度假设不一致，`待确认`是否是 lexer 约定的三种不同写法。
10. **`_parse_expression_list` 与 `_parse_paren_call_or_ref` 对段下界用 `None`，但同时另有一处伪造 `1`**
    （`:279-280`、`:316-317`）；语义正确性依赖 lowering 用数组自身下界解析 `None`（`:251-255` 注释）。
    本层不做终局裁定。

---

### 附：最常用入口速查

| 目的 | 调用 |
|---|---|
| 文本 → AST 对象 | `FortranParser(FortranLexer(text, path, free).tokenize(), path).parse()` |
| 文本 → JSON dict | `src.steps.step3_parse.parse_file(text, path, free_format)` |
| 整批 → `parse.json` | `src.steps.step3_parse.run_parse(work_dir)` |
| 便捷 tokenize | `src.lexer.lexer.tokenize(text, path, free_format)` |
