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
- **检测模式：** `.render()` 后紧跟 `re.match()` / `re.search()` / `re.findall()`。正确做法是用 `isinstance` 判断 CppIR 节点
- **检测命令：**
  ```bash
  grep -nE '\.render\(\).*re\.(match|search|findall|sub)' src/ --include="*.py"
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
- **⚠️ 可自动化性：** 上述命令需手动替换 `<cfg>` 和 `<out>` 占位符，无法直接集成到 CI。审查时若频繁触发此检查，应将检测逻辑封装为 `scripts/check_determinism.py`。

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
  python3 -c "
  from src.type_mapping import map_fortran_type_to_cpp
  # 对 INTEGER/REAL/LOGICAL/COMPLEX/CHARACTER 所有常见 KIND 枚举映射表
  for ft in ['INTEGER', 'REAL', 'LOGICAL', 'COMPLEX', 'CHARACTER']:
      for kind in [1,2,4,8,16]:
          for flags in [(False,False,False), (True,False,False), (False,True,False), (True,True,False)]:
              try:
                  r = map_fortran_type_to_cpp(ft, kind, *flags)
                  assert r is not None, f'empty mapping: {ft} KIND={kind} flags={flags}'
              except Exception as e:
                  print(f'GAP: {ft} KIND={kind} flags={flags} -> {e}')
  print('done')
  "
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
- **检测命令：**
  ```bash
  grep -rn "def " src/ --include="*.py" | grep -v "__init__" | grep -v "->" | grep -v "^.*:#" | head -30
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
  # TODO: 实现为 scripts/check_pass_metadata.py 并加入 CI
  print('manual review required — see scripts/check_pass_metadata.py')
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
