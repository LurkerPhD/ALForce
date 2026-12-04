# 架构 — 一个完整例子：`victim.f` 从文本到 C++

> **历史注记**：本文第 3–9 节的逐站快照采集自合入 branch-aware 之前的旧 42-pass 管线（`HirUnit` / `global_symbols` / `lower-to-cppir`）。
> 当前主线已切换为 **16-pass branch-aware 管线**（[`pipeline.md`](pipeline.md)）：
>
> ```
> Fortran 文本 ─lex/parse─▶ SourceProgram ─pass 0..7 (Phase 1 收集)─▶ SemanticBuilder
>              ─pass 8..12 (求解/规划/密封)─▶ BoundProgram ─pass 14 (bound-lowering)─▶ CppIR ─pass 15 (emit)─▶ C++ 文本
> ```
>
> 在当前 16-pass 管线中，`victim.f` 的隐式类型与声明降级对应关系为：
> - pass 0 `ast-to-hir`：解码 `SourceProgram`
> - pass 2 `scope-collect`：创建 `SemanticBuilder` 与程序单元作用域
> - pass 5 `implicit-entity`：为未声明的 `i`/`j` 合成隐式标量实体
> - pass 8 `semantic-solve`：求解其整数类型
> - pass 10–12 `storage-lifecycle-plan` / `name-export-plan` / `semantic-seal`：规划存储、ABI 名字并密封为 `BoundProgram`
> - pass 14 `bound-lowering`：通过 `src/lowering/bound_*.py` 降级为 `CppTranslationUnit`
> - pass 15 `emit`：输出 `.cpp` / `.h`
>
> 选例：`tests/e2e_multi/gap_implicit_common_pollution/victim.f` —— 它会触发
> **隐式类型**这条最基础的语义路径（`i`/`j` 从没声明过）。

---

## 0. 复现命令

```bash
python3 scripts_v2/run_pipeline.py \
    --single tests/e2e_multi/gap_implicit_common_pollution/victim.f \
    --output-dir /tmp/victim_out --work-dir /tmp/victim_out/.f2c_work

# 想看每个 pass 前后 ctx/HIR/CppIR 的完整快照，加这两个开关：
#   --debug-pipeline --dump-ir
# 快照落在 /tmp/victim_out/pass_dumps/pass_<NN>_<name>.json
# 注意：pass_NN_*.json 是**第 NN 个 pass 跑之前**的状态，即「前 NN 个 pass 跑完」的结果。
```

本文所有片段来自上面这条命令（`--debug-pipeline --dump-ir`）。

---

## 1. 全景

```
tests/e2e_multi/gap_implicit_common_pollution/victim.f     ← 源文本（.f）
        │
        ├─ step: preproc       剥注释 / 展开续行 / 记 line_map   → preproc.json
        ├─ step: parse         lexer → parser → ast_to_dict      → parse.json
        │      └─ tokens（§3）  dict AST（§4）
        │
        ├─ pass 0  ast-to-hir          dict AST → HIR            → ctx.hir_units      （§5）
        ├─ pass 2  symbol-collect      HIR → ctx.global_symbols  （写过程名）          （§6）
        ├─ pass 6  implicit-resolver   补隐式类型                 → ctx.implicit_types （§6）
        │   …（pass 1,3,4,5,7…40 本例多为空转，见 §9）
        ├─ pass 37 lower-to-cppir      HIR → CppIR               → ctx._cpp_units     （§7）
        └─ pass 41 emit                CppIR → C++ 文本           → .cpp / .h          （§8）

          AST 在 pass 7 之后被销毁（purge_ast_after_n_passes = 8）——
          pass 8 起任何读原始 AST 的尝试都会拿到 None 并 loud fail。
```

**行号帧的一个坑（先说清）**：`preproc` 步骤会**先剥掉注释行**，之后所有行号
（tokens / AST / HIR 的 `source_loc`）都是**剥注释后的帧**。本文件原始 `.f` 有 6 行注释头，
所以原始文件里 `SUBROUTINE` 在第 7 行，而管线里它是**第 1 行**。本文统一用**管线帧**
（`SUBROUTINE` = 第 1 行），这样 §3–§6 的行号能互相对上。

---

## 2. 第 0 站：Fortran 文本

原始文件（`victim.f`，前 6 行是注释）：

