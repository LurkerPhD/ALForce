---
name: code-review
description: '严格代码审查：逐条检测硬编码值、跨层违例、静默吞异常、regex-on-render、非通用模式、非确定性输出、静默降级路径、span缺失、类型映射空洞。以本文档铁律为唯一规范源。返回严重度排序的发现列表。触发词：code review, review, audit, inspect code, check code, code reviewer, 代码审查。'
argument-hint: '[文件或glob] — 对照铁律审查代码'
user-invocable: true
---

# code-review — DeepF2C 代码审查规范

> **本文档是 DeepF2C 代码规范的唯一源。** 任何 `src/` 修改必须通过以下铁律检查。

## 审查清单

### 🔴 铁律 1 — 不按文件名/标识符名前缀分支
- **检测模式：** 对特定标识符、文件名、路径做硬编码字符串比较（`if name == '...'`、`if path.startswith('...')` 等）
- **例外：** Fortran 内建函数名查 `intrinsics.py` 表、`__name__ == "__main__"`、Fortran 关键字类型检查
- **检测命令：**
  ```bash
  grep -nE "if\s+.*\b(name|file|path|stem)\b.*==\s*['\"]" src/
  ```

### 🔴 铁律 2 — 不硬编码 `f2c::xxx` 运行时字符串
- **检测模式：** Python 源码中出现 `"f2c::xxx"` 字符串常量（非 `#include` 引用）
- **合法位置：**
  - `src/intrinsics.py` — Fortran 内建函数→C++ 运行时**函数名**的真源（`FORTRAN_INTRINSIC_TO_C`）
  - `src/type_mapping.py` — Fortran 类型→C++ 运行时**类型模板名**的真源（`f2c::arr`、`f2c::fstring<>` 等）
  - `src/runtime/` — C++ 头文件中的模板定义
  - emitter 通过 `runtime_name()` / type_mapping helper 查表后的发射
- **检测命令：**
  ```bash
  grep -nE '"f2c::' src/ --include="*.py" | grep -vE '(intrinsics|type_mapping)\.py'
  ```

### 🔴 铁律 3 — 不手动名字 mangling
- **检测模式：** `name + "_"`、`f"{name}_"` 等字符串拼接构造标识符，不走 `safe_ident()` / `emit_abi_func_name()`
- **检测命令：**
  ```bash
  grep -nE '\bname\s*\+\s*["'\''_]' src/ --include="*.py"
  ```

### 🔴 铁律 4 — 不在 CppIR/emitter 层写 Fortran 格式转换
- **检测模式：** emitter.py 或 cpp_ir/ 中出现 Fortran FORMAT 字符串（`'(I5)'`、`'(F10.2)'`）或 HIR 节点 import
- **检测命令：**
  ```bash
  grep -rn "hir\." src/cpp_ir/ --include="*.py"
  grep -nE "'\([A-Z]\d" src/cpp_ir/emitter.py
  ```

### 🔴 铁律 5 — 不在 lowering 层做 Fortran 类型推断
- **检测模式：** `lowering/` 中出现 `first in 'ijklmn'`（I-N 规则）、硬编码默认类型不走 `ctx.implicit_types`
- **检测命令：**
  ```bash
  grep -nE "in\s+'[ijklmn]+'" src/lowering/ --include="*.py"
  ```

### 🔴 铁律 6 — 不对渲染文本做 regex 匹配
- **检测模式：** `.render()` 后紧跟 `re.match()` / `re.search()` / `re.findall()`，以及
  `.render()` 输出参与**等值/包含判断**（`.render() not in ("", "{0}")`、`.render() == "..."`）。
  正确做法是用 `isinstance` / 结构化谓词判断 CppIR 节点（如 `.render() not in ("", "{0}")`
  应改为 `is_zero_init(expr)` 谓词，检查 `CppLiteral(value="0")` / 空节点，绝不比对渲染文本）。
- **检测命令：**
  ```bash
  grep -nE '\.render\(\).*re\.(match|search|findall|sub)' src/ --include="*.py"
  grep -nE '\.render\(\)\s*(not )?in \(|\.render\(\)\s*==' src/ --include="*.py"
  ```

