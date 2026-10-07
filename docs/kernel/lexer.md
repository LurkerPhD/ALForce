# 词法层（Lexer）逐行开发设计文档

> 覆盖范围：`src/lexer/lexer.py`（894 行，本文所有行号均以该文件为准）及其调用方
> `src/steps/step2_preproc.py`、`src/steps/step3_parse.py`、`src/pipeline_utils.py`、
> `src/passes/module_use_pass.py`。
>
> **纪律声明**：本文结论只来自代码本身（类型定义、函数体、分支、常量表）与实测运行。
> docstring/注释仅用于定位，不作为事实依据；只能由注释支撑的结论会显式标注
> 「注释云云，代码未证实」。每条论断都附 `相对路径:行号`。
>
> 阅读对象：完全不了解本项目的 agent。读完应能照第 17 节重放出词法层全部功能。

---

## 1. 定位与上下游

词法层是管线的最底层文本→token 环节：

```
源文件文本 .f/.f90
   │  (读取 + 预处理：include 内联、固定格式续行拼接、tab 展开、列 72 截断)
   ▼
step2_preproc.preprocess_file()  →  preproc.json["files"][i]["preprocessed_text"]
   │
   ▼
step3_parse._parse_file_worker()  →  parse_file(text, path, is_free)
   │
   ▼
FortranLexer(text, source_file, free_format).tokenize()  →  List[Token]
   │
   ▼
FortranParser(tokens, source_file).parse()  →  AST
```

- 生产路径的输入**不是原始文件文本**，而是 step2 预处理后的 `preprocessed_text`
  （`src/steps/step2_preproc.py:752-753`，被 `src/steps/step3_parse.py:148` 取出）。
- 另有一条**旁路**：`src/passes/module_use_pass.py:1279-1281` 与 `:1634-1635`
  直接把**原始文件文本**（`open(path).read()`）喂给 `FortranLexer`，不经 step2。
  **这是理解本文的关键**：lexer 内部自带的固定格式续行/注释逻辑主要是为这条旁路
  准备的；生产路径上这些工作已经由 step2 做过一遍。

---

## 2. 公共 API

### 2.1 模块级函数

| 项 | 值 | 出处 |
|---|---|---|
| 名称 | `tokenize` | `src/lexer/lexer.py:890` |
| 签名 | `tokenize(source: str, source_file: str = "", free_format: bool = False) -> List[Token]` | `:890-893` |
| 行为 | 构造 `FortranLexer(source, source_file, free_format)` 并调用其 `tokenize()` | `:892-893` |

### 2.2 类 `FortranLexer`

| 项 | 值 | 出处 |
|---|---|---|
| 定义 | `class FortranLexer` | `:104` |
| 构造 | `__init__(self, source: str, source_file: str = "", free_format: bool = False) -> None` | `:107` |
| 方法 | `tokenize(self) -> List[Token]` | `:117` |

构造参数逐项：

| 参数 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `source` | `str` | 无（必填） | **整份源文本**（不是路径）。lexer 自己按 `"\n"` 切行（`:135`、`:284`） |
| `source_file` | `str` | `""` | 仅作标签，原样写进每个 `Token.source_file`；lexer 不用它做任何判断 |
| `free_format` | `bool` | `False` | 格式开关，见第 6 节 |

实例属性（`__init__`，`:108-115`）：

| 属性 | 初值 | 用途 |
|---|---|---|
| `self.source` | `source` | 源文本 |
| `self.source_file` | `source_file` | 标签 |
| `self.free_format` | `free_format` | 分支开关 |
| `self.pos` | `0` | 声明并重置（`:120`），**tokenize 过程中从未被读取** |
| `self.line` | `1` | 当前物理行号；驱动 `Token.line` |
| `self.col` | `1` | 当前列；仅在 `_tokenize_line` 由 `base_col + i` 逐 token 计算 |
| `self.tokens` | `[]` | 输出缓冲 |
| `self._continuation` | `False` | **死字段**：`:115` 赋值后全仓库无任何读取（已 grep 全 `src/`，仅 `:115` 与 `:201/:207` 的同名不同物函数） |

### 2.3 返回值与异常

- 返回 `List[Token]`，**末尾必定追加一个 `TokenKind.EOF`**（`:128`），其
  `line=self.line`、`col=self.col`、`value=""`。
- **不抛任何异常**。全文件无 `raise`、无 `try`。非法输入一律降级为
  `DELIMITER` token 或静默截断（见第 14 节）。
- 不产生 `Diagnostic`：`src/lexer/lexer.py` 未 import 任何诊断设施。

---

## 3. `TokenKind` 枚举（全量，逐字段）

定义于 `:18-35`，用 `auto()` 自动编号，声明顺序即整数值 1..17：

| # | 成员 | 由谁产生 |
|---|---|---|
| 1 | `KEYWORD` | `_lex_identifier`（`:446`、`:456`）、`_emit_keyword_split`（`:579-580`） |
| 2 | `IDENTIFIER` | `_lex_identifier`（`:463`）、`_emit_keyword_split`（`:593-594`） |
| 3 | `INTEGER_LIT` | `_lex_number`（`:803`）、`_emit_keyword_split` 的 DO 标签（`:587-588`） |
| 4 | `REAL_LIT` | `_lex_number`（`:801`） |
| 5 | `DOUBLE_LIT` | `_lex_number`（`:799`） |
| 6 | `COMPLEX_LIT` | **从不产生**（已 grep 全仓库：只在 `:24` 出现） |
| 7 | `STRING_LIT` | `_lex_string_literal`（`:398`） |
| 8 | `HOLLERITH` | `_lex_hollerith`（`:435`） |
| 9 | `HEX_LIT` | `_lex_radix_literal`（`Z`/`X` 前缀，`:616`）、`_lex_string_literal` 的 `'...'X` 后缀（`:396`） |
| 10 | `OCTAL_LIT` | `_lex_radix_literal`（`O` 前缀，`:616`） |
| 11 | `BINARY_LIT` | `_lex_radix_literal`（`B` 前缀，`:616`） |
| 12 | `OPERATOR` | `_lex_operator`（`:683`、`:686`、`:689`、`:692`、`:695`、`:698`、`:700`）、`_lex_dotted_operator`（`:647`、`:661-662`） |
| 13 | `DELIMITER` | `_lex_operator` 的 `(/`、`/)`（`:674`、`:678`）、`_lex_dotted_operator` 的裸 `.`（`:666`）、`_lex_delimiter`（`:706`） |
| 14 | `LABEL` | **仅固定格式** `_tokenize_fixed_format`（`:187`） |
| 15 | `CPP_DIRECTIVE` | 两个格式分支的列 1 `#`（`:168-170`、`:313-315`） |
| 16 | `EOL` | 固定格式（`:171-172`、`:202`）、自由格式（`:280`、`:316-317`） |
| 17 | `EOF` | `tokenize`（`:128`） |

