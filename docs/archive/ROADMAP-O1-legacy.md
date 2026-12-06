> **[ARCHIVED LEGACY DRAFT]** This document describes an early `-O1` pipeline draft from before the 16-pass branch-aware HIR/CppIR architecture and is kept for historical reference only.

# ROADMAP.md — alforce 优化管线开发路线图

## 概览

`-O1` 在 S1-S4 的 JSON 制品基础上，做 11 项"安全等价变换"——不构造控制流图（CFG），保证功能与 `-O0` 完全一致。`-O2`（未来）留给需要 CFG 的控制流重构。

```
-O0  =  ABI 兼容直译（GOTO 保留、COMMON→char[]、ENTRY→label）
-O1  =  数据层现代化（COMMON→struct、MODULE→namespace）
       + 类型/常量清理（PARAMETER→constexpr、IMPLICIT→显式、SAVE→static）
       + Fortran 遗产消除（PAUSE→cin、算术IF→ifelse、Hollerith→字符串）
       + 代码清理（死代码消除、命名优化、DO 终止 GOTO→continue）
-O2  =  控制流重构（通用 GOTO 消除、ENTRY 拆分、EQUIVALENCE→union 等）
```

## 架构

```
Fortran 工程 → S1-S4（共用）→ parse.json · analyze.json · fallback.json
                                    │
                ┌───────────────────┴───────────────────┐
                ▼                                       ▼
          -O0 管线（不变）                        -O1 管线（新建）
          S5→S6→S7                        O1a(可行性) → O1b(变换) → O1c(生成)
```

## All-or-Nothing 规则

- **COMMON → struct**: 当且仅当引用该 COMMON 块的所有文件都不在 fallback.json 中
- **MODULE → namespace**: 当且仅当所有 USE 该 MODULE 的文件都不在 fallback.json 中
- 不合条件 → 原样保留，`-O1` 绝不比 `-O0` 更差

---

## 11 项特性

| # | 特性 | 可行性 | Phase | 说明 |
|---|------|:---:|:---:|------|
| 1 | COMMON → struct | ★★★★★ | 2 | all-or-nothing，analyze.json 已有合并信息 |
| 2 | MODULE → namespace | ★★★★★ | 3 | 纯作用域包装 |
| 3 | PAUSE → std::cin.get() | ★★★★★ | 1 | 一行替换 |
| 4 | 死代码消除 | ★★★★☆ | 3 | call graph BFS 可达性 |
| 5 | 命名优化 | ★★★★☆ | 1 | 纯字符串 lookup table |
| 6 | DO 终止 GOTO → continue | ★★★★☆ | 5 | 补齐已有 partial 实现 |
| 7 | PARAMETER → constexpr | ★★★★★ | 4 | AST 标记 + 代码生成 |
| 8 | IMPLICIT → 显式类型 | ★★★★★ | 4 | AST 中补全 Declaration 节点 |
| 9 | SAVE → static | ★★★★★ | 4 | AST 标记 + 代码生成 |
| 10 | Hollerith → 字符串 | ★★★★★ | 1 | AST 中替换 Literal 节点 |
| 11 | 算术 IF → 结构化 if-else | ★★★☆☆ | 5 | 仅改进可读性，保留内部 GOTO |

---

## 实现阶段

```
Phase 1  Phase 2    Phase 3    Phase 4      Phase 5
(骨架)   (COMMON)   (MODULE)   (类型清理)    (控制流可读)
  │         │          │          │             │
  │    ─────┼──────────┤          ├─────────────┘
  │         │          │          │
  ▼         ▼          ▼          ▼             ▼
PAUSE    struct     namespace  constexpr    算术IF
命名     升级        死代码     IMPLICIT     DO GOTO
Hollerith            消除       SAVE
```

### Phase 1: O1 管线骨架 + PAUSE + 命名 + Hollerith

1. 新建 `src/O1/__init__.py`
2. 新建 `src/O1/naming.py` — 命名 lookup table（`and_`→`and_val` 等）
3. 新建 `src/O1/hollerith_converter.py` — `Literal("HOLLERITH")` → `Literal("STRING")`
4. 新建 `src/steps/stepO1a_feasibility.py` — 骨架
5. 新建 `src/steps/stepO1b_transform.py` — 调度 PAUSE/Hollerith/命名三通行证
6. 新建 `src/steps/stepO1c_generate.py` — 拷贝 `src/codegen/generator.py`，修改 PAUSE 生成
7. 修改 `src/pipeline.py`、`src/pipeline_utils.py`、`scripts_v2/run_pipeline.py` — 增加 O1 路由和 `--O1` 标志