```fortran
      SUBROUTINE VICTIM
      J = 0
      DO 10 I = 1, 3
      J = J + I
   10 CONTINUE
      PRINT *, 'J=', J
      RETURN
      END
```

**要点**：`J` 和 `I` **没有任何声明**。文件里没有 `IMPLICIT` 语句，所以走 F77 默认
字母表（`i–n → INTEGER`，其余 → REAL）。这份文本只声明了一件事：**这个程序单元叫
`VICTIM`，它是个子程序。**

---

## 3. 第 1 站：Tokens

**产生者**：`src/lexer/lexer.py` 的 `FortranLexer.tokenize()`（fixed-format 分支）。
每个 token 是 `Token(kind, value, line, col, source_file)`，`kind` 取自 `TokenKind` 枚举。

```
KEYWORD       'SUBROUTINE' L1  C7      ← 关键字表命中 → KEYWORD
IDENTIFIER    'VICTIM'     L1  C18
EOL           '\n'         L1  C72
IDENTIFIER    'J'          L2  C7
OPERATOR      '='          L2  C9
INTEGER_LIT   '0'          L2  C11     ← 数字字面量按形态分 kind
EOL           '\n'         L2  C72
KEYWORD       'DO'         L3  C7
INTEGER_LIT   '10'         L3  C10     ← 语句标签：DO 后面的 10
IDENTIFIER    'I'          L3  C13
OPERATOR      '='          L3  C15
INTEGER_LIT   '1'          L3  C17
DELIMITER     ','          L3  C18
INTEGER_LIT   '3'          L3  C20
EOL           '\n'         L3  C72
IDENTIFIER    'J'          L4  C7
OPERATOR      '='          L4  C9
IDENTIFIER    'J'          L4  C11
OPERATOR      '+'          L4  C13
IDENTIFIER    'I'          L4  C15
EOL           '\n'         L4  C72
LABEL         '10'         L5  C1      ← 行首 1–5 列的数字 → LABEL（不是 INTEGER_LIT）
KEYWORD       'CONTINUE'   L5  C7
EOL           '\n'         L5  C72
KEYWORD       'PRINT'      L6  C7
OPERATOR      '*'          L6  C13
DELIMITER     ','          L6  C14
STRING_LIT    "'J='"       L6  C16     ← 引号原样保留在 value 里
DELIMITER     ','          L6  C20
IDENTIFIER    'J'          L6  C22
EOL           '\n'         L6  C72
KEYWORD       'RETURN'     L7  C7
EOL           '\n'         L7  C72
KEYWORD       'END'        L8  C7
EOL           '\n'         L8  C72
EOF           ''           L10 C1
```

**关键观察**：token 流里 `J`、`I` 只是 `IDENTIFIER` —— **没有任何类型信息**。
`10` 出现两次但 kind 不同：`DO` 后面那个是 `INTEGER_LIT`（语法位），行首那个是 `LABEL`（列位）。
`SUBROUTINE`/`DO`/`CONTINUE`/`PRINT`/`RETURN`/`END` 是 `KEYWORD`。

---

## 4. 第 2 站：dict AST

**产生者**：`src/parser/parser.py` 的 `FortranParser.parse()`（递归下降），
再由 `src/steps/step3_parse.py` 的 `ast_to_dict()` 序列化成 `parse.json`。
每个节点带 `__type__` 判别器（`Subroutine` / `Assignment` / `DoLoop` / …）。

```
Subroutine {line:1, col:0, name:'VICTIM', alternate_returns:0, is_entry:False, ...}
  .body:
    Assignment {line:2, col:7, label:0}
      .target:  Identifier {name:'J'}
      .value:   Literal {value:0, lit_type:'INTEGER'}
    DoLoop {line:3, col:7, label:10, var_name:'I', step:None, is_do_while:False, ...}
      .start:   Literal {value:1, lit_type:'INTEGER'}
      .end:     Literal {value:3, lit_type:'INTEGER'}
      .body:
        Assignment {line:4, col:7}
          .target:  Identifier {name:'J'}
          .value:   BinaryOp {op:'+'}
                      .left:  Identifier {name:'J'}
                      .right: Identifier {name:'I'}
        ASTNode {line:5, col:7, label:10}        ← 标签 10 的 CONTINUE 落点
    IoStatement {line:6, io_type:'PRINT', unit:None, fmt:'*', ...}
      .io_list:
        Literal {value:"'J='", lit_type:'CHARACTER'}
        Identifier {name:'J'}
    Return {line:7}
```