> 注意：`LABEL` 只在固定格式产生。自由格式的语句标号是普通 `INTEGER_LIT`，
> parser 侧两者同等对待（`src/parser/parser.py:353`、`:628`、`:774`）。

---

## 4. `Token` 数据结构（逐字段）

`@dataclass`，定义于 `:38-47`：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `kind` | `TokenKind` | 无 | token 类别，见第 3 节 |
| `value` | `str` | 无 | 词面（lexeme）。**大小写规范化因 kind 而异**，见第 5.3 与第 11 节 |
| `line` | `int` | `0` | 1-based 物理行号；固定格式按物理行自增，自由格式为逻辑行的**最后**一个物理行（见第 8 节） |
| `col` | `int` | `0` | 1-based 列号，计算式为 `base_col + i`（`src/lexer/lexer.py:719`）；**有系统性偏移，见第 15.1** |
| `source_file` | `str` | `""` | 构造参数原样透传 |

`__repr__`（`:46-47`）格式为
`Token(<KIND>, '<value>', line=<line>, col=<col>)`。

---

## 5. 硬编码常量表（全量列举）

### 5.1 `FORTRAN_KEYWORDS`（`:52-93`）

一个 `set[str]`，**全部大写**。成员按注释分组的完整清单：

```
PROGRAM SUBROUTINE PROCEDURE FUNCTION BLOCK DATA END MODULE USE CONTAINS
INTERFACE RECURSIVE
INTEGER REAL DOUBLE PRECISION COMPLEX LOGICAL CHARACTER DOUBLECOMPLEX
DOUBLEPRECISION TYPE SEQUENCE KIND LEN BYTE
DIMENSION PARAMETER IMPLICIT NONE EXTERNAL INTRINSIC SAVE COMMON EQUIVALENCE
ENTRY POINTER TARGET ALLOCATABLE OPTIONAL INTENT PUBLIC PRIVATE VOLATILE
NAMELIST STRUCTURE RECORD
IF THEN ELSE ELSEIF ENDIF DO WHILE ENDDO CONTINUE CYCLE EXIT GOTO GO TO
ASSIGN PAUSE SELECT DEFAULT ENDSELECT WHERE ELSEWHERE ENDWHERE FORALL
ENDFORALL RETURN STOP CALL
READ WRITE PRINT OPEN CLOSE REWIND BACKSPACE ENDFILE INQUIRE FORMAT
IN OUT INOUT ONLY OPERATOR ASSIGNMENT RESULT PURE ELEMENTAL STAT ALLOCATE
DEALLOCATE NULLIFY ASSOCIATED PRESENT
UNIT FMT REC END ERR IOSTAT FILE STATUS ACCESS FORM RECL BLANK POSITION
ACTION DELIM PAD ADVANCE NML NEXTREC EOR ROUND IOMSG
TRUE FALSE
EQ NE LT LE GT GE NOT AND OR EQV NEQV
```

该集合内的字面重复（`set` 会去重，但源码里确实写了多遍）：
`DATA`（`:56` 与 `:63`）、`END`（`:56` 与 `:82`）、`ELSE`（`:67` 内连写两次）、
`NAMELIST`（`:65` 与 `:92`）。

**值得注意的缺席/形态**（这些会直接影响词法结果）：

- 无 `SUBMODULE`、`BLOCKDATA`、`ENDBLOCK`、`ASSOCIATE`、`ENDPROCEDURE`、
  `ENDMODULE` 等合并式拼写 → 它们会落到 `IDENTIFIER`。
- `DOUBLEPRECISION` / `DOUBLECOMPLEX` 有合并拼写；词法层**不会**把
  `DOUBLE PRECISION` 两词合并成一个 token（合并逻辑只把**关键字+关键字**或
  **关键字拆分段**拼起来，见第 11 节；`DOUBLE` 本身已是关键字，遇到下一个
  关键字段时 `_extend_identifier_merge` 会走到 `next_word.upper() in FORTRAN_KEYWORDS → j=j2`
  分支把它拼成 `DOUBLEPRECISION`，实测成立）。
- 点号形式（`.TRUE.` `.AND.` 等）是 `OPERATOR`，而**无点**形式
  （`TRUE` `AND` …）是 `KEYWORD`，两者都在该集合/`_lex_dotted_operator` 里各有一份表。

### 5.2 `SOFT_KEYWORDS`（`:96-101`）

`{IN, OUT, INOUT, STAT, END, ERR, UNIT, FMT, REC, FILE, STATUS, ACCESS, FORM,
RECL, BLANK, POSITION, ACTION, DELIM, PAD, ADVANCE, NML, CASE}`。

**唯一用途**：`_finalize_identifier_word`（`:553-563`）里的**回滚判据** ——
仅当合并后的词不是关键字、且合并前的首段属于 `SOFT_KEYWORDS` 时，撤销合并、
按原样发 `IDENTIFIER`。实测 `case default` → `IDENTIFIER 'case'` + `KEYWORD 'DEFAULT'`。

### 5.3 其它内联常量

| 常量 | 值 | 位置 | 用途 |
|---|---|---|---|
| 固定格式注释标记 | `"Cc*"` | `:145` | 列 1 ∈ 该集合 → 整行注释 |
| 续行跳过标记 | `"Cc*!#"` | `:222` | `_next_is_fixed_continuation` 扫描时跳过的行首字符 |
| 列 6 空白判据 | `" 0\t"` | `:226` | 列 6 ∉ 该集合 → 续行 |
| 列 6 续行判据（step2） | `(' ', '0', '\t')` | `step2_preproc.py:342` | 同上，另一处实现 |
| `KNOWN_DOTTED_OPS` | `.EQ. .NE. .LT. .LE. .GT. .GE. .NOT. .AND. .OR. .EQV. .NEQV. .TRUE. .FALSE.` | `:626-630` | 无空格点算子 |
| `_OP_NAME_TO_DOTTED` | 上表去掉点号 → 规范点形式 | `:632-638` | 带空格点算子（`. AND .`） |
| BOZ 前缀 | `("Z","X")→HEX_LIT`，`("O",)→OCTAL_LIT`，`("B",)→BINARY_LIT` | `:733-737` | 试序固定 |
| 单字符算子集 | `"+-*/=<>"` | `:680` | 不属于此则返回 `None` |
| 列 72 | `_FIXED_FORM_COL_WIDTH = 72` | `step2_preproc.py:17` | 截断宽度（**lexer 内不存在此常量**） |

---

## 6. 两种源格式的判定与差异

### 6.1 谁决定 `free_format` —— 决策链（代码依据）

lexer **自己不判定格式**，只接受布尔量。判定发生在三个地方：