**验证**: `pypy3 scripts_v2/test.py run data_33` 功能等价于 `-O0`

### Phase 2: O1a 可行性分析 + COMMON 升级

**新建**:
- `src/O1/feasibility.py` — `FeasibilityAnalyzer` 类，读 analyze.json + fallback.json → `o1_plan.json`
- `src/O1/common_upgrader.py` — `CommonBlockUpgrader`，对可升级块标记 struct 转换

**O1c 支持**: 生成 `struct Myblock { ... };` + `myblock_.x` 字段访问

**验证**: 多文件项目部分回退 → 只升级全转换的 COMMON

### Phase 3: MODULE → namespace + 死代码消除

**新建**:
- `src/O1/module_upgrader.py` — namespace 包裹 + USE→using
- `src/O1/dead_code_eliminator.py` — call graph BFS 可达性标记

**O1c 支持**: namespace 作用域生成 + 死代码跳过

### Phase 4: 类型/常量现代化

**新建**:
- `src/O1/parameter_upgrader.py` — PARAMETER → constexpr 标记
- `src/O1/implicit_upgrader.py` — IMPLICIT 规则 → 显式 Declaration 节点
- `src/O1/save_upgrader.py` — SAVE → static 标记

**O1c 支持**: `constexpr`、`static` 关键字生成

### Phase 5: 算术 IF + DO GOTO 补齐

**O1c 修改**（仅修改 O1c 拷贝）:
- `_emit_arithmetic_if()` → 结构化 if-else 块
- DO 终止标签 GOTO → `continue` 补齐

---

## 需新建的文件（13 个）

```
src/O1/feasibility.py
src/O1/common_upgrader.py
src/O1/module_upgrader.py
src/O1/dead_code_eliminator.py
src/O1/naming.py
src/O1/parameter_upgrader.py
src/O1/implicit_upgrader.py
src/O1/save_upgrader.py
src/O1/hollerith_converter.py
src/steps/stepO1a_feasibility.py
src/steps/stepO1b_transform.py
src/steps/stepO1c_generate.py
```

## 需修改的文件（4 个）

```
src/pipeline.py        # +O1 步骤路由
src/pipeline_utils.py  # +STEP_OUTPUT_FILES
scripts_v2/run_pipeline.py  # +--O1 标志
```

## 验证总表

| 阶段 | 命令 | 预期 |
|------|------|------|
| 各 Phase | `pypy3 scripts_v2/test.py run <test> -i 8` | 功能等价于 `-O0` |
| 全部完成 | `pypy3 scripts_v2/test.py run -i 8` 全量回归 | 0 FAIL |

---

## 决策记录

1. O1 **不构造 CFG** — 所有变换是 AST 级别等价替换
2. O1 **不修改 alforce 核心代码** — S1-S4 和 S6 原文件不动
3. O1c 是 S6 的独立拷贝，避免影响 `-O0` 稳定性
4. All-or-nothing 升级由 O1a 集中决策
5. 算术 IF 在 O1 中保留 GOTO，仅改进可读性结构
6. 死代码消除仅针对函数/子程序，不删可能影响 I/O 的顶层代码

---

## 🤖 AGENT WORKFLOW

> **本文件是 AI coding agent 的实现规范。逐 Phase 执行，每完成一个 Phase 更新 checkbox。**

### 行为规则

1. **只做当前 Phase 要求的事** — 不提前实现后续 feature
2. **每 Phase 结束**: 运行验证 → 确认通过 → 改 `[ ]` 为 `[x]` → git commit
3. **不要修改** `src/codegen/generator.py` — O1c 是独立拷贝
4. **不要修改** `tests/blacklist.json`
5. **不要构造 CFG** — O1 不做控制流分析
6. **不确定时**：先看 `AGENTS.md` 架构说明，再看 `src/` 下现有代码
7. **PyPy3 = Python 3.9** — 不用 `str | None`，不用嵌套 f-string 引号

### 进度追踪

- [ ] **Phase 1**: 管线骨架 + PAUSE + 命名 + Hollerith
- [ ] **Phase 2**: O1a 可行性分析 + COMMON → struct
- [ ] **Phase 3**: MODULE → namespace + 死代码消除
- [ ] **Phase 4**: PARAMETER→constexpr + IMPLICIT→显式 + SAVE→static
- [ ] **Phase 5**: 算术 IF 结构化 + DO GOTO→continue
- [ ] **全量回归**: `pypy3 scripts_v2/test.py run -i 8` → 0 FAIL