### 🔴 铁律 6b — 不对类型 name 文本做子串判断 / 不把 C++ 语法拼进类型 name
- **检测模式（2026-08 实测漏网，已全量清除）：**
  1. `'<text>' in <expr>.type.name`、`'common_ref<' in t.name`、`'ptr_array' in t.name`
     —— 用渲染文本反推 CppIR 类型语义。正确做法：`isinstance(t, CppReferenceType)`、
     `t.kind == KIND_COMMON_REF`（`CppTemplateType.kind` 常量）等结构化判断。
  2. `CppFundamentalType(f"{n}&")` / `CppFundamentalType(f"{n}*")` /
     `CppNamedType(name=f"...<...")` —— 把 C++ 语法（`&`、`*`、模板参数）
     编码进类型节点 name。正确做法：`CppReferenceType` / `CppPointerType` /
     `CppTemplateType(kind=..., name=...)`，拼写由 `abi/types.py::type_to_string` 发射。
- **自动化守卫（pytest，随 run.py Unit 阶段执行）：**
  `tests/unit/test_type_name_judgment_guards.py` — 三个测试分别拦截
  `.type.name` 子串判断、模板 kind 子串判断（common_ref/ptr_array/scalar_ptr/hollerith）、
  类型构造 name 拼接 C++ 语法。新增 src/ 代码若引入这些模式，回归即失败。
- **检测命令（人工复核时用）：**
  ```bash
  grep -rnE "'[a-z_]+' in .*\.type\.name" src/ --include="*.py"
  grep -rnE "Cpp(Fundamental|Named)Type\(f?\"[^\"]*[&*<]" src/ --include="*.py"
  python3 -m pytest tests/unit/test_type_name_judgment_guards.py -q
  ```

### 🔴 铁律 6c — 内建特判键在 Fortran 内建名上，不键在解析后的 C++ 运行时名上
- **检测模式：** `c_name == "strlen"`、`c_name == "present_"`、`c_name == "f2c::reshape"`、
  `c_name.startswith("static_cast<")` —— 分支键用 `FORTRAN_INTRINSIC_TO_C` **解析后的运行时值**。
  正确做法：用 Fortran 内建名（`expr.name.upper() == "PRESENT"`）。表值一旦改名
  （实证：`"LEN": "strlen"` → `"f2c::len"`，`c_name == "strlen"` 分支**静默死亡**），
  键在表值上的分支会无声失效。
- **检测命令：**
  ```bash
  grep -rnE 'c_name\s*==\s*"|c_name\.startswith\("' src/lowering/ --include="*.py"
  ```

### 🔴 铁律 6d — 不按 ABI 命名约定的文本前缀匹配
- **检测模式：** `name.startswith("_f2c_len_")`、`name.startswith("_f2c_equiv_")` ——
  用运行时变量名的前缀约定反推其语义角色。正确做法：在生成处打标记属性
  （`CppParam.is_hidden_len` / `CppVarDecl.is_equiv_buffer`），或在拥有命名约定的模块
  （`src/abi/calling.py` / `src/lowering/equiv_hir.py`）暴露 `is_hidden_len_param()` /
  `is_equiv_buffer_name()` 帮助函数，消费方调用它——命名约定只有一个权威。
- **检测命令：**
  ```bash
  grep -rnE '\.startswith\("_f2c_' src/lowering/ src/passes/ --include="*.py"
  ```

### 🔴 铁律 7 — 不静默吞异常
- **检测模式：** `except Exception:` 块内只有 `pass` / 赋默认值 / `return`，无诊断输出
- **⚠️ 守卫测试盲区：** `test_no_bare_except_pass` 只检查裸 `except:`，不覆盖 `except Exception: pass`。审查时必须两者都查。
- **⚠️ 降级路径盲区：** 即使有诊断输出（`note()` 等），若在 `except` 块内回退默认值并继续执行（如 SAVE 变量初始化渲染失败 → 零初始化），仍可能掩盖真实语义缺陷。审查时必须逐条评估该降级语义是否可证明正确，否则应改为致命错误。
- **检测命令：**
  ```bash
  # 裸 except: 或 except Exception: 后紧跟 pass/return/赋值默认值
  grep -nE "except(\s+Exception)?\s*:" src/ --include="*.py" -A2 | grep -E "pass|return None|return$|return \[\]|return \{\}"
  # 降级路径：except 块内赋值默认值并继续执行（无论是否有诊断输出）
  grep -rnE "except(\s+\w+)?\s*:" src/ --include="*.py" -A3 | grep -E "=\s*\{?['\"]?0|continue"
  # except Exception as e: 块内仅 print/log 后继续执行（同样属于静默吞异常）
  grep -rnE "except(\s+\w+)?\s*:" src/ --include="*.py" -A3 | grep -E "(print|log|note|warning)\(.*\)$"
  ```

