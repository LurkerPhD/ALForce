---
name: full-cpp-build-sweep
description: '全 cpp 构建排查：把 f2c_state.json 全部 stem 改成 PASS，用独立脚本 full_cpp_sweep.py 全 cpp 构建，自动依构建日志中的 文件:行:列 错误提取测试并经 tdd 逐个解决编译问题。触发词：全cpp构建, 全量cpp, build sweep, 全部改PASS, 构建排查, full cpp build。'
argument-hint: '构建日志路径或 stem — 全 cpp 构建后依日志定位并解决编译错误'
user-invocable: true
---

# full-cpp-build-sweep — 全 C++ 构建排查

> 快速排查转译器 build 问题的核心方法：强制所有 stem 用 C++ 构建，
> 让编译器一次性暴露所有编译错误（带 `文件:行:列`），逐个解决。

## 适用场景

- 想快速知道当前 alforce 转译的 NASTRAN-95 全量 .cpp 有哪些编译不过
- EDD 逐个替换太慢，需要一次性看到所有构建问题
- 排查"生成代码编译失败"这一类问题（构建问题会定位到文件和行）

## 方法（独立脚本，一步完成）

用独立脚本 `scripts_v2/full_cpp_sweep.py`——它自带"全 PASS 设置 →
全 cpp 构建 → 依编译错误提取 gap 测试 → tdd 全量清 todo → 重新构建"
循环，**不再经过 edd_loop**（edd 的 baseline 已回退为纯现状确认，
不含任何自动修复）：

```bash
python3 scripts_v2/full_cpp_sweep.py -c configs/f2c_nastran95.json --all-pass \
    --build-dir build_nastran/sweep -m release
```

| 参数 | 作用 |
|------|------|
| `--all-pass` | 把所有 stem 设为 PASS（原状态备份到 `<target>/f2c_state.sweep_backup.json`） |
| `--build-dir DIR` | 独立构建目录（默认 `<target>/curr`）；推荐独立目录避免污染正常构建 |
| `--benchmark` | 构建成功后也跑 benchmark；非 PASS（DIFF/TIMEOUT/CRASHED）同样进入 fix 流程（默认只修编译错误） |
| `--max-iterations N` | 构建→修复最大轮数（默认 50） |
| `-m debug\|release` | 构建模式（默认 `debug`；并发全核由 `runner._resolve_jobs` 自动决定，无 `-j` 参数） |

循环语义（两种运行方式）：
- **独立命令行**：`--all-pass` 会把所有 stem 临时改 PASS 并备份原文件到 `f2c_state.sweep_backup.json`；失败时调用 `error-to-test` 提取并通过 `tdd_loop.py` 修复（读写 `.alforce/state.db` 中的 `todo` 表）→ reconvert → 重建。
- **Temporal 编排模式**（`edd_activities.py:762-787`）：仅在内存中覆写 `PASS` 视图做全量探测，不覆盖磁盘状态文件。
- 构建成功且未启用 `--benchmark` 直接退出 `0`；启用 `--benchmark` 时须全部 benchmark PASS 才退出 `0`。

> ⚠️ `--all-pass` 会写入 `<target>/f2c_state.sweep_backup.json` 作为离线备份，而正式状态库位于 `.alforce/state.db`（`edd/state.py` 仅对名为 `f2c_state.json` 的路径读写 SQLite Store，其他文件名只读写 JSON）。**仅复制 `f2c_state.sweep_backup.json` 到 `f2c_state.json` 不会恢复 `.alforce/state.db`**；`alforce_cli.py` 当前不提供从离线备份恢复 Store 的子命令。排查完请通过 `edd/state.py`（`save_state`）写入 `.alforce/state.db` 并用 `alforce_cli.py status` 复核，**不要直接删除状态文件再强行 `--reset` 清洗全语料**（`--reset` 属于重置全部进度的高危动作，详见 `edd-loop`）。

## 要点

- **构建日志是定位源**：`make VERBOSE=1` 输出完整编译命令和错误，
  `文件:行:列` 直接指到生成代码，反向定位 Fortran 源和 src/ 逻辑。
- **不改生成代码**：`.cpp` 是临时产物，永久修复在 `src/`（lexer、
  parser、passes、lowering、runtime headers）。
- **正式状态恢复与核对**：`f2c_state.sweep_backup.json` 是离线 JSON 备份；恢复正式状态须经 `edd/state.py` 写入 `.alforce/state.db` 后用 `alforce_cli.py status` 复核（仅复制文件不能恢复 SQLite Store）；禁止将其与全量 `--reset` 等同。
- **默认模式把构建错误与 benchmark 错误分开**：未启用 `--benchmark` 时本脚本只解决“编译不过”；启用 `--benchmark` 时也会对 `DIFF/TIMEOUT/CRASHED` 触发提取修复。
- 一次构建可能暴露几十个错误（同类根因），优先按**根因分组**解决，
  避免逐个打补丁（见 AGENTS.md §5 根因原则）。

## 与其他 skill 的关系

- **generic_builder** — 底层构建（`full_cpp_sweep.py` 复用同一个 builder）
- **edd-error-to-test / alforce-tdd** — 提取测试案例与修复的流程
  （`full_cpp_sweep.py` 内部串联）
- **edd-loop** — 正常逐个替换流程；本方法是其"快速全量预检"变体

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