1. **`step2`（生产路径的权威）**：`_is_fixed_format(filepath)`
   （`src/steps/step2_preproc.py:51-106`）：
   - 扩展名 ∈ `{.f90,.f95,.f03,.f08,.F90,.F95,.F03,.F08}` → **默认自由格式**，
     但再读文件内容做启发式：若发现某行首字符 ∈ `Cc*` 且该行首词不是
     Fortran 的 C 开头关键字（`_FORT_C_KEYWORDS`，`:65-66`）也不是
     `name:CONSTRUCT` 形式（`:83-93`），则**判为固定格式**返回 `True`（`:95`）。
     否则返回 `False`（自由）。
   - 其它扩展名（`.f/.for/.f77/.F/...`）→ 直接 `True`（固定）。
   - 读文件失败（`OSError`）→ 打印 `[WARN]` 到 stderr，按扩展名默认走（`:96-103`）。
   - 结果写入 `preproc.json` 的 `"format"` 键：`"fixed" if is_fixed else "free"`
     （`step2_preproc.py:760`）。

2. **`step3`（消费该键）**：`_parse_file_worker`（`src/steps/step3_parse.py:150-156`）：

   ```
   fmt = finfo.get("format", "")
   fmt == "fixed" → is_free = False
   fmt == "free"  → is_free = True
   否则           → is_free = source_path.endswith((".f90",".F90",".f95",".F95",".f03",".F03",".f08",".F08"))
   ```

   然后把 `is_free` 传给 `parse_file(text, source_path, is_free)`（`:158`），
   后者构造 `FortranLexer`（`:90`）。

3. **`module_use_pass`（旁路，只看扩展名）**：
   `is_free_format(path)`（`src/pipeline_utils.py:181-183`），判据是
   扩展名 ∈ `FREE_FORMAT_EXTENSIONS`（`pipeline_utils.py:173`，即 `.f90/.f95/.f03/.f08`
   及大写变体）。**不做内容启发式** —— 所以一个 `.f90` 扩展名但固定格式布局的文件，
   在这条旁路上会被当自由格式词法化（与 step2 结论可能不一致）。
   `src/passes/module_use_pass.py:1280`、`:1634`。

### 6.2 两格式的逐项差异

| 维度 | 固定格式（`free_format=False`） | 自由格式（`free_format=True`） | 出处 |
|---|---|---|---|
| 入口分支 | `_tokenize_fixed_format` | `_tokenize_free_format` | `:123-126` |
| 切行 | `source.split("\n")` | `source.split("\n")` | `:135`、`:284` |
| 空行 | 跳过并 `line += 1` | 跳过并 `line += 1`，**且保留 pending buffer** | `:140-142`、`:296-298` |
| 整行注释 | 列 1 ∈ `"Cc*"` → 跳过（`:145-147`）；另：列 1 `!` 由 `_strip_fixed_inline_comment` 切成空串（`:229-273`） | `stripped.startswith("!")` → 跳过 | `:301-303` |
| 行内注释 | `!` 由 `_strip_fixed_inline_comment` 剥离（感知字符串与 Hollerith） | `!` 由 `_remove_inline_comments` 剥离（感知字符串与双写引号） | `:176`、`:322` |
| 标签字段 | 列 1-5，`line[:5].strip().isdigit()` → `LABEL` token | 无独立标签字段；标号是普通 `INTEGER_LIT` | `:185-187` |
| 语句字段 | `line[6:]`（列 7+）；`len(line) < 7` 时空串 | 整行（`strip()` 后） | `:192-195`、`:290` |
| 列 72 截断 | **lexer 不做**（注释云云「preprocessor has already joined」，代码未证实于 lexer 内）；由 `step2._normalize_fixed_lines` 的 `truncate_at=72` 完成 | 无 | `:190-191`、`step2_preproc.py:397-418` |
| tab 展开 | **lexer 不做**；由 `step2._expand_fixed_form_tabs` 完成（ifort 每 tab 计 1 字符；gfortran 列 1-6 内 tab 把下一字符推到列 7） | 无特殊处理；`_tokenize_line` 用 `.lstrip()` 和 `isspace()` 跳空白 | `:177-182`、`step2_preproc.py:252-317` |
| 续行 | 列 6 ∉ `" 0\t"` 的下一非注释行 → 不发给句 EOL（`:201-202`、`:206-227`） | 行尾 `&` 续接、下一行首 `&` 恢复（`:333-341`） | 见第 8 节 |
| `#` 行 | 列 **1**（`raw_line[0] == "#"`）→ `CPP_DIRECTIVE` 整行；列 > 1 的 `#` 不是指令 | `stripped.startswith("#")`（即 lstrip 后列 1）→ `CPP_DIRECTIVE` 整行 | `:167-174`、`:312-319` |
| EOL 的 col | `72` | `1`（但 `CPP_DIRECTIVE` 后的 EOL 是 `72`） | `:202`、`:280`、`:317` |
| `LABEL` token | 可能 | 不可能 | 第 3 节 |
| DO 标签拆分 | 两格式共用 `_lex_identifier`→`_emit_keyword_split`，不区分格式 | 同左 | `:459`、`:565-596` |

> **实测固定格式的列 1 `#`**：`printf '#!/usr/bin/env\n#ifdef X\n...\n#endif\n'` 得到
> 三个 `CPP_DIRECTIVE` token（值分别是 `#!/usr/bin/env`、`#ifdef X`、`#endif`），
> 各带一个 `EOL`。**列 1 不是 `#` 时**（例如前面有 6 个空格）得到
> `DELIMITER '#'` + `IDENTIFIER 'ifdef'` + `IDENTIFIER 'X'` —— 即列 1 判据是硬边界。

### 6.3 固定格式的 tab 与列 72 细节（在 step2，非 lexer）

文档要求覆盖 tab/列 72，故列出其代码依据：

- `_expand_fixed_form_tabs(line, fc, truncate_at)`（`step2_preproc.py:252-301`）：
  逐字符推进 `col`；遇 `\t` 调 `_expand_fixed_tab`（`:304-317`）：
  - 在字符串字面量内：保留 `\t` 字符本身，但列号仍推进（gfortran 且 `col<=6` 时跳到 7，否则 `col+1`）。
  - 非字符串、`fc == "gfortran"` 且 `col <= 6`：写入 `7 - col` 个空格，返回 `col = 7`。
  - 否则：写 1 个空格，`col += 1`（等价于 ifort 每 tab 计 1 字符）。
  - `truncate_at` 非 0 且 `col > truncate_at` → 截断（`:282-283`）。
- `_normalize_fixed_lines`（`:397-418`）：`#` 行**完全不处理**（`:406-408`）；
  以 `$` 结尾的行（VMS 终止符）去掉 `$` 且**不截断**（`:409-412`）；否则用
  `truncate_at=72` 展开（`:414-415`）。