### 🔴 铁律 8 — 不跨层导入
- **检测模式：** 禁止方向：
  - `cpp_ir/` → `lowering/` 或 `passes/`
  - `passes/` → `lowering/`（仅 `lower_to_cppir.py` 例外）
  - `abi/` → `hir/`
  - `lowering/` → `passes/`
  - `passes/` → `cpp_ir/` 直接导入（应通过 `lowering/` 间接走）
- **检测命令：**
  ```bash
  python3 -m pytest tests/unit/test_layer_imports.py -q
  ```
- **⚠️ 当前测试盲区：** `test_layer_imports.py` 尚未覆盖 `abi/ → hir/`、`cpp_ir/ → lowering/`、`passes/ → cpp_ir/` 三个方向。审查时必须人工确认这些导入方向未违规。

### 🔴 铁律 9 — 不修改 `_C_KEYWORDS` 或 `BLACKLIST`
- **检测模式：** 任何对 `_C_KEYWORDS`、`BLACKLIST`、`run_blacklist.json` 的修改
- **检测命令：**
  ```bash
  grep -nE "BLACKLIST|_C_KEYWORDS" src/ --include="*.py"
  ```

### 🔴 铁律 10 — 生成输出必须确定（无哈希种子漂移）
- **检测模式：** 发射/打包路径依赖 dict/set 迭代顺序（`for k in dict`、`set(...)` 遍历拼装输出），导致 `PYTHONHASHSEED` 不同时生成的 C++ 字节不一致。非确定性输出会破坏增量构建与 EDD 的 DIFF 比对，是编译器红线。
- **检测命令：**
  ```bash
  for s in 0 1 2; do PYTHONHASHSEED=$s python3 run_pipeline.py --config <cfg> --force; cp -r <out> /tmp/out.$s; done
  diff -r /tmp/out.0 /tmp/out.1 && diff -r /tmp/out.1 /tmp/out.2
  ```
- **⚠️ 可自动化性：** 上述命令需手动替换 `<cfg>` 和 `<out>` 占位符，无法直接集成到 CI。审查时若频繁触发此检查，应将检测逻辑封装为 `scripts_v2/util/check_determinism.py`。

### 🔴 铁律 11 — 诊断必须能追溯到 Fortran 源位置（外挂映射，不侵入节点）

**背景：** CppIR 节点类（`CppVarDecl`、`CppBinaryOp`、`CppExprStmt` 等）**不包含** `span` 参数——这是有意的设计约束（CppIR 层只表达 C++ 语义，不承载 Fortran 位置）。因此"为 lowering 构造的每个节点传入 span"在架构上不可行，规范不得要求该模式。

- **检测模式：**
  1. CppIR 节点类被添加 `span` 参数 → 违例（破坏 CppIR 层语义纯净性，且需要 HIR 层先有行号）。
  2. 诊断路径（`validation.py`、`emitter` 错误分支、lowering 的 `note()/error()`）在报告 V001-V005 或 lowering 错误时，若错误涉及某个具体 Fortran 构造而消息中不含该构造的源文件/行号 → 违例。正确做法是 lowering 在产生 CppIR 节点时，通过**外挂映射表**（例如 `Dict[CppIR节点id → Fortran位置]`）记录位置，诊断时用 `node` 查表回填。
  3. 注意：HIR 层目前也**没有**行号字段（`HirUnit` 仅有 `source_file`）。若后续要为诊断提供精确行号，需先在 AST→HIR 转换时把 lexer 的 `Token.line` 带入 HIR 节点——这是前置工程，不得绕过。
- **检测命令：**
  ```bash
  # 1) CppIR 节点类是否被错误添加 span 参数
  grep -rnE "span.*=|def __init__.*span" src/cpp_ir/ --include="*.py"
  # 2) 诊断消息是否全部不含任何位置信息（纯死信）
  grep -rnE '_diag\("V\d|note\("N\d|error\("E\d' src/ --include="*.py" | head -30
  ```

