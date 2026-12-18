---
name: code-review
description: '严格代码审查：单一真源、枚举漂移、静默兜底、跨层违例、非确定性输出、守卫自指。以本文档铁律为唯一规范源。每条发现必须三分类 (a)/(b)/(c)。返回严重度排序 + 分类统计的发现列表。触发词：code review, review, audit, inspect code, check code, code reviewer, 代码审查。'
argument-hint: '[文件或glob] — 对照铁律审查代码'
user-invocable: true
---

# code-review — ALForce 代码审查规范

> **本文档是 ALForce 代码规范的唯一源。** 任何 `src/` 修改必须通过以下铁律检查。

## 执行边界：只读单次审查 vs 长期治理实施

开始任何审查前，先确认本次任务的**范围**与**写入权限**：
- **默认单次只读审查（未授权修改代码时）**：只读取目标范围并对照第二、三部分铁律输出发现列表（严重度、`file:line` 依据、三分类 `(a)/(b)/(c)` 与本次覆盖边界），**到此为止，不直接改动源码、守卫或全仓代码**。
- **长期治理实施（仅当用户明确要求修复或建设全项目守卫时）**：按第四、五部分收敛判据分步实施并单列改动与 XFAIL 清单。

---

# 第一部分 · 为什么审计会不收敛

**根因不是审计不够狠，是两件事：**

**① 回归门禁只测回归，对存量结构性失明。**
e2e 绿 / 门禁全绿 / 生成树逐字节 diff 0，三者都是 `HEAD vs 基线` 的比较。
一条 **pre-existing** 缺陷（基线里就已存在）能同时通过这三道 ——
**它们是回归信号，不是正确性证明。**

**② 搜索空间不可穷尽。**
转译器的情形空间接近 Fortran 语言本身。每轮换个地方看，就能找到
"这条路径处理了 4 种情形中的 3 种"。**"零发现"不是可达的停止条件。**

**因此本规范分三部分：判定（什么是缺陷）→ 处置（发现之后怎么办）→ 收敛（何时算完）。**
第二部分是最容易做错的部分。

---

# 第二部分 · 判定：什么算缺陷

## 2.0 先分类：查询型 vs 枚举型

**这是本规范最重要的一条前置判断。** 一组成员名在多层被引用时，先判它是哪一类：

| | 形状 | 新增一个成员时 |
|---|---|---|
| **查询型** | `if x in TABLE` / `TABLE.get(x)` / `TABLE[x]` | 消费者**无需改动** ⇒ **无覆盖义务** |
| **枚举型** | `if x == "a": … elif x == "b": …`，或每个成员一段独立处理 | 每个消费者**都必须为每个成员负责** ⇒ **有覆盖义务** |

**只有枚举型受 🔴 铁律 16 约束。** grep 计数高但不是枚举型的（如
`FORTRAN_KEYWORDS` 133 个关键字、`_CMP_OPS`、`_PREC`），**不要当违规报**。

判据：把成员集合加一个元素，**必须**去改的地方 > 1 处 ⇒ 枚举型。

---

## 2.1 单一真源（最高优先级）

### 🔴 铁律 16 — 枚举型词汇表必须单一权威 + 全体性守卫

**五条要求，缺一不可：**

**① 单一权威。** 成员集合声明**一处**。位置：`src/` 顶层（如 `src/param_expr.py`）
或 `abi/` 等双方可 import 的层。理由：`passes/` 与 `lowering/` 互不可 import
（见铁律 8），共享权威必须放在两者都能读的地方。

**② 全体性守卫，四段齐全**（缺任何一段在变异下会静默通过）：

- **派生而非列出**：待查集合从代码**计算**出来 —— 反射
  （`dataclasses.fields` / `typing.get_type_hints`）或 AST 扫描
  （`return "<literal>"`、`== "<literal>"`）。
  **在测试里再列一遍的守卫 = 同一份手工清单的第三个副本，与缺陷同形。**