- `_join_fixed_format`（`:456-498`）：把物理行拼成逻辑行；列 6 非 `" 0\t\t"` 之一
  即为续行（判据在 `:342`，实际元组是 `(' ', '0', '\t')`）；空行与注释行**跳过但不打断链**；
  `#` 行**独立成行并终止续接链**（`:484-488`）。返回时每行补 `'\n'`（`:498`）。

---

## 7. 固定格式词法流程（`_tokenize_fixed_format`，`:133-204`）

按物理行循环（`for idx, raw_line in enumerate(lines)`，`:138`）：

1. `self.col = 1`（`:139`）。
2. `raw_line.strip()` 为空 → `line += 1`，`continue`（`:140-142`）。
3. `raw_line[0] in "Cc*"` → 注释行，`line += 1`，`continue`（`:145-147`）。
4. `raw_line[0] == "#"` → 发 `CPP_DIRECTIVE`（值 = `raw_line.rstrip("\n")`）
   + `EOL`（col=72），`line += 1`，`continue`（`:167-174`）。
5. `line = self._strip_fixed_inline_comment(raw_line)`（`:176`）—— 剥离行内 `!`。
6. 标签：`label_str = line[:5].strip()`；`label_str.isdigit()` → 发 `LABEL`
   （值 = 数字串，col=1）（`:185-187`）。
7. 语句文本：`stmt_text = line[6:]`（`len(line) >= 7`），否则 `""`（`:192-195`）。
8. `stmt_text` 非空 → `self._tokenize_line(stmt_text, start_col=7)`（`:198`）；
   且当 `not self._next_is_fixed_continuation(lines, idx, n)` 时补发
   `EOL`（值 `"\n"`，col=72）（`:201-202`）。
9. `line += 1`（`:204`）。

### 7.1 `_next_is_fixed_continuation`（`:206-227`）

```
scan_idx = idx + 1
while scan_idx < n:
    scan_line = lines[scan_idx]
    if scan_line and scan_line[0] in "Cc*!#":   # 注释/预处理行，透明跳过
        scan_idx += 1; continue
    return len(scan_line) >= 6 and scan_line[5] not in " 0\t"
return False
```

要点（代码事实）：

- **只跳过行首为 `Cc*!#` 的行**；`scan_line` 为空串时 `if scan_line` 为假 → 落入
  `return len(...) >= 6 and ...` → `len("") >= 6` 为 False → 返回 `False`。
  **即：空行会打断固定格式续行判定**。实测
  `"      X = 1\n\n     2 CONTINUE\n"` → `X = 1` 后立即发 `EOL`，
  下一行 `CONTINUE` 作为独立语句（与自由格式「空行不打断」相反，第 8 节）。
- 列 6 判据是 `not in " 0\t"`，故列 6 为 `&` 也算续行（实测 `"      X = 1\n     &2\n"`
  → 不发给句 EOL，`2` 并在同一逻辑语句里）。

### 7.2 `_strip_fixed_inline_comment`（`:229-273`）

单趟扫描，带三个状态：

- `in_string` / `sq`：单/双引号字面量；`''` 双写引号成对跳过（`:239-240`）。
- 引号外遇 `!` → 记 `comment_pos` 并 `break`（`:248-250`）。
- 遇数字：先吃完整数字段，若**数字段前一字符不是 `*`** 则跳过其后的 ` \t`
  （`:260-262`，固定格式空白不显著，`4 HRCOV` ≡ `4HRCOV`），再看是否 `H/h`
  → 是则跳过 `count` 个 Hollerith 字符（不检查其中的 `!`）（`:263-268`）。
  **数字前是 `*` 时不做此路径**（`:260`），避免把 `CHARACTER*3 hols` 当 Hollerith。
- 返回 `line[:comment_pos]` 或原 `line`（`:271-273`）。**不 rstrip**（与自由格式的
  `_remove_inline_comments` 不同，后者 `:374` 有 `.rstrip()`）。

---

## 8. 自由格式词法流程（`_tokenize_free_format`，`:282-345`）

状态：`buffer = ""`（`:285`）累积当前逻辑行。

逐物理行（`for raw_line in lines`）：

1. `self.col = 1`（`:288`）；`stripped = raw_line.strip()`（`:290`）。
2. `stripped` 为空 → `line += 1`，`continue`（**buffer 保留**，`:296-298`）。
3. `stripped.startswith("!")` → `line += 1`，`continue`（`:301-303`）。
4. `stripped.startswith("#")` → 发 `CPP_DIRECTIVE`（值 = `raw_line.rstrip("\n")`）
   + `EOL`（col=72），`line += 1`，`continue`（`:312-319`）。
5. `cleaned = self._remove_inline_comments(stripped)`（`:322`）。
6. `trailing = cleaned.endswith("&")`（`:333`）—— **在剥前导 `&` 之前算**。
7. `if stripped.startswith("&"): cleaned = cleaned[1:]`（`:334-335`）。
8. `if trailing: buffer += cleaned[:-1]`（`:336-337`）；
   `else: buffer += cleaned; self._flush_free_line(buffer); buffer = ""`（`:338-341`）。
9. `line += 1`（`:342`）。
10. 循环结束：`if buffer: self._flush_free_line(buffer)`（`:344-345`）。

`_flush_free_line(buffer)`（`:277-280`）：`self._tokenize_line(buffer)` 后追加
`EOL`（`"\n"`，`line=self.line`，`col=1`）。

**关键后果（实测）**：所有 token 的 `line` 都是**逻辑行最后一行**的物理行号，
且 `col` 从拼接后 buffer 的**下标 1** 重新起算。例：

```
x = 1 + &        (物理行 1)
    2            (物理行 2)
```

实测 token 全部 `L2`（`x` 也是 L2），`col` 依次为 1,3,5,7,9 —— 与物理行 2 无关。
这是**重放时必须复刻的行为**，不是 bug 也不是巧合。

`_remove_inline_comments`（`:347-374`）：与 `_strip_fixed_inline_comment` 同类，
但**不识别 Hollerith**，遇 `''` 双写把两个字符都 append（`:358-361`），
末尾 `"".join(result).rstrip()`（`:374`）。

**自由格式空白行不断续行**（`:296-298` 的 buffer 保留），实测
`"x = 1 + &\n\n    2\n"` 中 `2` 并入同一逻辑语句，`EOL` 在物理行 3。

---

## 9. 行内 tokenizer：派发顺序（`_tokenize_line`，`:709-759`）