### 🔴 铁律 12 — 类型映射表 Fortran KIND × flag 组合必须完整覆盖
- **检测模式：** `src/type_mapping.py` 中，给定任何合法的 `(FortranType, is_i8, is_r8, is_fno_automatic)` 组合，映射结果不可为 `None` 或落入未定义分支。遗漏组合将导致生成的 C++ 类型与 Fortran ABI 不兼容，产生静默数值错误。
- **检测命令：**
  ```bash
  # 枚举所有 Fortran 内建类型 KIND 组合，验证映射表无空洞
  # 注意：真实解析入口是 fortran_to_cpp_type（SKILL 曾写 map_fortran_type_to_cpp，
  # 该函数不存在——2026-08-09 审计已校正）。
  python3 -c "
  from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
  from src.ast_nodes import ScalarType
  # 对 INTEGER/REAL/LOGICAL/COMPLEX/CHARACTER 所有常见 KIND 枚举映射表
  for base in ['INTEGER', 'REAL', 'LOGICAL', 'COMPLEX', 'CHARACTER']:
      for kind in [1,2,4,8,16]:
          for flags in [TypeMappingFlags(4,4), TypeMappingFlags(8,4),
                        TypeMappingFlags(4,8), TypeMappingFlags(8,8)]:
              try:
                  r = fortran_to_cpp_type(ScalarType(base=base, kind=kind), flags)
                  assert r is not None, f'empty mapping: {base} KIND={kind} flags={flags}'
              except Exception as e:
                  print(f'GAP: {base} KIND={kind} flags={flags} -> {e}')
  print('done')
  "
  ```

### 🔴 铁律 13 — 符号表必须有程序单元作用域隔离
- **检测模式：** Fortran 变量是程序单元（subroutine/function/program）作用域的。符号表若把所有单元的变量（含局部变量）写进同一个扁平 dict（如 `global_symbols`），跨单元同名不同类型变量（标量 dummy vs 数组局部）会互相污染，导致错误代码生成（如标量被当成数组取 `.data()`）。正确设计：作用域栈，`lookup()` innermost-first，局部变量只进所属单元 scope，跨单元实体（子程序/函数/ENTRY 名、COMMON 成员、PARAMETER、EXTERNAL）进全局 scope 0。以下任一迹象均视为违例：
  1. 收集 Pass 遍历所有单元并把局部变量全部塞进单一扁平表，无 `enter_scope`/单元归属；
  2. 出现针对扁平污染的 per-unit 补丁（如按单元重算 `unit_char_vars`、`unit_implicit_rules`）——补丁存在说明作用域缺失，应以作用域隔离根治而非继续打补丁；
  3. 存在设计好的作用域符号表类（`enter_scope`/`lookup` innermost-first）但未接入主路径，同时主路径在用扁平表——死代码掩盖设计缺口。
- **检测命令：**
  ```bash
  # 1) 收集 Pass 是否把局部变量写进单一扁平表（无作用域概念）
  grep -nE "for .* in (ctx\.)?hir_units" src/passes/symbol_collector.py -A3 | grep -E "self\._symbols|global_symbols" 
  # 2) 是否存在"作用域已接入"的迹象：enter_scope / lookup innermost / set_current_unit
  grep -rn "enter_scope\|set_current_unit\|lookup_current" src/ --include="*.py"
  # 3) 变通补丁（症状修补，应根治而非打补丁）：按单元重算集合来规避扁平污染、
  #    注释自认"flat"、"type overwritten"的共享状态
  grep -rnE "unit_\w+_vars|is flat|may have its type overwritten|flat across all" src/ --include="*.py"
  # 4) 防御性 getattr 默认值变通（掩盖属性缺失，应保证符号字段完整解析）
  grep -rnE "getattr\([^,]+,\s*'[a-z_]+',\s*(False|None|0|\[\]|\{\})\)" src/passes/ src/lowering/ --include="*.py"
  ```

### 🔴 铁律 14 — 零死代码、零重复实现（绝对禁令）
- **检测模式：** 仓库在任何时刻都**不允许存在**死代码与重复实现——不是"审计时发现再删"，而是架构上根本不允许其存在。违例形态：
  1. **死代码**：import 但从未实例化/调用的类、从未赋值的 `ctx` 字段、被旧设计替代后遗留的模块/文件、无法触达的分支；
  2. **重复实现**：同类职责存在两套及以上实现且只有其一在管线中被消费（两套符号表、两套类型映射、两份 intrinsic 表、两套 Fortran 类型解析）。
  判断依据：符号被 import 但无实际使用点（排除 `__init__.py` re-export）、字段声明但从未赋值/读取、同一职责在 `src/` 内出现两个及以上定义。
  **后果：** 死代码给审计者和开发者错误的架构信号（"作用域已处理"、"类型已解析"）——实际是未接入的残留；重复实现必然漂移，改一个忘另一个；增大 `grep` 噪音，掩盖真实架构状态。
  **执行：** 任何提交/改动中不得引入死代码或重复实现；审查时发现即**直接删除**并重跑相关测试确认无回归，不允许"保留以备后用"或仅写入报告。新代码优先复用既有权威实现，而非另起一套。