- **双向**：生产 → 权威 **且** 权威 → 消费。**单向断言在变异下会通过。**
- **非平凡下界**：`assert len(TABLE) >= N`，N 写死并注明动机。
  （`HIR_EXPR_ATTRS_BY_CLASS` 曾因构建时机错误静默只装 6/35。）
- **无陈旧名**：权威里每个名字必须对应真实存在的字段/函数。
  **陈旧名比缺失更坏** —— 它让完整性检查以错误的理由通过。

**③ 守卫放 `tests/unit/test_*.py`。** 自动发现、进门禁 TEST 1、阻塞。
禁止新建脚本。

**③b 行为型测试 ≠ 全体性守卫。** 「跑通全 pipeline、对 gfortran 比对」的测试很值钱，
但如果它的待查集合是**手写的成员清单**，它就是铁律 16② 第一段要排除的那种：
与它要守的代码副本同形。**两者都要有** —— 行为测试守语义，派生守卫守完备性。
实证：一个 19 项手写清单的行为守卫装好之后，同一族缺陷仍连续产出发现，
因为新成员不会出现在那份清单里。

**④ 变异验证。** 写完守卫必须：回撤修复 → 确认开火；加一个未登记成员 → 确认开火。

**⑤ 未知成员必须响亮**（见铁律 17）。

**最高优先级的反模式：**

> 发现"某成员在某消费者缺失"时**只补那一个成员**。

同一个词汇表会被这样"修"很多次，每次都当新发现处置，而它一直是**同一个未守卫的形状**。
实测代价：加 1 个 INQUIRE 说明符要动 **6–7 个文件**。
**规模用可复现的方式量**（不要写记不住来源的数字）：
```bash
grep -rnE '"(ACTION|POSITION|DELIM|PAD|UNFORMATTED|STREAM)"' src/ --include="*.py" | wc -l
```

**正确处置：不要补成员 —— 建权威 + 守卫。**
补成员只让这一轮绿，形状本身继续产出发现；建守卫让该形状**不可能再产出发现**。

> **已证明有效**：`HIR_EXPR_ATTRS_BY_CLASS` 的同类缺陷曾连续多轮出现，
> 建了反射派生权威 + 四段守卫之后即不再产出发现。
> **建守卫是唯一能让一族形状真正停止的处置。**

**检测命令（找候选枚举分派）：**
```bash
python3 - <<'PY'
import ast, pathlib
for f in sorted(pathlib.Path('src').rglob('*.py')):
    if '__pycache__' in str(f): continue
    try: tree = ast.parse(f.read_text(errors='ignore'))
    except SyntaxError: continue
    for fn in [n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        lits = set()
        for c in ast.walk(fn):
            if isinstance(c, ast.Compare):
                for op, comp in zip(c.ops, c.comparators):
                    if (isinstance(op, (ast.Eq, ast.NotEq))
                            and isinstance(comp, ast.Constant)
                            and isinstance(comp.value, str)
                            and len(comp.value) >= 3):
                        lits.add(comp.value)
            # 产出侧同样算：分类器用 `return "scalar"` 产出词汇，
            # 只扫 == 会漏掉它
            if (isinstance(c, ast.Return) and isinstance(c.value, ast.Constant)
                    and isinstance(c.value.value, str) and len(c.value.value) >= 3):
                lits.add(c.value.value)
        if len(lits) >= 3:
            print(f"{f}:{fn.lineno} {fn.name}()  {len(lits)} 臂  {sorted(lits)[:6]}")
PY
```
每条命中判"查询型还是枚举型"；枚举型且无权威、无守卫 → 🔴。
**跨模块共享 >=3 个字面量的两组函数**是最高嫌疑（同一词汇表被并联）。

**🔴 未建守卫清单（建好一个从这里划掉）：**

