# DeepF2C 代码审计报告 — 2026-07-31

## 审计范围

`src/` 目录下全部 97 个 Python 文件，约 32,000 行代码。依据 `.github/skills/code-review` 的 11 条规则逐项审查。

## 方法

5 轮并行 grep 扫描 + AST 函数长度分析 + 手动复核关键文件。对照 2026-07-27 审计结果，标记回归项。

## 严重度标识

| 标记 | 含义 |
|------|------|
| 🔴 blocking | **阻塞性** — 违反设计契约、静默数据丢失、真实 bug 被掩盖 |
| 🟡 warning | **中优先级** — 可维护性问题、代码健康、一致性违规 |
| 🟢 suggest | **低优先级** — 卫生问题、不一致的错误处理 |

---

## 🔴 Blocking — 阻塞性问题

### B-1 静默 `except Exception: pass` 吞异常（6 处，含回归）

上次审计标记 P3-3 为 "✅ 已修复"，但本次仍发现 **6 处** `except Exception: pass`（含 `except Exception: pass` 同行写法）。

| 文件 | 行 | 上下文 |
|------|-----|------|
| `passes/infrastructure.py` | 51-52 | `_absorb()` — diagnostic emit 失败静默丢弃 |
| `passes/infrastructure.py` | 449-450 | `_dump_debug_snapshot()` — JSON dump 失败静默丢弃 |
| `passes/symbol_collector.py` | 408-409 | 类型映射失败 → `cpp_type` 保持 `None`，无诊断 |
| `passes/ast_to_hir.py` | 1210-1211 | `FortranType.from_decl()` 失败 → `cpp_type` 保持 `None` |
| `passes/cray_fixup.py` | 488-489 | `render()`/`match_reinterpret_to_data()` 失败静默丢弃 |
| `passes/param_collect_pass.py` | 98-99 | 类型映射失败 → 静默回退为 `f2c_integer`，无诊断 |

**影响：** 类型映射或代码生成的任何错误都被静默吞噬。回退默认值（`f2c_integer`）可能被错误地用于非整数变量，生成的 C++ 代码在编译阶段才能发现，但根因不可追溯。

**现有守卫测试 `test_no_bare_except_pass`** 只检查裸 `except:` 不检查 `except Exception:`，存在盲区。

**方向：** (1) 将 `except Exception` 窄化为 `except (ValueError, TypeError, AttributeError)`；(2) 通过 `DiagnosticCollector.note()` 或 `warning()` 记录诊断信息；(3) 更新守卫测试覆盖 `except Exception: pass` 模式。

---

### B-2 `sys.exit()` 违反自身文档约定（3 处）

`pipeline_utils.py:28` 明确文档规定：
> "All pipeline steps and the orchestrator MUST raise PipelineError (or a subclass) instead of calling sys.exit()."

但以下位置直接调用 `sys.exit()`：

| 文件 | 行 | 上下文 |
|------|-----|------|
| `pipeline_utils.py` | 190 | `scan_project()` — `sys.exit(1)` 而非 `raise ConfigError(...)` |
| `steps/step6_transpile.py` | 112 | `run_transpile()` — pipeline crash 后 `sys.exit(1)` |
| `steps/step6_transpile.py` | 141 | `run_transpile()` — 转换错误后 `sys.exit(1)` |

**影响：** 这些函数作为库被调用时（测试框架、IDE、嵌套 pipeline），`sys.exit()` 直接终止进程，无法恢复或报告。

**方向：** 将 `sys.exit(1)` 替换为对应的 `PipelineError` 子类（`ConfigError` / `StepError`），由统一的顶层入口点（`run_pipeline.py`）决定退出码。

---

## 🟡 Warning — 中优先级

### W-1 `_lower_builtin_runtime` — 14 个连续 `if name == "xxx"` 链

**位置：** `lowering/call_hir.py:218-282`

14 个 Fortran builtin 子程序（`free`、`etime`、`date`、`time`、`cpu_time`、`getenv`、`exit`、`random_number`、`date_and_time`、`itime`、`idate`、`getarg`）各自独立分支。其中 `etime`/`itime`/`idate` 的参数包装模式几乎完全相同（对非 char 非数组参数取地址），`date`/`time`/`cpu_time` 的模式也高度重复。

**影响：** 新增 builtin 需完整复制模式，容易遗漏参数包装差异。`intrinsics.py` 已有这些名称的映射表，但参数包装的差异化逻辑无法通过简单查表解决。

**方向：** 将参数包装策略抽象为声明式配置，例如：
```python
_BUILTIN_ARG_STRATEGY = {
    "etime": "addr_for_scalar",      # 非数组标量取地址
    "date": "deref_string",          # 字符串取 data ref
    "exit": "pass_through",          # 直接透传
}
```
公共 `_wrap_builtin_args(name, args, ctx)` 函数根据策略进行包装。

---

### W-2 硬编码 Fortran kind 常量无命名

**位置：** `parser/parser.py:92-143`