- **检测命令：**
  ```bash
  # 1) 可疑死类/模块：仅被 import 而 lookup 未实例化（用 rg 全库统计调用点）
  rg -n "SymbolTable\b|VarSymbol\b" src/ --include="*.py"
  # 2) 声明的 ctx 字段从未赋值（说明字段是残留）
  python3 -c "
  import re, pathlib
  # 粗查：PassContext 声明的字段在其它文件是否被写入
  for f in sorted(pathlib.Path('src/passes').rglob('*.py')):
      t = f.read_text()
      for m in re.finditer(r'ctx\.(\w+)\s*=', t):
          pass  # 人工核对该字段在 infrastructure.py 有声明且被消费
  "
  # 3) 重复实现：同职责两个类（符号表 / 类型映射 / intrinsics 表）
  rg -n "class .*SymbolTable|class .*Symbol|def fortran_to_cpp|FORTRAN_INTRINSIC_TO_C" src/ --include="*.py"
  ```

### 🔴 铁律 15 — 零变通补丁（workaround）
- **检测模式：** 代码不得以 workaround 掩盖基础缺陷。变通补丁是"活着的债务"：在跑、掩盖根因、比死代码更危险（死代码至少不执行）。任何 workaround 都必须以根治替代。变通补丁的特征（命中任一即违例）：
  1. **绕开权威源**：本应从单一符号表/类型系统取数据，却按上下文（per-unit/局部）重算——如"per-unit 重算变量集合来规避扁平污染"、"compute local names from this unit's own declarations (not gs)"；
  2. **防御性降级**：`getattr(sym, 'is_save', False)` 这类默认值变通掩盖字段缺失/污染，而不是保证符号字段在前置 pass 完整解析；
  3. **注释自认**：注释中出现 "flat"、"may have its type overwritten"、"is flat across all units"、"more reliable than global"、"workaround"、"hack"、"avoid the issue" 等——说明作者知道根因却没修；
  4. **多源重复计算**：同一信息从多个来源计算（HIR 声明 + gs + per-unit 集合），来源之间可能漂移。
  **判定原则：** 一个"fallback"若在掩盖前置依赖缺失（而非处理用户可预见的错误输入），即为变通补丁。正确的做法是保证前置 pass 产出完整、权威、单源的数据，所有消费者从同一来源读取。
- **检测命令：**
  ```bash
  # 1) 注释自认根因未修
  grep -rnE "is flat|type overwritten|flat across|more reliable than|workaround|hack|avoid the|not gs, which is" src/ --include="*.py"
  # 2) 按单元重算变量集合/属性（绕开权威符号表）
  grep -rnE "unit_[a-z_]+_vars|local_arrays|local_vars = set|from this unit's own declarations" src/ --include="*.py"
  # 3) 防御性 getattr 默认值掩盖符号字段缺失
  grep -rnE "getattr\([^,]+,\s*'is_[a-z_]+',\s*(False|None|0)\)" src/ --include="*.py"
  ```

---

### 🟠 建议 10 — Pass 元数据完整
- **检测模式：** Pass 通过 `ctx.X = ...` 或 `ctx.X[key] = val` 写入字段，但 `produces` 中未声明
- **检测命令：** 人工对照 `pipeline_def.py` 的 `produces` 与 Pass 实现中的 `ctx.` 写入

### 🟠 建议 11 — `ctx` 字段全部显式声明
- **检测模式：** `ctx.某个新字段 = ...` 动态属性赋值，而非在 `PassContext` dataclass 中预声明
- **检测命令：**
  ```bash
  grep -nE "ctx\.\w+\s*=" src/passes/ --include="*.py" | cut -d: -f2 | sort -u
  ```

### 🟠 建议 12 — 每次 `src/` 修改都有对应回归测试
- **检测模式：** `src/` 变更后 `tests/` 无新增文件
- **检测命令：**
  ```bash
  git diff --name-only HEAD~1 | grep -cE '^src/'
  git diff --name-only HEAD~1 | grep -cE '^tests/'
  ```