| 词汇表 | 类型 | 规模（附测量命令） | 状态 |
|---|---|---|---|
| ABI 类 | 枚举型 | 消费 10 臂 + 1 兜底 | ✅ `src/abi/arg_classes.py` 权威 + `tests/unit/test_abi_class_authority.py`（四段）；未知类 raise（`9029d739`） |
| INQUIRE 目标属性名 | 枚举型 | 22 条 `*_var` + `iolength_expr`，**从 `IoStatement` 反射派生** | ✅ `src/io_specifiers.py` 权威 + `tests/unit/test_io_specifier_authority.py`（四段）；`implicit_resolver`/`parser` 改为读权威（`86889133`） |
| `_CHAR_EXPR_IO_SPECS` | 枚举型 | 8 项 | ✅ 同 `src/io_specifiers.py`；`parser.py` 的本地副本已删 |

> **清单已清空（2026-09-13）。** 清空的关键是最后一条的前置发现：
> `IoStatement` 自己并没有声明全部说明符 —— 9 个由 parser 用 `setattr` 动态塞入、
> 不在 `dataclasses.fields()` 里，所以"从节点推导"这条守卫路线**原理上不可行**。
> **先把权威补成真的可推导，守卫才可能不与被查对象同形。**

> **本表只登记枚举型。** 判据见 2.0 —— 例如 INQUIRE 说明符名在 lexer/parser 里的**字面量个数**是
> **查询型**（新增一个不改 lexer 也能解析），不是风险面；真正的枚举链是 21 条 `*_var` **属性名**
> 在 8 个 Python 文件 + `runtime/io.h` 里的逐层复制，少一层就静默丢值。
> **规模必须附可复现的命令** —— 没有权威就没有基数，写一个复现不出的数字
> 等于在为"无可度量"提供例子。

已建成的权威可作形状参照：`HIR_EXPR_ATTRS_BY_CLASS`、`CONSTRUCT_BODY_ATTRS`、
`cpp_stmt_body_attrs`，守卫分别在 `tests/unit/test_hir_expr_position_authority.py`、
`test_hir_body_attr_authority.py`、`test_cpp_stmt_body_attrs.py`。

### 🔴 铁律 17 — 未知值的分派不得静默兜底

枚举分派的**最后一个分支**不得无条件返回一个"看起来合理"的值。
未知成员必须 raise（`PipelineError` 子类）。

**现存反例：** `src/abi/call_lowering.py:155-156`
```python
    # Default: literal-style wrapping.
    return CppF2CArg(inner=arg_expr, ...), extra_stmts, tc, None
```
包装器不认识的 ABI 类 → 静默产出 `f2c_arg(x)` **且不带隐藏字符串长度**。
后果：一个 CHARACTER 实参静默丢掉长度槽，被调方读到从未给它的参数。

**更坏的是配套测试**：`tests/unit/test_abi_call_lowering.py:161`
`test_unknown_abi_default_f2c_arg` **把这个缺陷断言成了正确行为**。
**守卫与缺陷同形。** 遇到"测试断言了兜底行为"，要判它是契约还是缺陷的固化。

### 🔴 铁律 14 — 零死代码、零重复实现

**死代码** = 声明了但没有任何读者（字段、常量、导入、局部、分支臂、配置）。
**重复实现** = 同一语义在两处各写一遍。

两者都是"单一真源被破坏"的表现形式。典型：
- `tests/unit/test_hir_child_attr_completeness.py:75` `WRAPPER_CLASSES`
  **定义了但从未被引用** —— 它读起来像"wrapper 类已覆盖"，实则什么都没断言。
- `src/abi/call_lowering.py` 的 `subroutine_dummy` 臂是**有臂无生产者**的死臂
  （`call_abi_classifier.py` 的两个分类器都不产出它）。
- `src/hir/nodes.py:207-213` 的 `arg_abi` docstring 是词汇表的**第三份手工副本**：
  列了 `subroutine_dummy`（不存在），漏了 `omitted` / `external_dummy`（存在）。
  **陈旧名比缺失更坏** —— 它让按文档核对的人以错误的理由通过。

