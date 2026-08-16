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

- 想快速知道当前 deepf2c 转译的 NASTRAN-95 全量 .cpp 有哪些编译不过
- EDD 逐个替换太慢，需要一次性看到所有构建问题
- 排查"生成代码编译失败"这一类问题（构建问题会定位到文件和行）

## 方法（独立脚本，一步完成）

用独立脚本 `scripts_v2/full_cpp_sweep.py`——它自带"全 PASS 设置 →
全 cpp 构建 → 依编译错误提取 gap 测试 → tdd 全量清 todo → 重新构建"
循环，**不再经过 edd_loop**（edd 的 baseline 已回退为纯现状确认，
不含任何自动修复）：

```bash
python3 scripts_v2/full_cpp_sweep.py --all-pass \
    --build-dir build_nastran/sweep -m release
```

| 参数 | 作用 |
|------|------|
| `--all-pass` | 把所有 stem 设为 PASS（原状态备份到 `<target>/f2c_state.sweep_backup.json`） |
| `--build-dir DIR` | 独立构建目录（默认 `<target>/curr`）；推荐独立目录避免污染正常构建 |
| `--benchmark` | 构建成功后也跑 benchmark；非 PASS（DIFF/TIMEOUT/CRASHED）同样进入 fix 流程（默认只修编译错误） |
| `--max-iterations N` | 构建→修复最大轮数（默认 50） |
| `--agent P` | agent profile（默认 config.json 第一个） |
| `-j N` / `-m debug|release` | 并行任务数 / 构建模式 |

循环语义：
1. 全 cpp 构建（PASS+WIP → .cpp，全 PASS 即全部走 .cpp）
2. 构建成功 → 无 `--benchmark` 时退出 0；有 `--benchmark` 则继续跑
   benchmark，clean（无 DIFF/TIMEOUT/CRASHED）才退出 0
3. 构建失败（或 benchmark 非 PASS）→ 把日志交给 error-to-test
   baseline agent：提取最小 gap 测试 → 脚本提交 → `tdd_loop.py`
   全量清空 todo_v2.yml → src/ 修复后自动 reconvert → 重新构建
4. 直到通过或轮数耗尽（giveup/预算耗尽退出 1）

> ⚠️ `--all-pass` 会**永久覆盖** f2c_state.json 的真实状态（改前自动
> 备份到 `f2c_state.sweep_backup.json`）。排查完应恢复备份，或删除
> 让 edd_loop 用 `--reset` 重新生成。

## 要点

- **构建日志是定位源**：`make VERBOSE=1` 输出完整编译命令和错误，
  `文件:行:列` 直接指到生成代码，反向定位 Fortran 源和 src/ 逻辑。
- **不改生成代码**：`.cpp` 是临时产物，永久修复在 `src/`（lexer、
  parser、passes、lowering、runtime headers）。
- **f2c_state.json 用完恢复**：`cp <target>/f2c_state.sweep_backup.json
  <target>/f2c_state.json`，或删除让 edd_loop 用 `--reset` 重建。
- **构建错误与 benchmark 错误分开**：本脚本只解决"编译不过"；
  编译通过后的数值 DIFF / TIMEOUT 是另一类问题，走 EDD benchmark 流程。
- 一次构建可能暴露几十个错误（同类根因），优先按**根因分组**解决，
  避免逐个打补丁（见 AGENTS.md §5 根因原则）。

## 与其他 skill 的关系

- **nastran95-build** — 底层构建脚本（`full_cpp_sweep.py` 复用其 builder）
- **edd-error-to-test / deepf2c-tdd** — 提取测试案例与修复的流程
  （`full_cpp_sweep.py` 内部串联）
- **edd-loop** — 正常逐个替换流程；本方法是其"快速全量预检"变体

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