```
text = text.lstrip(); if not text: return
i = 0; line = self.line; base_col = start_col
while i < len(text):
    c = text[i]; col = base_col + i
    c.isspace()                       → i += 1; continue
    c in "'\""                        → _lex_string_literal
    c.isdigit()                       → _lex_hollerith; 若返回非 None → continue
    Z/X → HEX, O → OCTAL, B → BINARY  → _lex_radix_literal（试序固定，见 5.3）
    c.isdigit() 或 (c=='.' 且下一字符是数字)
                                      → _lex_number
    c.isalpha() 或 c == "_"           → _lex_identifier
    _lex_dotted_operator（c == '.' 时必定返回非 None）
    _lex_operator（c ∈ "+-*/=<>" 或 `(/`、`/)`）
    _lex_delimiter（兜底，永不返回 None）
```

**顺序即语义**：

- Hollerith **先于** radix、number：所以 `4HAB"C` 是 `HOLLERITH` 而不是数字+字符串（实测）。
- radix **先于** number/identifier：所以 `B'1010'` 是 `BINARY_LIT`（实测）；
  但 `Z FF`（无引号）→ `IDENTIFIER 'Z'` + `IDENTIFIER 'FF'`（实测，radix 要求前缀后紧跟引号，`:607`）。
- 字符串 **先于** 一切（除空白）。
- `_lex_delimiter` 是兜底，任何未被前面收走的字符都变成一个 `DELIMITER`。
  实测：`;` → `DELIMITER ';'`（parser 在 `src/parser/parser.py:292-293` 把 `;` 当语句分隔），
  `%` → `DELIMITER '%'`（`src/parser/parser.py:3013` 注释：冒号是 `DELIMITER` 不是 `OPERATOR`）。

---

## 10. 字面量处理（逐类）

### 10.1 字符串 `_lex_string_literal`（`:378-399`）

| 行为 | 代码 |
|---|---|
| 取起始引号 `quote = text[i]`（单或双） | `:380` |
| 逐字符找同引号 | `:381-388` |
| 双写引号 `''`/`""` 视为转义，跳过 2 个字符 | `:384-386` |
| `str_val = text[i:j+1]`（**含两端引号**） | `:389` |
| 引号后跳空白后若为 `X/x` → 发 `HEX_LIT`，值 = `str_val + text[j2]`（只 append 一个字符，中间的空白被丢弃） | `:391-397` |
| 否则发 `STRING_LIT` | `:398` |
| **未闭合**：循环走到 `len(text)`，`str_val` 取到行尾，**不报错**，返回 `j+1`（> 长度） | `:381-399` |

无转义序列（`\n` 等）概念；`!` 在引号内由注释剥离器保护（实测 `'a!b'` 保留）。

### 10.2 Hollerith `_lex_hollerith`（`:401-437`）

仅在 `text[i].isdigit()` 且非 radix/前缀时被调用，返回 `Optional[int]`：

1. 吃连续数字得 `text[i:j]`（`:404-407`）。
2. 若 `i > 0 and text[i-1] == '*'` → `k = j`（**不跳空白**）；否则 `k = j` 后跳过 ` \t`（`:413-418`）。
3. `text[k].upper() == "H"` 才成立，否则返回 `None`（`:419`、`:437`）。
4. `count = int(text[i:j])`；`h_start = k+1`；`h_end = h_start + count`（`:420-422`）。
5. `h_end <= len(text)` → 内容 `text[h_start:h_end]`；否则内容 = 剩余 + 空格补齐
   （**跨行 Hollerith 用空格补足**，`:426-430`）。
6. 值 = `text[i:j] + "H" + content`（**丢掉 count 与 H 之间的空白**，`:434`），
   返回 `h_end`（可能 > `len(text)`，`:436`）。

实测：

| 源 | 结果 |
|---|---|
| `4HRUN`（行尾） | `HOLLERITH '4HRUN '`（补 1 空格） |
| `1H` | `HOLLERITH '1H '` |
| `4HAB"C` | `HOLLERITH '4HAB"C'`（引号是内容，不是字符串起点） |
| `CHARACTER*3 HOL` | `KEYWORD 'CHARACTER'` + `OPERATOR '*'` + `INTEGER_LIT '3'` + `IDENTIFIER 'HOL'`（`*` 守卫生效） |

### 10.3 进制字面量 `_lex_radix_literal`（`:598-617`）

调用点固定试序（`:733-737`）：`("Z","X")→HEX_LIT`，`("O",)→OCTAL_LIT`，`("B",)→BINARY_LIT`。

- `c.upper()` 必须 ∈ `prefix_chars`，否则 `None`（`:604-606`）。
- `text[i+1]` 必须是 `'` 或 `"`，否则 `None`（`:607-608`）。
- 找匹配闭引号；找不到 → `None`（`:611-614`）。
- 值 = `text[i:j+1]`（**含前缀字母与引号**），返回 `j+1`（`:615-617`）。

实测：`Z'FF'` → `HEX_LIT "Z'FF'"`；`O'77'` → `OCTAL_LIT "O'77'"`；
`B'1010'` → `BINARY_LIT "B'1010'"`；`'AB'X` 走字符串后缀路径 → `HEX_LIT "'AB'X"`。

### 10.4 数字 `_lex_number`（`:783-803`）及三个助手

流程：

1. `i, has_dot = _scan_number_prefix(text, start)`（`:787` → `:805-841`）。
2. `i, end_pos, has_d, has_exp = _lex_number_exponent(text, i, False, allow_ws=has_dot)`（`:793` → `:850-874`）。
3. `end_pos = _lex_number_kind(text, i, end_pos)`（`:794` → `:876-886`）。
4. `val = ''.join(c for c in text[start:end_pos] if not c.isspace())`（`:796`）—— **去掉字面量内所有空白**。
5. 分类（`:798-803`）：`has_d` → `DOUBLE_LIT`；`elif has_dot or has_exp` → `REAL_LIT`；
   `else` → `INTEGER_LIT`。

`_scan_number_prefix` 细节：

- 数字直接推进（`:820-822`）。
- 遇到空白时**窥探**下一个非空白字符：只有它是数字、`.` 或 `+-` 才继续吃（`:810-819`），
  否则回退到空白前并 `break`（`:818-819`）。
- 遇到 `.`：若已 `has_dot` → `break`（`:824-825`）；否则窥探 `.` 后：
  - 下一字符是字母且 ∉ `ED` → `break`（`1.AND.` 的 `.` 不吞，`:829-830`）；
  - 下一字符是 `E/D` → 其后再看可选 `+-` 再要求是数字，否则 `break`（`:831-836`）；
  - 通过则 `has_dot = True`，`i += 1`。

`_lex_number_exponent`：

- `allow_ws`（= `has_dot`）为真时才跳过 E/D 前的空白（`:861`）。
- `text[j].upper() ∈ "ED"` 才成立；`E/D` 后可选 `+-`，**必须紧跟数字**（`:862-866`）。
- `D` → `has_d = True`；两者都置 `has_exp = True`；吃后续数字（`:867-873`）。