**检测命令：**
```bash
python3 -m vulture src/ --min-confidence 80
grep -rn "def _[a-z_]*(" src/ | awk -F: '{print $3}' | sort | uniq -d   # 同名私有函数
```

### 🔴 铁律 3 — 不手动名字 mangling

`name + "_"` / `f"{name}_"` 这类字符串拼接构造标识符必须走 `safe_ident()` /
`emit_abi_func_name()`，不得手拼。

**检测命令：** `grep -rnE '\bname\s*\+\s*["'\''_]' src/ --include="*.py"`

### 🔴 铁律 6d — 不按 ABI 命名约定的文本前缀匹配 / 不重复实现命名规则

名字 mangling 的规则**只有一处**（`src/abi/mangle.py` 的 `safe_ident` +
`src/abi/names.py`）。任何 `.startswith("_f2c_")` 之类的文本判断都是把规则抄了第二遍。

**检测命令：** `grep -rnE '\.startswith\(.(_f2c_|__f2c)' src/`

### 🔴 铁律 2 — 不硬编码 `f2c::xxx` 运行时字符串

**真源：** `src/intrinsics.py`（内建→C++ 函数名）、`src/type_mapping.py`
（Fortran 类型→C++ 类型模板名）、`src/abi/names.py`（ABI 名构造）。
emitter 必须通过 `runtime_name()` / type_mapping helper 查表后发射。

**检测命令：**
```bash
grep -rnE '"f2c::' src/ --include="*.py" | grep -vE '(intrinsics|type_mapping)\.py'
```

### 🔴 铁律 12 — 类型映射表的 KIND × flag 组合必须完整覆盖

`KIND` 选择符 × 编译期 flag（`-i4/-i8/-r4/-r8`）的组合必须**穷尽**。
不穷尽 = 某个组合静默落到默认宽度。

**检测命令：**
```bash
python3 -m pytest tests/unit/test_type_reverse_authority.py tests/unit/test_abi_types.py -q
```

---

## 2.2 结构化判断（不靠文本）

### 🔴 铁律 1 — 不按文件名/标识符名前缀分支
**例外：** 内建函数名查 `intrinsics.py`、`__name__ == "__main__"`、Fortran 关键字类型检查。
**检测命令：** `grep -rnE "if\s+.*\b(name|file|path|stem)\b.*==\s*['\"]" src/ --include="*.py"`

### 🔴 铁律 6 — 不对渲染文本做 regex / 等值判断
`.render()` 的输出不得进入 `re.match/search/findall`，也不得参与 `==`/`in` 比较。
正确做法：用 `isinstance` / 结构化谓词判断 CppIR 节点。
（`conftest.py:27 equiv_ref_names()` 是反-`.render()` 的共享结构性遍历器，复用它。）

### 🔴 铁律 6b — 不对类型 name 文本做子串判断
像 `startswith("f2c_i")` 这种判断用**结构化谓词**（`is_float_cpp_type` 等）代替。

### 🔴 铁律 6c — 内建特判键在 Fortran 内建名上
不键在解析后的 C++ 运行时名上。

### 🔴 铁律 4 — 不在 CppIR/emitter 层写 Fortran 格式转换

### 🔴 铁律 5 — 不在 lowering 层做 Fortran 类型推断
（I-N 规则等必须走 `ctx.implicit_types`。）

**检测命令：** `grep -rnE "in\s+'[ijklmn]+'" src/lowering/ --include="*.py"`
（纯 grep 类命令**退出码 1 = 无命中 = 合规**，不要误判为命令失效。）

---

## 2.3 静默失败

### 🔴 铁律 7 — 不静默吞异常

`except Exception: pass` / `except Exception: return None` 这类写法，
**先判权威的契约**：如果被调函数对"无法解析"已经返回 `None`，那这个 `try`
只可能吞掉 bug —— 而它会把 bug 变成静默降级。

