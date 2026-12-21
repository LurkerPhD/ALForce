# 最小测试案例构建、兄弟扫描与升级策略

## 步骤 4 — 构建最小测试案例

1. **先对齐构建参数标记与 4 配置基线**：必须读并遵守 [`../../f2c-error-to-test/references/markers-and-baseline.md`](../../f2c-error-to-test/references/markers-and-baseline.md)（含 `-fno-automatic` 陷阱与 7 个 `NEEDS_*` 标记）。
2. **选择最便宜的测试格式**：按 `unit` → `codegen_check` → `e2e_single` → `e2e_multi` 阶梯从低到高选用；运行时 DIFF 若能在生成 `.cpp`/`.h` 中直接看出代码生成错误，优先落为 `unit` 或 `codegen_check`。
3. **命名规范**：
   - 文件名/目录名必须带 `gap_` 前缀（单元测试 `tests/unit/test_gap_*.py`）；
   - 后接故障原因的描述性名字（如 `gap_common_member_order.f`），**禁止使用 stem 命名**（不允许 `gap_<stem>`），同名递增 `_2`、`_3`。

**单文件模板：**

```fortran
C gap_<原因描述>.f — 来源: <corpus>/<path>/<stem>.f
C <按需加构建参数标记，如 NEEDS_FNO_AUTOMATIC>
C 生产周期: <stem>  失败: <BUILD_FAIL|DIFF>
C Fortran:   通过 (编译并运行)
C alforce:   失败 (<failure_mode>)
      PROGRAM GAP_<原因描述>
      <提取的声明和逻辑>
      PRINT *, <结果>
      END
```

**多文件案例**（`tests/e2e_multi/gap_<原因描述>/`）：
- 包含 `CMakeLists.txt`（参照 `tests/gap_cross_file_var/CMakeLists.txt`，`include(../cmake/alforce_test.cmake)`）、`f2c_convert.txt`、最小 `.f`/`.f90` 源文件集与简短 `README.md`。
- **禁止“只转生产者、不转消费者”的 gap**：`f2c_convert.txt` 必须包含 MODULE 生产者及全部传递闭包消费者，或者案例不涉及“module 单转 + Fortran consumer 共存”。

## 步骤 4b — 生产兄弟扫描（提取端的类级贡献）

1. **找同一构造**：识别失败根因的语法/语义模式（COMMON 布局、切片实参、ENTRY、CHARACTER 隐藏长度、EQUIVALENCE 等）。
2. **搜兄弟**：在触发失败的 stem 所在家族及关联源码目录 `grep` 同一模式。
3. **只提取当前也失败的兄弟**：运行 `scripts_v2/test.py run --no-sync`，也失败则提取为同目录多文件或 `_2`/`_3` 变体一并留下；已通过则不提取。无真实兄弟时跳过。

## 常见生产循环失败模式

| 症状 | 可能原因 | 调查方法 |
|------|---------|---------|
| `BUILD_FAIL` — 缺少符号 | 隐式类型、跨文件 `EXTERNAL`、前向声明缺失 | 对照 Fortran 原文与 `src/alforce/` 发射点 |
| `DIFF` — 多余行 / 行偏移 | I/O 格式化、调试输出或参考数值敏感染噪 | 比较输出；疑似参考噪音按 `NOISE_SUSPECTED` 取证 |
| `DIFF` — 数值不同 | 类型宽度（`-i8`/`-r8`）、隐式规则、精度或提升 | 检查类型大小、标志与生成表达 |
| `DIFF` — 不调用目标 stem 的测例失败 | 副作用：COMMON 布局、`.init_array`、符号介入 | 比较 `.o` 的 `nm`/`objdump`；建多文件案例 |
| `DIFF` — ≥2 个 `.cpp` 同开才失败 | 跨周期耦合 | 见 [`isolation-and-coupling.md`](isolation-and-coupling.md) A/B 对照与二分 |
| `CRASHED` — 早期段错误/内存损坏 | 跨文件 COMMON 弱符号缓冲类型/IMPLICIT 规则不匹配等 | 先拿 `gdb bt`（[`crash-and-diff.md`](crash-and-diff.md)），再查符号与共享 COMMON |
| TDD 修复后原本 PASS 变 FAIL | 最近 `src/` 修复引入转换行为变更 | 查 `tdd_log/` 对应日志与 `git log` |

## 提取策略（逐级尝试，不盲目放弃；确认不可复现则按规交回）

1. **精简 Fortran 源文件** → 只保留触发 bug 的语法结构。
2. **精简后若 PASS** → 说明删掉了关键上下文 → 找回被删部分。
3. **单文件无法触发** → 检查 `COMMON`/`INCLUDE`/`USE`/跨文件调用 → 建 `tests/e2e_multi/gap_<原因描述>/`。
4. **以上均失败** → 用完整原文件包一层 `PROGRAM` 并断开外部 `CALL` 看是否复现。
5. **完整原文件也 PASS** → 包含依赖 stem 建多文件案例。
6. **多文件仍 PASS** → 转 [`isolation-and-coupling.md`](isolation-and-coupling.md) 按实验 A/B 区分“自身缺陷 / 跨 stem 耦合 / 已无法复现或参考噪音”。

⚡ **核心原则**：能稳定复现的完整原文件案例 > 无复现证据的猜测；但若实验确认属于背景消退或参考噪音导致无法复现，**绝不能为了“交差”提交一个实际已 PASS 的无效案例**。