### 🟠 建议 13 — 新 IR 节点纳入 `validation.py` 校验
- **检测模式：** 本次新增/修改的 CppIR 节点类型未纳入 `src/cpp_ir/validation.py`（label 存在性、类型一致性、函数名校验），或校验面未覆盖未定义变量引用、跨作用域泄漏、EQUIVALENCE 别名图一致性
- **检测命令：** 人工对照本次变更涉及的节点类型与 `validation.py` 的 `_validate_*` 函数清单，逐项确认覆盖

### 🟠 建议 14 — 每个 Pass 文件必须有模块/类级 docstring
- **检测模式：** Pass 文件及 Pass 类缺少 docstring，无法从代码获知其职责、读写 ctx 字段、前置条件。当前 `operator_overload_resolve.py` 为零 docstring（206+ 行），另有 9 个 Pass 文件 docstring 不完整。
- **检测命令：**
  ```bash
  # 查找 src/passes/ 下缺少类级 docstring 的 Pass
  grep -L '"""' src/passes/*.py | xargs -I{} sh -c 'echo "MISSING: {}"'
  ```

### 🟠 建议 15 — 所有 public 函数必须有返回类型注解
- **检测模式：** `def xxx(...):` 无 `-> ReturnType`，导致 mypy 无法做类型推断，隐藏类型不匹配 Bug。涵盖 `diagnostics.py`、`lower_to_cppir.py` 等核心模块。
  注：2026-08-09 审计起使用 AST 检测（旧的 `grep "def " | grep -v "->"` 把多行签名里注解在续行的函数误报为缺失——注解在 `)` 行是合法且常见的写法）。
- **检测命令：**
  ```bash
  # AST 精确检测：打印所有无返回注解的函数（含多行签名续行注解）
  python3 -c "
  import ast, pathlib
  for f in sorted(pathlib.Path('src').rglob('*.py')):
      tree = ast.parse(f.read_text())
      for n in ast.walk(tree):
          if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.returns is None:
              print(f'{f}:{n.lineno} {n.name}')
  "
  ```

### 🟠 建议 16 — CI pipeline（lint + typecheck + test）必须存在且通过
- **检测模式：** 项目缺少 `.github/workflows/` CI 配置，缺少 `mypy.ini` 或 `ruff.toml` 静态检查配置。H8 规则检查此项，但当前项目自身尚未满足。
- **检测命令：**
  ```bash
  ls .github/workflows/*.yml 2>/dev/null || echo "NO CI WORKFLOWS"
  ls mypy.ini .mypy.ini pyproject.toml 2>/dev/null || echo "NO TYPE CHECKER CONFIG"
  ```

### 🟠 建议 17 — Pass 的 `produces` 声明必须与实际 `ctx.X =` 写入一致
- **检测模式：** `PassPipeline._validate_deps()` 仅做拓扑排序检查，从未验证 Pass 声明的 `produces` 是否与其 `run()` 方法中的 `ctx.字段 = ...` 写入一致。声明与实际行为不一致会导致依赖链断裂，后续 Pass 读到过期/未初始化数据。
- **检测命令（自动化检查脚本）：**
  ```bash
  python3 -c "
  # 对每个 Pass：解析其 run() 方法中的 ctx.X = 写入，与 produces 声明对比
  # 若 produces 声明了但 run() 未写入 → 虚假声明（虚高 dependent 期望）
  # 若 run() 写入了但 produces 未声明 → 漏声明（可能导致顺序错误）
  # TODO: 实现为 scripts_v2/util/check_pass_metadata.py 并加入 CI
  print('manual review required — see scripts_v2/util/check_pass_metadata.py')
  "
  ```

### 🟠 建议 18 — `preserves` 元数据要么实现去无效化逻辑，要么从 ABC 移除
- **检测模式：** `Pass` ABC 定义 `preserves: Set[str]` 字段，但仅 2 个 Pass 声明（均为空 set），Pipeline 从不读取 `preserves` 做分析无效化。这是死元数据——LLVM 风格的 AnalysisManager 应在某 Pass 修改 `produces` 字段后，将依赖该字段的其他 Pass 结果标记为脏并触发重算。当前不实现此逻辑则 `preserves` 无存在意义。
- **检测命令：**
  ```bash
  grep -rn "preserves" src/ --include="*.py" | grep -v "passes/infrastructure.py" | grep -v "#"
  # 预期：要么存在非空声明 + pipeline.py 中的无效化逻辑，要么完全移除该字段
  ```