`_lex_number_kind`：

- 跳 ` \t`（`:879-880`）；下一个字符不是 `_` → 原样返回 `end_pos`（`:881-882`）。
- 是 `_` → 从 `_` 后吃**数字与字母**（`:883-886`，所以 `_8`、`_kind`、`_WP` 都吃），返回新 `end_pos`。

实测：

| 源 | token |
|---|---|
| `1.5D0` | `DOUBLE_LIT '1.5D0'` |
| `1.5E3_8` | `REAL_LIT '1.5E3_8'`（kind 并入 `value`） |
| `0. 0D0` | `DOUBLE_LIT '0.0D0'`（空白被删） |
| `3.1415 92653 D0` | `DOUBLE_LIT '3.141592653D0'` |
| `1.` 后跟字母非 E/D | 只吃成 `INTEGER_LIT '1'`，`.` 另作 `DELIMITER` |

### 10.5 逻辑量与点算子 `_lex_dotted_operator`（`:619-667`）

- `c != "."` → `None`（`:621-623`）。
- 先试规范形式 `.WORD.`（`:640-648`）：`text[i+1].isalpha()` 起，吃到字母/下划线，
  下一字符是 `.`，且 `candidate.upper()` ∈ `KNOWN_DOTTED_OPS` → 发 `OPERATOR`
  （值 = 大写规范形式），返回 `j+1`。
- 再试带空格形式 `. WORD .`（`:649-663`）：跳过 ` \t`，吃字母/下划线段，再跳空白，
  必须遇 `.` 且词 ∈ `_OP_NAME_TO_DOTTED` → 发 `OPERATOR`（规范点形式）。
- 都不成立 → 发 `DELIMITER "."`，返回 `i+1`（`:666-667`，用于 DEC 结构成员访问
  `pt.x` 或范围分隔）。

实测：`.and.` 与 `. AND .` 都得 `OPERATOR '.AND.'`。
**`.TRUE.`/`.FALSE.` 也是 `OPERATOR`，不是 `KEYWORD`**（`:626-638` 两张表都含它们）。

### 10.6 无点逻辑关键字

`TRUE`/`FALSE`/`NOT`/`AND`/`OR`/`EQ`/`NE`/`LT`/`LE`/`GT`/`GE`/`EQV`/`NEQV`
在 `FORTRAN_KEYWORDS` 中（`:87-90`），裸写时是 `KEYWORD`。

### 10.7 复数

**无复数 token 路径**：`COMPLEX_LIT` 从不产生。Fortran 复数常量 `(1.0, 2.0)` 被
词法化成 `DELIMITER '('` + `REAL_LIT` + `DELIMITER ','` + `REAL_LIT` + `DELIMITER ')'`。

---

## 11. 标识符规范化与合并/拆分

### 11.1 规范化规则

| 情形 | 结果 | 出处 |
|---|---|---|
| 命中 `FORTRAN_KEYWORDS` | `KEYWORD`，`value = 大写` | `:446-447`、`:456` |
| 未命中 | `IDENTIFIER`，`value = 原始大小写`（保留下划线，仅删内部空格） | `:463-464`、`:555` |
| 首段是 `SOFT_KEYWORDS` 且合并结果非关键字 | 回滚，`value` 保留原样 | `:557-562` |

**不存在**：小写化、下划线删除、尾随下划线剥离。标识符的大小写归一（若有）在下游
parser/HIR/`AbiTarget.mangle()`，不在此层。

### 11.2 合并（固定格式空白不显著）

`_lex_identifier`（`:439-464`）顺序：

1. 吃 `isalnum() or '_'` 得初段（`:441-443`）。
2. **先整体判关键字**：`text[i:j].upper() in FORTRAN_KEYWORDS` → `KEYWORD`（`:444-448`）。
3. `_extend_identifier_merge(text, i, j)`（`:452` → `:466-516`）：
   - 先 `_full_run_keyword(text, i, j)`（`:485` → `:518-551`）：
     把初段与**后续纯字母段**拼成 `joined`；遇到非纯字母段（数字、符号）即停；
     `joined in FORTRAN_KEYWORDS` → 返回 `(last_alpha_end, joined)`。
     **这解决了 `C O N T I N U E` 的中间子关键字陷阱**（见 `:479-482` 注释）。
   - 否则步入增量循环（`:488-515`）：跳空白，取下一段 `next_word`，
     `merged_so_far = text[i:j]` 去空格去 tab 后大写：
     - `next_word.upper() ∈ FORTRAN_KEYWORDS` → 合并（`j = j2`）；
     - `next_word.isdigit()`：若 `merged_so_far ∈ FORTRAN_KEYWORDS` 则 **break**
       （`GOT O 340` → `GOTO` + `340`），否则合并（`CNT 1` → `CNT1`）；
     - `(merged_so_far + next_word).upper() ∈ FORTRAN_KEYWORDS` → 合并（`GOT O` ≡ `GOTO`）；
     - 否则 break。
   - 返回 `(j, _initial_j)`，`_initial_j` 是进入时的 `j`（用于回滚）。
4. `_finalize_identifier_word(text, i, j, _initial_j)`（`:453` → `:553-563`）：
   `word = text[i:j].replace(' ', '')`；若 `upper` 非关键字且确实合并过
   （`_initial_j > i`）且首段 ∈ `SOFT_KEYWORDS` → 回滚到 `_initial_j`。
5. 合并后若 `upper ∈ FORTRAN_KEYWORDS` → `KEYWORD`（`:455-457`）。
6. `_emit_keyword_split`（`:459-461` → `:565-596`）。
7. 否则 `IDENTIFIER`（`:463-464`）。

实测：

| 源 | 结果 |
|---|---|
| `GOT O 340` | `KEYWORD 'GOTO'` + `INTEGER_LIT '340'` |
| `C O N T I N U E` | `KEYWORD 'CONTINUE'` |
| `case default` | `IDENTIFIER 'case'` + `KEYWORD 'DEFAULT'` |

### 11.3 拆分（唯一的词法拆分：DO 标签）

`_find_keyword_split`（`:760-781`）：仅当 `len(upper) > 2 and upper.startswith("DO")
and upper[2].isdigit()` → 返回 `2`；否则 `0`。

`_emit_keyword_split`（`:565-596`）：

- `split_pos = _find_keyword_split(upper)`；为 0 → 返回 `-1`（`:574-576`）。
- `kw_part = upper[:split_pos]`，`id_part = word[split_pos:]`；发 `KEYWORD kw_part`（`:579-580`）。
- `id_part[0].isdigit()`：吃掉前导数字段为 `label_part`，发 `INTEGER_LIT`
  （`col + split_pos`）；若还有 `rest_part` → **返回 `j - len(rest_part)`** 让调用方
  重新处理剩余（`:581-592`），否则返回 `j`。
