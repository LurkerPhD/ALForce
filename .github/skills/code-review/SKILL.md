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
- **默认单次只读审查（未授权修改代码时）**：只读取目标范围并对照下表铁律输出发现列表（严重度、`file:line` 依据、三分类 `(a)/(b)/(c)` 与本次覆盖边界），**到此为止，不直接改动源码、守卫或全仓代码**。
- **长期治理实施（仅当用户明确要求修复或建设全项目守卫时）**：阅读 [`references/governance-and-convergence.md`](references/governance-and-convergence.md) 按收敛判据分步推进。

## 按需参考页（只读与本次命中分支匹配的文档）

| 场景 / 命中问题 | 必读参考页 |
|---|---|
| 命中**枚举型词汇表**缺失权威/四段守卫、铁律 16/17/14/3/6d/2/12 细节与历史反例 | [`references/single-source-of-truth.md`](references/single-source-of-truth.md) |
| 授权开展**长期全仓治理**、建守卫或对拍矩阵收敛 | [`references/governance-and-convergence.md`](references/governance-and-convergence.md) |

---

## 前置分类：查询型 vs 枚举型（2.0）

| | 形状 | 新增成员时 | 义务 |
|---|---|---|---|
| **查询型** | `if x in TABLE` / `TABLE.get(x)` | 消费者无需改 | 无覆盖义务（如 `FORTRAN_KEYWORDS` 不报违规） |
| **枚举型** | `if x == "a": … elif x == "b": …` 或多处并列处理 | 需改多处（`> 1` 处） | 受 **🔴 铁律 16** 约束 |

---

## 铁律与检测清单

### 2.1 单一真源（细节与扫描脚本见 [`references/single-source-of-truth.md`](references/single-source-of-truth.md)）
- **🔴 铁律 16**：枚举型词汇表必须**单一权威** + **四段派生守卫**（反射/AST 派生非手工列举、双向、非平凡下界、无陈旧名）放 `tests/unit/test_*.py`，并做变异验证；禁“缺哪个补哪个”式修实例。
- **🔴 铁律 17**：未知值分派严禁静默兜底，必须 raise（`PipelineError` 子类）。
- **🔴 铁律 14**：零死代码、零重复实现（`python3 -m vulture src/ --min-confidence 80`）。
- **🔴 铁律 3**：禁止手拼名字 mangling，统一走 `safe_ident()` / `emit_abi_func_name()`。
- **🔴 铁律 6d**：禁止 `.startswith("_f2c_")` 等按 ABI 命名规则做文本判断。
- **🔴 铁律 2**：禁止硬编码 `"f2c::..."`（`intrinsics.py` / `type_mapping.py` / `abi/names.py` 为真源）。
- **🔴 铁律 12**：类型映射 `KIND × 编译期 flag` 必须完整覆盖（`pytest tests/unit/test_type_reverse_authority.py tests/unit/test_abi_types.py -q`）。

### 2.2 结构化判断（不靠文本）
- **🔴 铁律 1**：禁止按文件名/标识符名前缀分支（内建名查表、`__name__ == "__main__"`、关键字类型检查除外）。
- **🔴 铁律 6 / 6b / 6c**：禁止对 `.render()` 文本做正则/`==`/`in` 或对类型 `name` 做子串判断（用结构化谓词与 `equiv_ref_names()`）；内建特判须键在 Fortran 内建名上。
- **🔴 铁律 4 / 5**：CppIR/emitter 不写 Fortran 格式转换；lowering 不做 Fortran I-N 类型推断（必须走 `ctx.implicit_types`）。

### 2.3 静默失败
- **🔴 铁律 7**：禁止 `except Exception: pass` / `return None` 静默吞异常（注意 `test_no_bare_except_pass` 只抓裸 `except:`，须用 AST 核查 `return None`）。
- **🔴 铁律 11**：诊断必须能通过外挂映射追溯到 Fortran 源位置，不侵入节点。

### 2.4 跨层与架构
- **🔴 铁律 8**：严禁跨层导入（`lowering → passes`、`cpp_ir → hir/passes`、`passes → lowering` 除 `lower_to_cppir.py`、`abi → hir`、`cpp_ir → lowering`），检查命令：`pytest tests/unit/test_layer_imports.py -q && PYTHONPATH=src .venv/bin/lint-imports`（`.venv/bin/lint-imports` 存在于 `.githooks/pre-commit`，勿因 PATH 缺失误判无调用者）。
- **🔴 铁律 0**：修复必须落在定义该语义的权威结构上，不打代理补丁/旁路集合（`pytest tests/unit/test_arch_guards.py tests/unit/test_type_name_judgment_guards.py -q`）。
- **🔴 铁律 13**：符号表必须保持程序单元作用域隔离。

### 2.5 确定性与卫生
- **🔴 铁律 10**：生成输出必须确定（不受 `PYTHONHASHSEED` 影响；注 `parse.json` 的 `uses` 已知受 set 顺序影响，树比较判据限定在生成的 `.cpp` diff 0；`pytest tests/unit/test_codegen_determinism.py tests/unit/test_pass_diagnostics.py -q`）。
- **🔴 铁律 9 / 15**：禁止修改 `_C_KEYWORDS` 或 `BLACKLIST`；零变通补丁。
- **🟡 建议 10–18**：Pass 元数据 / `ctx` 字段 / 回归测试 / validation 纳入 / docstring / 返回注解 / CI / `produces` & `preserves` 一致性。
- **🟡 H1–H10 代码卫生**：🔴 无调试残留（`print`/`pdb`/`breakpoint`） / 无硬编码 `/home/...` 或 IP / 库代码无 `sys.exit()` / 无 `.bak|.orig|~|__pycache__`；🟡 无魔法数字 / 无 >3 行重复块 / 无 `os.getenv()` 驱动逻辑分支 / CI & lint 配置齐备 / 无 >5 臂 `isinstance` 级联；🟢 单函数 ≤50 行（按单一职责拆分）。

---

## 处置分类（3.1 — 每条发现必须三分类）

| 类 | 含义 | 处置 |
|---|---|---|
| **(a)** | 已有守卫却没抓住 | **修守卫**，不要补成员 |
| **(b)** | 属未建守卫的枚举型词汇表 | 建**权威 + 四段派生守卫** |
| **(c)** | 语义单点（某函数内 Fortran 语义算错） | 入单点修复 / 对拍矩阵 |

## 输出格式与约束（5.2–5.4）

每条发现按严重度排序输出：

```markdown
### 发现 N
- **严重度：** 🔴 阻塞 / 🟡 警告 / 🟢 建议
- **分类：** (a) 守卫失效 / (b) 未建守卫的词汇表 / (c) 语义单点
- **违规：** 铁律 N / 建议 N / H-N
- **位置：** file:line ~ line
- **影响：** （该模式的具体后果）
- **方向：** （抽象修复思路，不含真实业务数据/环境名/特定项目值）
```

报告尾部必须给分类统计（`(a)` / `(b)` / `(c)` 计数与本次覆盖边界）；发现系统性反模式时附 `## 结构性问题`。临时文件只写 `.gitignore` 覆盖目录（`build_*/`、`tests/cache/` 等）。本文档与 root `AGENTS.md` 共同作为编码与审计规范。