---

## 补充代码卫生检查

| # | 规则 | 严重度 |
|---|------|--------|
| H1 | 无调试痕迹（`print("here")`、`pdb.set_trace()`、`breakpoint()`、`TODO: remove`） | 🔴 阻塞 |
| H2 | 无硬编码文件路径（`/home/...`、`C:\...`）或 IP 地址 | 🔴 阻塞 |
| H3 | 无 `sys.exit()` 在库代码中（应 raise `PipelineError` 子类） | 🔴 阻塞 |
| H4 | 无魔法数字无命名常量（-1、0、1 等哨兵值除外） | 🟡 警告 |
| H5 | 无 >3 行完全相同的复制代码块 | 🟡 警告 |
| H6 | 函数超过 50 行且无单一职责拆分 | 🟢 建议 |
| H7 | 无 `os.getenv()` 环境变量驱动行为分支 | 🟡 警告 |
| H8 | CI / lint / typecheck 配置存在且通过（`.github/workflows/`、ruff/mypy/pytest 等）；缺失或未通过须在报告中显式说明 | 🟡 警告 |
| H9 | 无 `.bak`、`.orig`、`~` 后缀、`__pycache__/` 等临时/备份文件进入版本控制 | 🔴 阻塞 |
| H10 | 无 `isinstance` 级联超过 5 个分支（多态应走虚方法/visitor 模式，而非巨型 if-elif 链） | 🟡 警告 |

**H6 检测命令（AST 函数长度扫描）：**
```bash
python3 -c "
import ast, pathlib
for f in sorted(pathlib.Path('src').rglob('*.py')):
    t = ast.parse(f.read_text())
    for n in ast.walk(t):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            ln = n.end_lineno - n.lineno
            if ln > 50:
                print(f'{f}:{n.lineno} {n.name} ({ln} lines)')
"
```

---

## 输出格式

每条违规：

```
### 发现 N
- **严重度：** 🔴 阻塞 / 🟡 警告 / 🟢 建议
- **违规：** 铁律 N / 建议 N / H-N
- **位置：** file:line ~ line
- **影响：** （该模式的具体后果）
- **方向：** （抽象修复思路，不包含项目特定数据）
```

系统性违规时附加：

```
## 结构性问题
（一段关于结构性反模式和重构方向的说明）
```

### 权威层判据（铁律 0 — 修复落在定义该语义的结构上）

修复的判据不是"让当前测试过"，而是"改动定义该行为的权威结构"。审查时对每个
改动问：

1. **权威在哪？** 该语义由哪一层定义——源码语法在 lexer/parser，声明/类型语义
   在 HIR，Fortran→CppIR 映射在 lowering，C++ 语法在 emitter，运行时语义在
   runtime 头，名字/类型真源在 intrinsics.py / type_mapping.py / 符号表。
2. **改对层了吗？** 修复是否触碰了那个权威结构（或明确声明为何不能）？
3. **是代理吗？** 一个不改权威结构就能通过当前测试的修复，必然是给实例打的
   特判——判据：去掉这个修复，换一个形式上不同但同类的输入，行为是否仍正确。
   若只对当前输入成立，就是代理修复，必须打回。
4. **有旁路吗？** 修复是否新建了 sidecar 集合 / 文本反推 / 特判分支（铁律
   1/6/6b / AGENTS.md 规则 #8），而不是让权威结构回答这个问题？

检测命令（提交前必跑）：
```bash
python3 -m pytest tests/unit/test_arch_guards.py tests/unit/test_type_name_judgment_guards.py -q
```

## 约束

- **绝不** 输出包含真实业务数据、用户 ID、环境名或项目特定值的示例代码
- 建议抽象时只展示接口/协议骨架，占位符用通用名称
- 具体描述什么错了、为什么错，修复方案保持通用

## 审查工作流

```
逐条铁律扫描目标代码 → 严重度排序 → 影响分析 → 输出报告
```

## 与 AGENTS.md 的关系

- **AGENTS.md** — 编码行为准则 + 架构参考 + 脚本索引（顶层）
- **code-review SKILL.md** — 编码规范铁律 + 检测命令（本文档）
- 铁律是两者的交集：AGENTS.md 引用铁律，code-review 逐条检查铁律

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