- 否则发 `IDENTIFIER id_part`，返回 `j`（`:593-596`）。

实测 `DO150I = 1, 10` → `KEYWORD 'DO'` + `INTEGER_LIT '150'` + `IDENTIFIER 'I'` + `OPERATOR '='` + …。

> 注意 `_find_keyword_split` 的 docstring 说「DIMENSIONNUMS 等是单个标识符，不做
> 关键字拆分」（`:766-774`）—— 这是**注释云云**，但代码如实：只看 `DO`+数字，
> 其余一律返回 0，故该叙述与代码一致，可采信。

---

## 12. 续行与语句拼接

### 12.1 固定格式（lexer 内）

- 判定：`_next_is_fixed_continuation`（第 7.1 节）。
- 效果：连续时**不发给句 EOL**，下一物理行的 `line[6:]` 作为独立 `_tokenize_line`
  调用继续产出 token（token 的 `line` 会是下一物理行）。
- 空行打断续行（`len("") >= 6` 为假）。
- 注释行、`#` 行对续行判定透明（被跳过）。
- **生产路径上 step2 已先把续行拼成一个逻辑行**（`step2_preproc.py:456-498`），
  故 lexer 侧看到的 `line[6:]` 已含续接内容，`_next_is_fixed_continuation` 通常为假。

### 12.2 自由格式（lexer 内）

- 行尾 `&`（`cleaned.endswith("&")`）→ 吃掉 `&` 并入 buffer，不 flush；
- 行首 `&`（`stripped.startswith("&")`）→ 去掉后再并入；
- **两者独立**：同一行可以既有前导 `&` 又有尾随 `&`（`trailing` 在剥前导前算，`:333`）。
- 空白行不打断（`:296-298`）；注释行不打断（`:301-303`）；
  `#` 行**打断**（`CPP_DIRECTIVE` 直接 emit，buffer 不动但也不并入，`:312-319`）。

---

## 13. 预处理交互

| 关注点 | 位置 | 说明 |
|---|---|---|
| include | `step2_preproc.py:717-719`（`_inline_includes`） | 在 lexer **之前**完成；lexer 看不到 `INCLUDE`/`#include` 指令 |
| 宏 | `step2_preproc.py:721-737` | C 条件指令**原样透传**进文本，由生成的 C++ 侧编译器做分支裁剪；lexer 不评估条件 |
| `#` 行在 lexer | `:167-174`（固定，仅列 1）、`:312-319`（自由，lstrip 后列 1） | 整行封成一个 `CPP_DIRECTIVE` token（`value` 为整行原文，已 `rstrip("\n")`）+ 一个 `EOL` |
| `#` 行在 step2 | `step2_preproc.py:20-47`（`_is_cpp_directive`）、`:406-408`、`:484-488` | step2 同样把列 1 `#` 视为指令：不截断、不展 tab、终止固定格式续接链 |
| 宏展开 | 无 | 词法层不做任何宏展开 |

`CPP_DIRECTIVE` 的下游：parser 把它变成 AST 的 `CppDirective` 节点
（`src/parser/parser.py:1181-1187`、`:2307-2310`）。

---

## 14. 错误处理

**词法层没有错误处理机制**：

- 全文件无 `raise`、无 `try/except`、无 `Diagnostic` 引用。
- 非法字符 → `_lex_delimiter`（`:703-707`）无条件产出 `DELIMITER`。
- 未闭合字符串 → 静默取到行尾（`:381-389`，实测 `'"unterminated'` → `STRING_LIT '"unterminated'`）。
- 未闭合 BOZ → `_lex_radix_literal` 返回 `None`（`:613-614`），前缀字母退化为 `IDENTIFIER`。
- 数字吃不下 → 回退并 `break`（`:818-819`），剩余交给后续派发。
- `Token.line` 语义保留：固定格式为物理行；自由格式为逻辑行末物理行。
  但由于 `lstrip` 与 buffer 拼接，`col` 不保证等于原始列（第 15.1、8 节）。
- 上游的容错在 parser：`parse_file` 捕获 `ParseError` 并把该文件标为 error
  （`src/steps/step3_parse.py:99-107`）。

---

## 15. 边界与坑（含实测证据）

### 15.1 `col` 系统性偏移（两处）

1. `_tokenize_line` 第一步 `text = text.lstrip()`（`:711`），但 `col = base_col + i`
   （`:719`）用的是 **lstrip 之后**的下标。所以语句字段内若在列 6 之后还有前导空白，
   `col` 会**偏小**。
   - 固定格式 `"  100 X=1"`：`stmt_text = line[6:] = " X=1"` → lstrip → `"X=1"`，
     `col = 7`，而实际 `X` 在列 8。
2. 自由格式：`col` 从拼接后 buffer 的下标 1 起算，**与物理行无关**；续行后所有 token
   的 `col` 都按拼接串计（第 8 节实测）。

结论：**不要用 `Token.col` 做精确定位**；`line` 在固定格式下相对可靠。

### 15.2 `EOL` 只在有语句文本时发出

固定格式 `if stmt_text:`（`:197`）才进 `_tokenize_line` 与 EOL 分支。
所以「只有标签、无语句」的行（如 `"     5"`）会产出 `LABEL` 而**没有后续 EOL**；
`"     &2"` 这类只有续行标记的行不产出任何 token。自由格式则只要 buffer 非空就 flush
并必有 EOL（`:277-280`）。

### 15.3 `EOL` 的 `col` 不一致

固定格式 EOL `col=72`（`:202`），自由格式 EOL `col=1`（`:280`），
但两种格式里 `CPP_DIRECTIVE` 之后的 EOL 都是 `col=72`（`:172`、`:317`）。

### 15.4 `EOF` 的 `line` 受尾随换行影响

`source.split("\n")` 在文本以 `\n` 结尾时多出一个空串元素，循环各推一次 `line`，
故 EOF 的 `line` = 物理行数 + 1（实测单行源配尾随换行 → `line 3`）。

### 15.5 空行在两种格式下对续行的处理相反

- 自由格式：空行**不**打断（`:296-298`，实测通过）。
- 固定格式：空行**打断**（第 7.1 节，`_next_is_fixed_continuation` 的 `len("") >= 6` 为假）。

### 15.6 死代码/死数据（照文档重放时应保留的"事实"）

| 项 | 出处 | 状态 |
|---|---|---|
| `TokenKind.COMPLEX_LIT` | `:24` | 声明后全仓库无产生点（grep 证实） |
| `self._continuation` | `:115` | 赋值后全仓库无读取 |
| `self.pos` | `:111`、`:120` | 被重置，但 tokenize 期间从不读取 |
| `_OP_NAME_TO_DOTTED` | `:632-638` | 13 项与 `KNOWN_DOTTED_OPS` 完全同集 |