**检测命令（AST，不是 grep）：**
```bash
python3 - <<'PY'
import ast, pathlib
for f in sorted(pathlib.Path('src').rglob('*.py')):
    t = f.read_text(errors='ignore')
    try: tree = ast.parse(t)
    except SyntaxError: continue
    for n in ast.walk(tree):
        if isinstance(n, ast.ExceptHandler):
            body = n.body
            if len(body) == 1 and isinstance(body[0], (ast.Pass, ast.Return)):
                print(f"{f}:{n.lineno}  except → {type(body[0]).__name__}")
PY
```
注意：`test_arch_guards.py::test_no_bare_except_pass` 只抓裸 `except:`，
**不抓 `except Exception: return None`** —— 后者要靠这条命令。

### 🔴 铁律 11 — 诊断必须能追溯到 Fortran 源位置
外挂映射，不侵入节点。

---

## 2.4 跨层与架构

### 🔴 铁律 8 — 不跨层导入

| 禁止 | 执行处 |
|---|---|
| `lowering/` → `passes/` | `test_layer_imports.py` + `lint-imports` |
| `cpp_ir/` → `hir/` | 同上 |
| `cpp_ir/` → `passes/` | 同上 |
| `passes/` → `lowering/`（除编排器 `lower_to_cppir.py`） | 同上 |
| `abi/` → `hir/` | 仅 `test_layer_imports.py`（**无 import-linter 契约**） |
| `cpp_ir/` → `lowering/` | **无守卫，只能手查** |
| `passes/` → `cpp_ir/` | **已知偏离**（40+ 处，设计使然） |

**检测命令：** `python3 -m pytest tests/unit/test_layer_imports.py -q && .venv/bin/lint-imports`

> **工具不在你的 PATH 上 ≠ 没安装。** `lint-imports` 装在 `.venv/bin/`，
> 由 `.githooks/pre-commit`（`core.hooksPath=.githooks`）的 `find_tool` 定位后
> **每次提交都跑**（4 条契约）。裸 shell 里 `lint-imports` 报 command not found，
> 而 `python3 -m lint_imports` 报 No module named —— **两个都跑不通的命令，
> 推不出"无调用者"**。查执行处要读 `.githooks/pre-commit` 与 `.venv/bin/`，
> 不是只看 CI 配置。
>
> **import-linter 抓的是直接 import 检查抓不到的东西**：`cpp_ir.blockdata →
> param_expr → hir.nodes`、`cpp_ir.transform → symbol_table → hir.nodes`
> 这类**传递** hir 依赖，`test_layer_imports.py` 只断言直接 import，会放过它们。

### 🔴 铁律 0 — 修复必须落在定义该语义的权威结构上

对每个改动问四个问题：

1. **权威在哪？** 语法在 lexer/parser；声明/类型语义在 HIR；
   Fortran→CppIR 映射在 lowering；C++ 语法在 emitter；运行时语义在 runtime 头；
   名字/类型真源在 `intrinsics.py` / `type_mapping.py` / 符号表。
2. **改对层了吗？** 是否触碰了那个权威结构（或明确声明为何不能）？
3. **是代理吗？** 不改权威就能通过当前测试的修复，必然是给实例打的特判。
   判据：去掉这个修复，换一个形式上不同但同类的输入，行为是否仍正确？
4. **有旁路吗？** 是否新建了 sidecar 集合 / 文本反推 / 特判分支（铁律 1/6/6b）？

**检测命令：** `python3 -m pytest tests/unit/test_arch_guards.py tests/unit/test_type_name_judgment_guards.py -q`

### 🔴 铁律 13 — 符号表必须有程序单元作用域隔离

---

## 2.5 确定性与卫生

### 🔴 铁律 10 — 生成输出必须确定（无哈希种子漂移）