**关键观察**：

- AST 已经是**树**，语法结构完全显式（`DO` 的起点/终点/循环变量都拆开了），
  但**仍然没有类型** —— `Identifier` 只有 `name`，`Literal` 只有 `lit_type`（字面量自带的）。
- 循环变量是 `DoLoop.var_name = 'I'` 这样一个**裸字符串**，不是节点。
- `J`/`I` 在整个树里**只以名字出现**，没有任何地方说它们是整数。

---

## 5. 第 3 站：HIR（by pass 0）

**产生者**：pass 0 `ast-to-hir`（`FortranASTToHIRPass`），读 `parse_result`（dict AST），
写 `ctx.hir_units`（typed HIR 节点列表）。**此后原始 dict AST 在 pass 7 后被销毁。**

HIR 与 AST 结构相似，但节点是**有类型的 dataclass**，且每个节点带 `source_loc`：

```
HirUnit {kind: SUBROUTINE, name:'VICTIM', file_id:'f001', params:[], return_type:null, ...}
  body:
    HirAssignment {source_loc: L2}
      target: HirVariable {name:'j', cpp_type: null}      ← ★ 类型仍是 null
      value:  HirLiteral  {value:0, lit_type:'INTEGER', cpp_type: null}
    HirDoLoop {source_loc: L3, var_name:'I'}
      start:  HirLiteral {value:1, lit_type:'INTEGER'}
      end:    HirLiteral {value:3, lit_type:'INTEGER'}
      body:
        HirAssignment {source_loc: L4}
          target: HirVariable {name:'j'}
          value:  HirBinaryOp {op:'+', left: HirVariable{name:'j'}, right: HirVariable{name:'i'}}
    HirIoStmt {source_loc: L6, io_type:'PRINT', fmt:'*',
               io_list:[HirLiteral{"'J='"}, HirVariable{name:'j'}]}
    HirReturn {source_loc: L7}
```

**关键观察 + 与 AST 的差别**：

| | dict AST | HIR |
|---|---|---|
| 节点 | 带 `__type__` 的 dict | typed dataclass（`HirUnit`/`HirStmt`/`HirExpr`） |
| 名字大小写 | `'J'` / `'I'` 保留原样 | `HirVariable.name` 已**小写**（`'j'`/`'i'`）；但 `HirDoLoop.var_name` / `HirUnit.name` **仍保留原样**（`'I'` / `'VICTIM'`） |
| 名字 | `Identifier{name}` | `HirVariable{name, cpp_type}` —— **多了 `cpp_type` 槽** |
| 位置 | `line`/`col` | `source_loc: SourceLocation` |
| 单元身份 | 文件名 | `file_id`（本例 `f001`）+ `name` |

**pass 0 结束时 `i`/`j` 的 `cpp_type` 仍是 `null`** —— 树里已经给类型留好了槽位，
但**填槽的人还没出场**。这正是 §6 两个 pass 要做的事。

---

## 6. 第 4 站：`ctx` 的演化（pass 2 → pass 6）

`ctx` 有五十来个字段，本例绝大多数为空。这里只列**非空且有来源**的，并标出产出它的 pass。

### 6.1 pass 2 跑完：符号表里只有过程名

**产生者**：pass 2 `symbol-collect`（`SymbolCollectorPass`）。
它走 HIR，把源码里**明写**的东西登记进 `ctx.global_symbols`：

- `_register_subroutine_symbols` → 全局层（scope 0）写过程名；
- `enter_scope(name, file_id)` → 给本单元建一个作用域（键 = `(file_id, unit_name)`）；
- `_register_dummy` / `_collect_declarations` → 本单元的形参与声明变量。

本例 `victim.f` **一条声明都没有**，所以单元作用域是**空的**：

```python
ctx.global_symbols = ScopedSymbolTable(
    _scopes[0] = {                                    # 全局作用域
        "victim": HirSymbol(name="victim", cpp_name="victim_", is_procedure=True),
    },
    _unit_scope[("f001", "victim")] = {},             # ★ 空的 —— 本单元无声明
    _unit_name_keys = {"victim": [("f001", "victim")]},
)
```