`KIND`、`SELECTED_INT_KIND`、`SELECTED_REAL_KIND` 的常量折叠使用了硬编码数值：
- `KIND`: 返回 1/4/8（char/int/real/double）
- `SELECTED_INT_KIND`: 阈值 9 → 4, 18 → 8
- `SELECTED_REAL_KIND`: 阈值 6 → 4, 15 → 8

这些是 Fortran 标准规定的 kind 参数语义，但没有命名常量或标准引用注释。

**方向：** 定义模块级常量：
```python
# Fortran 2008 Table 7.2
_KIND_CHARACTER = 1
_KIND_DEFAULT_INT = 4
_KIND_DOUBLE = 8
# SELECTED_INT_KIND: returns kind such that -10^R < n < 10^R
_INT_KIND_4_MAX_RANGE = 9
_INT_KIND_8_MAX_RANGE = 18
```

---

### W-3 巨型函数违反单一职责原则

| 函数 | 文件 | 行数 | if-blocks | for-blocks |
|------|------|------|-----------|------------|
| `_lower_hir_unit_full` | `lower_to_cppir.py:525` | 1005 | 165 | 61 |
| `emit_equiv_aliases` | `equiv_hir.py:184` | 1255 | 168 | 48 |

**`_lower_hir_unit_full`** 承担了：变量声明、DATA 初始化、参数处理、COMMON 绑定、SAVE 初始化、ENTRY 处理、函数体生成等至少 6 种不同职责。

**`emit_equiv_aliases`** 处理 EQUIVALENCE 的所有变体：scalar-to-scalar、scalar-to-array、array-to-array、cross-COMMON、cross-subprogram 别名生成。单一函数内 168 个 if 分支意味着修改任一场景都需理解全部逻辑，回归风险极高。

**方向：**
- `_lower_hir_unit_full` → 拆分为 `_lower_body_stmts()`, `_lower_function_setup()`, `_lower_entry_wrappers()`, `_collect_save_inits()` 等独立方法
- `emit_equiv_aliases` → 按 EQUIVALENCE 类型拆分为 `_emit_scalar_alias()`, `_emit_array_alias()`, `_emit_cross_common_alias()` 等

---

### W-4 `parser.py` — 4745 行单体文件

10 个函数超过 150 行，最大 307 行。整个 Fortran 语法分析（声明、表达式、语句、I/O、EQUIVALENCE 等）集中在一个文件，未按语法类别拆分。

**方向：** 按 Fortran 语法类别拆分：`parser/declaration.py`、`parser/expression.py`、`parser/statement.py`、`parser/io.py`。这在架构上已有先例——`_expr_mixin.py` 已独立。

---

## 🟢 Suggest — 低优先级

### S-1 错误处理风格不一致

`steps/step6_transpile.py:102` 在 `run_transpile()` 内捕获 `Exception` 后调用 `traceback.print_exc()` 再 `sys.exit(1)`，而 `pipeline.py:341` 通过 `raise SystemExit` 退出。两处对相同错误场景使用不同的处理方式。

**方向：** 统一所有错误传播路径使用 `PipelineError` 子类。

---

## 前次审计回归检查

对照 2026-07-27 审计结果：

| 上次项 | 状态 | 说明 |
|--------|------|------|
| P3-3 except:pass | ⚠️ **回归** | 上次标记 ✅ 已修复，本次仍发现 6 处 `except Exception: pass` |
| P1-3 lowering 类型推断 | ✅ 保持 | I-N 规则确已消除（上次已修复），不在本次回归范围 |
| P2-4 lower_to_cppir 拆解 | ⚠️ **未进展** | `_lower_hir_unit_full` 仍 1005 行，上次 1283 行→本次 1757 行总文件 |
| P3-5 单测守卫盲区 | 🆕 新发现 | `test_no_bare_except_pass` 不覆盖 `except Exception: pass` |

---

## 未发现的问题

| 检查项 | 结果 |
|--------|------|
| 调试痕迹（`print("here")`、`pdb.set_trace()`、`breakpoint()`） | ✅ 无 |
| 硬编码文件路径或 IP 地址 | ✅ 无 |
| `BLACKLIST` 引用 | ✅ 无（符合 AGENTS.md 约束） |
| `os.getenv` 环境变量驱动分支 | ✅ 无 |
| Python `eval()`/`exec()` | ✅ 无（仅 C++ 运行时 `io.h` 使用） |
| 裸 `except:` （无异常类型） | ✅ 无 |
| TODO/FIXME/HACK 注释 | ✅ 无 |
| 循环导入 | ✅ 未发现 |

---

## 总结

| 严重级别 | 数量 |
|---------|------|
| 🔴 blocking | 2 |
| 🟡 warning | 4 |
| 🟢 suggest | 1 |
| **总计** | **7** |

**关键发现：** 上次审计标记为 "✅ 已修复" 的 `except:pass` 软失败问题存在回归——`test_no_bare_except_pass` 守卫测试只检查裸 `except:` 语法，不覆盖 `except Exception: pass`。建议立即扩展该守卫测试的覆盖范围。