**已知未修**：`parse.json` 的 `uses` 列表顺序来自 Python `set` 的哈希序。
后果：**任何"树 diff = 0"的判据必须写成"生成的 `.cpp` diff = 0 文件"**，
不能写"整棵树 diff = 0"。

**检测命令：** `python3 -m pytest tests/unit/test_codegen_determinism.py tests/unit/test_pass_diagnostics.py -q`

### 🔴 铁律 9 — 不修改 `_C_KEYWORDS` 或 `BLACKLIST`

### 🔴 铁律 15 — 零变通补丁

### 🟡 建议 10–18（Pass 元数据 / ctx 字段 / 回归测试 / validation 纳入 / docstring /
返回类型注解 / CI 通过 / `produces` 一致 / `preserves` 实现或移除）

### 🟡 H1–H10 代码卫生

| # | 规则 | 严重度 |
|---|------|--------|
| H1 | 无调试痕迹（`print("here")` / `pdb.set_trace()` / `breakpoint()` / `TODO: remove`） | 🔴 |
| H2 | 无硬编码文件路径（`/home/...`、`C:\...`）或 IP | 🔴 |
| H3 | 库代码无 `sys.exit()`（应 raise `PipelineError` 子类） | 🔴 |
| H9 | 无 `.bak`/`.orig`/`~`/`__pycache__` 进入版本控制 | 🔴 |
| H4 | 无魔法数字无命名常量（哨兵值除外） | 🟡 |
| H5 | 无 >3 行完全相同的复制块 | 🟡 |
| H7 | 无 `os.getenv()` 驱动行为分支 | 🟡 |
| H8 | CI / lint / typecheck 配置存在且通过；缺失須显式说明 | 🟡 |
| H10 | 无 `isinstance` 级联超过 5 分支 | 🟡 |
| H6 | 函数超过 50 行且无单一职责拆分 | 🟢 |

**H6 检测：**
```bash
python3 -c "
import ast, pathlib
for f in sorted(pathlib.Path('src').rglob('*.py')):
    for n in ast.walk(ast.parse(f.read_text())):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            ln = n.end_lineno - n.lineno
            if ln > 50: print(f'{f}:{n.lineno} {n.name} ({ln} lines)')
"
```

---

# 第三部分 · 处置：发现之后怎么办

## 3.1 每条发现必须三分类

**这是收敛判据的输入，不是可选项。**

| 类 | 含义 | 处置 |
|---|---|---|
| **(a)** | **已有守卫却没抓住** | **修守卫，不要补成员。** 典型：某族守卫已装好，同类又冒一条 ⇒ 说明守卫的待查集合是手写的（自指）。 |
| **(b)** | 属于"已登记但未建守卫"的枚举型词汇表 | **建权威 + 四段守卫**，从铁律 16 的清单划掉。**这是唯一能让该类停止产出发现的处置。** |
| **(c)** | 语义单点（没有权威可去重：某函数里的 Fortran 语义算错） | 进**对拍矩阵的 XFAIL 清单**，逐条修。 |

**无法归类的发现说明归类本身有问题，先解决归类。**

## 3.2 修实例 vs 修形状

```
发现"缺 X" → 补上 X                ← 让这一轮绿，形状继续产出发现
发现"缺 X" → 建 X 所在的权威 + 守卫  ← 让该形状不可能再产出发现
```

判定方法：问"下一个同类输入会不会再产出同类发现"。会 ⇒ 你在修实例。

## 3.3 测试先提交

**无失败测试不改 `src/`。** 红测试与修复**分开提交**。
守卫必须做**变异验证**（回撤修复确认开火），不空转。

---

# 第四部分 · 收敛判据

## 4.1 两个假的停止条件

**"审计零发现"不是停止条件。** 搜索空间不可穷尽（见第一部分）。

**"守卫全绿"不是停止条件。** 门禁要求每轮全绿 ⇒ 该条件恒真 ⇒ 零信息量。

## 4.2 真判据