`is_procedure=True` 这一位很关键：它让 pass 6 认得出「`victim` 是过程名，不是变量」，
不会把它也当成一个隐式变量补一条符号。这个「空单元作用域」正是 pass 6 能开工的前提：
**空 = 还没人声明过 = 落在「需要隐式补类型」的候选里。**

### 6.2 pass 6 跑完：补上 `i` / `j`

**产生者**：pass 6 `implicit-resolver`（`ImplicitResolverPass`）。它的逻辑：

1. 走 HIR 收「本单元出现过的名字」→ `{"i", "j"}`（`i` 来自 `HirDoLoop.var_name` 与 `J+I`）；
2. 读「本单元已声明」→ `set()`（空，来自 pass 2 的成果）；
3. 读本单元字母表 → F77 默认 `{i–n: INTEGER, 其余: REAL}`（`src/hir/implicit.py`）；
4. 候选 = 出现 − 已声明 − 函数调用名 − 已定义过程 − EXTERNAL − 内建模块实体 − Cray 指针；
5. 逐个按**首字母**查表定类型。

`i` / `j` 首字母都落在 `i–n` → `INTEGER` → `CppFundamentalType("f2c_i4", 4)`。产物两处：

```python
# ① 登记表（新字段）
ctx.implicit_types = {
    ("f001", "victim"): {"i": CppFundamentalType("f2c_i4",4),
                         "j": CppFundamentalType("f2c_i4",4)},
}

# ② 往 pass 2 建好的那个（空）单元作用域里**新增两条**（就地修改 —— 这就是「写」）
ctx.global_symbols._unit_scope[("f001", "victim")] = {
    # pass 2 建的是 {}，pass 6 往里加：
    "i": HirSymbol(name="i", cpp_name="i", cpp_type=f2c_i4, used_as_variable=True),
    "j": HirSymbol(name="j", cpp_name="j", cpp_type=f2c_i4, used_as_variable=True),
}
```

外加两条**诊断 W001**（`Implicitly typed variable 'i' as INTEGER`，位置取首次引用的
`source_loc`：`i` → L3，`j` → L2）。诊断只给人看，不参与后续。

**关键观察**：pass 6 补出来的符号，**只有 `name` / `cpp_name` / `cpp_type` 是实心的**。
`is_array` / `dimensions` / `storage_class` 全是默认值 —— **数组形状不是它决定的**
（那是 pass 2 / pass 0 的既有事实，pass 6 只「保留、只补类型」）。这一点是
`gap_implicit_common_pollution` 这个用例的守护对象：隔壁文件 `polluter.f` 里
`COMMON /PCM/ I(100)` 的数组形状**不许**被这里的标量类型污染。

### 6.3 此刻 ctx 的非空字段（含来源）

| ctx 字段 | 值 | 来源 |
|---|---|---|
| `int_width` / `real_width` | `4` / `4` | 调用方 config（不是 pass） |
| `fortran_compiler` | `"gfortran"` | 调用方 config |
| `name_suffix` | `"_"` | 调用方 config |
| `work_dir` / `output_dir` | 路径 | 调用方 |
| `mixed_build` | `True` | **pass 3** `module-use` |
| `hir_units` | 1 个 `HirUnit` | **pass 0** `ast-to-hir` |
| `global_symbols`（全局层） | `{victim: is_procedure}` | **pass 2** `symbol-collect` |
| `global_symbols`（`("f001","victim")`） | `{i: f2c_i4, j: f2c_i4}` | **pass 6** `implicit-resolver` |
| `implicit_types` | `{("f001","victim"): {i, j}}` | **pass 6** `implicit-resolver` |
| `cray_pointer_names` 等 | `set()` | pass 4（本例空） |

> **ctx 是原地改的**：pass 6 的 `run()` 结尾是 `return PassResult.success(input_data)`，
> 把进来的 dict **原样**还回去 —— 产物全挂在 `ctx` 上，不在返回值里。

---

## 7. 第 5 站：CppIR（by pass 37）

**产生者**：pass 37 `lower-to-cppir`（`LowerToCppIRPass`）。
它把 HIR 逐个节点翻成 CppIR，写 `ctx._cpp_units`。

**本例最关键的一步在这里**：pass 6 只在符号表里放了「名字 → 类型」，**没有产生任何
变量声明**。把「隐式变量」变成「一条 C++ 变量声明」的是 lowering：