### 15.7 其它易踩点

- `_lex_string_literal` 的 `'...'X` 后缀**只 append 一个字符**且**跳过中间空白**：
  `'AB' X` 与 `'AB'X` 都得 `HEX_LIT "'AB'X"`、`"'AB'X"`。
- `HEX_LIT` 有**两条产生路径**（radix `Z'..'`/`X'..'` 与字符串后缀），值形态不同
  （前者含前缀字母，后者是 `'..'X`）。
- `_lex_hollerith` 的返回值可能 > `len(text)`（跨行补空格时，`:436`），
  调用方 `i = _hol_i` 后 while 条件即以 `i >= len(text)` 结束。
- `_emit_keyword_split` 返回 `j - len(rest_part)` 作为 `text` 下标；若 `word` 因合并
  去掉了空格，该下标会与 `text` 错位（`:591`）。仅在 `DO<digits><ident>` 且中间有空格
  的极端输入下可观测。
- `_lex_identifier` 的第一次关键字判定（`:444`）在合并**之前**，故 `CONTINUE` 类
  单词立即命中；合并只在需要跨空白时发生。
- `#` 在固定格式只认同**列 1**；在自由格式认同 lstrip 后的第一个字符
  （所以缩进的 `#ifdef` 在自由格式下也被认作指令，在固定格式下不会）。

---

## 16. 下游消费契约（token 如何被用）

| token 类别 | 消费点 | 用途 |
|---|---|---|
| `KEYWORD` | `src/parser/parser.py:364`、`:668` 等 | 语句分派 |
| `IDENTIFIER` | 同上 | 名字 |
| `INTEGER_LIT`/`REAL_LIT`/`DOUBLE_LIT`/`STRING_LIT`/`HEX_LIT`/`OCTAL_LIT`/`BINARY_LIT`/`HOLLERITH` | `src/parser/_expr_mixin.py:192-197`、`:375-381`、`:476-478` | 字面量 → `HirLiteral`；`HEX/OCTAL/BINARY` 的 `lit_type` 都映射为 `"INTEGER"`（`:379-381`） |
| `LABEL` | `src/parser/parser.py:353`、`:628`、`:774`、`:2314` | 语句标号（`int(tok.value)`） |
| `EOL` | `src/parser/parser.py:292-298` | 语句边界；`skip_to_eol()` |
| `CPP_DIRECTIVE` | `src/parser/parser.py:1181-1187`、`:2307-2310` | 生成 `CppDirective` AST 节点 |
| `DELIMITER ';'` | `src/parser/parser.py:292-293` | 与 `EOL` 同等作语句分隔 |
| `EOF` | `src/parser/parser.py:2299` | 终止 |

`HOLLERITH` 的值形态 `nH<chars>` 是下游 `hollerith_chars("nH...")` 解析的输入约定
（`src/passes/hollerith_resolve_pass.py:68-70`），所以 `_lex_hollerith` 在 `:434`
把 count 与 `H` 之间的空白删掉、跨行用空格补齐，都是为维持该约定。

`FORTRAN_KEYWORDS` 也被 parser 直接引用（`src/parser/parser.py:13`），用于
`:2127`、`:2396` 处的二次关键字合并 —— 即 parser 会再拼一次被 lexer 拆开的关键字。

---

## 17. 重放清单（照本文实现，可复现词法层全部功能）

1. 建 `TokenKind`（17 值，顺序见第 3 节）与 `Token` dataclass（5 字段，第 4 节）。
2. 内联三张表：`FORTRAN_KEYWORDS`（第 5.1 节全量）、`SOFT_KEYWORDS`（第 5.2 节）、
   `KNOWN_DOTTED_OPS` / `_OP_NAME_TO_DOTTED`（第 5.3 节）。
3. 写 `tokenize(source, source_file="", free_format=False)`：按 `free_format`
   二选一进格式分支，末尾 append `EOF`。
4. 固定格式：按第 7 节 9 步；实现 `_strip_fixed_inline_comment`（第 7.2 节）与
   `_next_is_fixed_continuation`（第 7.1 节，注意空行返回 False）。
5. 自由格式：按第 8 节 10 步；实现 `_remove_inline_comments`（含 `''` 双写、
   末尾 rstrip）；注意 `trailing` 在剥前导 `&` **之前**计算。
6. 行内派发：严格按第 9 节顺序（字符串 → Hollerith → BOZ → 数字 → 标识符 →
   点算子 → 算子 → 兜底 delimiter）。
7. 各字面量助手：第 10 节（字符串含 `'..'X` 路径；Hollerith 的 `*` 守卫与跨行补空格；
   BOZ 前缀引号要求；数字的空白窥探/ED 指数/kind 后缀）。
8. 标识符：第 11 节（先整体判关键字；`_full_run_keyword` 整段拼接；
   增量合并的三条件；软关键字回滚；DO+数字唯一拆分）。
9. 常量与状态：`col = base_col + i`；`line` 推进；EOL 发出条件；`#` 行整行封存。

---

## 18. 不确定 / 矛盾点

| # | 项 | 说明 |
|---|---|---|
| 1 | 列 72 由谁截断 | lexer 内 `:190-191` 注释云云「preprocessor has already joined / truncated」，**lexer 代码本身无 72 常量、无截断语句**（已通读全文件）。截断在 `step2_preproc.py:397-418`。旁路 `module_use_pass` 直接喂原始文本给 lexer，**固定格式列 73+ 的内容不会被截断**。 |
| 2 | tab 展开 | 同 1：lexer 内无 tab 逻辑，`step2_preproc.py:252-317` 负责；旁路不展 tab。 |
| 3 | 旁路格式判定不一致 | `module_use_pass` 用纯扩展名（`pipeline_utils.py:181-183`），step2 用「扩展名 + 内容启发式」（`step2_preproc.py:51-106`）。对「`.f90` 扩展名 + 固定格式布局」的文件，两条路径会给出不同 `free_format`。 |
| 4 | `_lex_identifier` 首判为何在合并前 | 代码事实（`:444-448`），注释未解释；实测无副作用，但重放时须保持该顺序。 |
| 5 | `Token.col` 的权威性 | 见 15.1，系统偏移。若下游需要精确列号，lexer 当前不提供；是否有消费者依赖 `col` 未在本次调研范围内确认（`待确认`）。 |
| 6 | `COMPLEX_LIT` 与 `self._continuation` | 死值/死字段，是遗留还是预留，无代码证据（`待确认`）。 |
| 7 | 自由格式 token 行号语义 | 实测为「逻辑行末物理行」，代码上源于 `_flush_free_line` 用当时 `self.line`（`:280`）。这是有意的还是巧合，无代码注释支持（`待确认`）。 |
