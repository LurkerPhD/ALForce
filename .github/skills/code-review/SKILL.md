---
name: code-review
description: '严格代码审查：逐条检测硬编码值、跨层违例、静默吞异常、regex-on-render、非通用模式。以本文档铁律为唯一规范源。返回严重度排序的发现列表。触发词：code review, review, audit, inspect code, check code, code reviewer, 代码审查。'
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
- **合法位置：** `src/intrinsics.py`（唯一真源表）、`src/runtime/`（C++ 头文件）、emitter 通过 `runtime_name()` 查表后的发射
- **检测命令：**
  ```bash
  grep -nE '"f2c::' src/ --include="*.py" | grep -v intrinsics.py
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
- **检测命令：**
  ```bash
  # 裸 except: 或 except Exception: 后紧跟 pass/return
  grep -nE "except(\s+Exception)?\s*:" src/ --include="*.py" -A2 | grep -E "pass|return None"
  ```

### 🔴 铁律 8 — 不跨层导入
- **检测模式：** 禁止方向：
  - `cpp_ir/` → `lowering/` 或 `passes/`
  - `passes/` → `lowering/`（仅 `lower_to_cppir.py` 例外）
  - `abi/` → `hir/`
  - `lowering/` → `passes/`
- **检测命令：**
  ```bash
  python3 -m pytest tests/unit/test_layer_imports.py -q
  ```

### 🔴 铁律 9 — 不修改 `_C_KEYWORDS` 或 `BLACKLIST`
- **检测模式：** 任何对 `_C_KEYWORDS`、`BLACKLIST`、`run_blacklist.json` 的修改
- **检测命令：**
  ```bash
  grep -nE "BLACKLIST|_C_KEYWORDS" src/ --include="*.py"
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