- `LowerToCppIRPass._add_unit_implicit_decls`（`src/passes/lower_to_cppir.py`）调
- `src/lowering/decl_hir.py` 的 `build_implicit_decls` → 每个名字查 `ctx.global_symbols`
  拿类型 → `_implicit_decl_for` 造出 `CppVarDecl(name, type, init="{0}")`。

**`f2c_i4 i = {0};` 里的 `{0}` 就是这一步加的**（`decl_hir.py` 标量分支 `init="{0}"`）——
不是 pass 6 给的，也不是 emitter 加的。

得到的 CppIR（`pass_41_emit.json` 的 `cpp_ir`，即 emit 前的最终 CppIR）：

```
CppTranslationUnit {header_name: "victim.h",
  extern_c_blocks: [ CppExternBlock { functions: [
    CppFunction { name: "victim", return_type: CppFundamentalType("void", 0), params: [],
      body: [
        CppVarDecl { name:"i", type: CppFundamentalType("f2c_i4",4),
                     init_expr: CppLiteral{value:"{0}"} },          ← pass 37 加
        CppVarDecl { name:"j", type: CppFundamentalType("f2c_i4",4),
                     init_expr: CppLiteral{value:"{0}"} },
        CppExprStmt { CppBinaryOp { left: CppVariableRef("j"), op:" = ",
                                    right: CppLiteral{value:"0", lit_type:"INTEGER"} } },
        CppFor { init:"i = 1",
                 cond_obj: CppBinaryOp{ left: CppVariableRef("i"), op:" <= ",
                                        right: CppLiteral{value:"3"} },
                 incr: "++i",
                 body: [ CppExprStmt { CppBinaryOp{ left: CppVariableRef("j"), op:" + ",
                                                   right: CppVariableRef("i") } } ] },
        CppWriteStmt { unit:"6", fmt:"*",
                       items:[ CppStringLiteral{"J="}, CppVariableRef("j") ] },
        CppReturn { value:"" },
      ] } ] } ] }
```

**逐段映射（HIR → CppIR）**：

| HIR | CppIR | 谁做的 |
|---|---|---|
| `HirUnit(SUBROUTINE)` | `CppFunction{name:"victim", return_type: void}` | pass 37 |
| （符号表里的隐式 `i`/`j`，非 HIR 节点） | `CppVarDecl{i, f2c_i4, {0}}` | pass 37（`build_implicit_decls`） |
| `HirAssignment{J=0}` | `CppExprStmt{CppBinaryOp{op:" = "}}` | pass 37 |
| `HirDoLoop{I,1,3}` | `CppFor{init:"i = 1", cond:"i <= 3", incr:"++i"}` | pass 37 |
| `HirIoStmt{PRINT}` | `CppWriteStmt{unit:"6", fmt:"*"}` | pass 37 |
| `HirReturn` | `CppReturn` | pass 37 |

> 注意 `CppFor` 的 `init` / `incr` 是**字符串**（`"i = 1"` / `"++i"`），而条件是
> `CppBinaryOp` 节点 —— CppIR 里两种表示并存，这是其节点的既有设计，不是本例的特例。

---

## 8. 第 6 站：C++ 文本（by pass 41）

**产生者**：pass 41 `emit`（`EmitPass` → `src/cpp_ir/emitter.py`），把 `ctx._cpp_units`
渲染成 `.cpp` / `.h` 文本。本例产出两个文件。

### `victim.cpp`（真实产物，逐行标注来源）