> **一轮审计的全部发现落进 (c)，且对拍矩阵的 XFAIL 清单为空。**

**这个条件不恒真**：两个清单（"已登记未建守卫的词汇表"与"对拍 XFAIL"）
起始都非空，且只能靠做事清空。

**它还能识别守卫失败**：若某族守卫已建好却又报同类，那是 (a) ——
**守卫没守住，要修守卫**，而不是"又发现一个"。

## 4.3 为什么需要 (c) 与对拍矩阵

(a)/(b) 治的是"**新增**漏一层"。
"**已经错了但没人试过**"只能靠差分测试：拿 gfortran 当参考实现，把

```
描述符 × 宽度 × 位数 × 符号/空白/比例控制 × 取值类
（零 / 负零 / 正常 / 次正规 / 极值 / 中点 / 进位边界 / Inf / NaN）
```

跑穿。这类缺陷**全部**落在这个**有限叉积**的某一格里 —— 有限即可穷尽，即可收敛。

**实测语料缺口**（解释了为什么这类缺陷能全过 e2e）：
`tests/e2e_single/` + `tests/e2e_multi/` 里含 `G12` 的夹具 **0 个**、
含 `Infinity` 的 **0 个**、含 `STREAM=` 的 **0 个**。
**"语料里没有" ≠ "不可达"** —— grep 计数 0 是文本事实，不是可达性证明。

**夹具落点**：`tests/unit/test_*.py`（数据驱动 `CASES`，gfortran 参考 +
`run_pipeline.py` 生成 + `g++` 编译 + 逐字节比对），或 `tests/e2e_single/`。
**不新建脚本。**

---

# 第五部分 · 工作流与输出

## 5.1 工作流

```
① 读铁律 16 的"未建守卫清单" → 逐条建权威 + 守卫（清空清单的唯一方式）
② 逐条铁律扫描目标代码 → 每条发现三分类 (a)/(b)/(c)
③ (a) 修守卫；(b) 建权威+守卫并划掉；(c) 进对拍 XFAIL
④ 严重度排序 → 影响分析 → 输出报告（含分类统计）
```

**审计范围是全部项目，不是上一轮的改动面。** 局限在 diff 上等于只测回归，
正是第一部分①的失效模式。

## 5.2 输出格式

每条发现：

```
### 发现 N
- **严重度：** 🔴 阻塞 / 🟡 警告 / 🟢 建议
- **分类：** (a) 守卫失效 / (b) 未建守卫的词汇表 / (c) 语义单点
- **违规：** 铁律 N / 建议 N / H-N
- **位置：** file:line ~ line
- **影响：** （该模式的具体后果）
- **方向：** （抽象修复思路，不包含项目特定数据）
```

**报告尾部必须给分类统计**，例如：

```
本轮 6 条：0 条 (a)、2 条 (b)、4 条 (c)
未建守卫清单：3 → 2
对拍 XFAIL：7 → 5
```

**这个分布本身就是收敛信号**：(a) 与 (b) 应随轮次趋零；
(c) 的量由 XFAIL 数直接反映，它必须单调下降到 0。

系统性违规时附加：

```
## 结构性问题
（一段关于结构性反模式和重构方向的说明）
```

## 5.3 约束

- **绝不**输出包含真实业务数据、用户 ID、环境名或项目特定值的示例代码
- 建议抽象时只展示接口/协议骨架，占位符用通用名称
- 具体描述什么错了、为什么错，修复方案保持通用
- 临时文件只允许写入被 `.gitignore` 覆盖的目录（`build_*/`、`tests/cache/` 等）

## 5.4 与其他文档的关系

- **AGENTS.md** — 编码行为准则 + 架构参考 + 脚本索引
- **code-review SKILL.md**（本文档）— 规范铁律 + 检测命令 + 收敛判据
- 铁律是两者的交集：AGENTS.md 引用铁律，本文档逐条检查铁律