```cpp
// Generated by alforce from: .../victim.f
// Platform: linux, Compiler: gfortran

// ↓ 这一段宏由 emit 按 ctx 的编译配置铺开
//   （fortran_compiler / int_width …）
#ifndef F2C_COMPILER_GFORTRAN
#define F2C_COMPILER_GFORTRAN
#endif
#ifndef F2C_ABI_GFORTRAN
#define F2C_ABI_GFORTRAN
#endif
#ifndef F2C_FC_GFORTRAN
#define F2C_FC_GFORTRAN
#endif
#define F2C_MIXED_BUILD        // ← ctx.mixed_build（pass 3 module-use 置位）
#include "runtime/common.h"    // ← runtime 头（header-only）
#include "runtime/abi_mangle.h"
#include "victim.h"

extern "C" {                          // ← ABI 约定（src/abi/）
void F2C_ABI_PROC(victim)() {         // ← 名字取自 global_symbols.cpp_name + ABI 宏
    f2c_i4 i = {0};                   // ┐ CppVarDecl ← pass 37
    f2c_i4 j = {0};                   // ┘   （类型来自 pass 6，形状/初始化来自 pass 37）
    j = 0;                            // ← CppExprStmt ← pass 37
    for (i = 1; i <= 3; ++i) {        // ┐ CppFor ← pass 37
        j = j + i;                    // │
    }                                 // ┘
    f2c::write(6), "J=", j;           // ← CppWriteStmt ← pass 37（渲染进 runtime API）
    return;
}
} // extern "C"
```

### `victim.h`（真实产物）

```cpp
// Header for: .../victim.f
#ifndef VICTIM_H
#define VICTIM_H
#include "runtime/common.h"
#include "runtime/abi_mangle.h"
extern "C" {
    void F2C_ABI_PROC(victim)();                     // ← pass 26 cross-file-include
} // extern "C"                                       （写 ctx.file_includes[fid]
#endif // VICTIM_H                                     .forward_decls，emit 渲染）
```

**从这里回看 §5**：那张 HIR 里 `i`/`j` 的 `cpp_type` 是 `null`，而这里它们是
`f2c_i4 i = {0};`。中间隔了整整三段：

```
pass 6  ：名字 i → 类型 f2c_i4            （只给"类型"这一块）
pass 37 ：符号 → CppVarDecl(名字, 类型, {0})   （形状 + 初始化 + C++ 声明节点）
pass 41 ：CppVarDecl → "f2c_i4 i = {0};"      （文本）
```

**把终点误当成 pass 6 的输出是常见误解** —— pass 6 碰不到任何 C++。

---

## 9. 附：本例里各 pass 的产出对照

`--debug-pipeline` 会为每个 pass 写一份快照。本例真正**动了数据**的只有 7 个位置，
其余多为空转（本例无 COMMON / EQUIVALENCE / module / I/O 格式 / 形参）：

| # | pass `name` | 对本例的产出 |
|:--:|---|---|
| 0 | `ast-to-hir` | `ctx.hir_units` = 1 个 `HirUnit(VICTIM)`，`i`/`j` 的 `cpp_type` 仍为 null |
| 2 | `symbol-collect` | 全局层 `victim(is_procedure)`；建空的单元作用域 `("f001","victim")` |
| 3 | `module-use` | `ctx.mixed_build = True`（本例无 USE，其余字段为空） |
| 6 | `implicit-resolver` | **`ctx.implicit_types`** + 单元作用域 `i`/`j` 两条符号 + 2 条 W001 |
| 26 | `cross-file-include` | `ctx.file_includes["f001"].forward_decls` = `["void F2C_ABI_PROC(victim)();"]` → `victim.h` |
| 37 | `lower-to-cppir` | `ctx._cpp_units`：`CppVarDecl{i,j,{0}}` + `CppFor` + `CppWriteStmt` … |
| 41 | `emit` | `victim.cpp` / `victim.h` 文本 |

> 想看两个 pass 之间到底变了什么，直接 diff 相邻快照即可：
> `diff <(jq .ctx pass_06_implicit-resolver.json) <(jq .ctx pass_07_entry-expander.json)`
> —— 本例的差异就是多了 `implicit_types` 一项。

---

## 10. 一句话记住

> **文本 → token（无类型）→ AST（有结构、无类型）→ HIR（有槽位、类型为空）
> → pass 2 登记"明写的" → pass 6 补上"没写的"类型 → pass 37 把符号变成 C++ 声明节点
> → pass 41 渲染成文本。**
>
> 每一站只加一层信息；越早的站越靠近 Fortran，越晚的站越靠近 C++。

---

相关：[`pipeline.md`](pipeline.md)（16 个 pass 的职责）、
[`ir-layers.md`](ir-layers.md)（IR 分层边界）、
[`pass-context.md`](pass-context.md)（`requires`/`produces` 与 AST purge）、
[`../reference/passes.md`](../reference/passes.md)（pass 速查表）、
[`../kernel/passes-phase1.md`](../kernel/passes-phase1.md)（Phase 1 逐行）。
