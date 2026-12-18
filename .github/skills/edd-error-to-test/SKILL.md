---
name: edd-error-to-test
description: 'EDD-loop error-to-test — Phase 1 of FixWorkflow / edd_loop.py --fix. Identifies the failing Fortran->C++ cause in an EDD cycle and produces a minimal untracked gap test case under tests/. Trigger words: edd loop gap, prod fail, cycle fail, extract from prod.'
argument-hint: '[--stem <stem>] [--log <log_dir>] — Extract a minimal failing test case from an EDD loop failure'
user-invocable: true
---

# 错误到测试（edd-error-to-test）— EDD 循环失败案例缩减器

> 在 `FixWorkflow` / `edd_loop.py --fix` 的第一阶段定位触发失败的 `.f`→`.cpp`
> 原因，并在 `tests/` 下产出一个**未跟踪（untracked）**的最小合法复现案例。

## 硬性边界（必须遵守）

1. **绝对禁止修改 `src/`**：源码修复由后续 `alforce-tdd` 完成。
2. **agent 严禁执行任何 git 写操作**（禁止 `git add` / `git commit` / `git rm`）且严禁修改 `.alforce/state.db` 或真 `f2c_state.json`。
3. **验证通过后保持未跟踪并 STOP**：`u_et_verify_*` 与 `u_et_commit_gap` 只收集 `tests/` 下新产生的**未跟踪** `gap_*` 文件；agent 自己 `commit` 会导致脚本判无产出并死循环重试。
4. **若已无真实故障或属参考噪音**：按 `configs/config.json` 模板规则输出 `NOISE_SUSPECTED` / 实测证据并停止，绝不私自修改 diff 容差，也不构造实际已 PASS 的无效案例。

## 故障分流与按需参考页（只读与当前故障匹配的分支）

| 当前故障 / 需要核实的问题 | 必读参考页 |
|---|---|
| `F2C_FAIL` 或可复现语法/转译报错 | 先读 `.f2c_work/*.json` + `src/alforce/` 抛出点；格式选择与提交边界见 [`../f2c-error-to-test/SKILL.md`](../f2c-error-to-test/SKILL.md) |
| `BUILD_FAIL`（C++ 编译 / 链接报错） | [`references/build-fail.md`](references/build-fail.md) |
| `CRASHED` / `DIFF` / `TIMEOUT` / `NOISE_SUSPECTED` | [`references/crash-and-diff.md`](references/crash-and-diff.md) |
| 怀疑背景回归、需要 stem `.cpp`/`.f` 切换或实验 A/B 隔离 | [`references/isolation-and-coupling.md`](references/isolation-and-coupling.md) |
| 需要构建单/多文件 `gap_*`、兄弟扫描或 1–6 级提取升级 | [`references/case-construction.md`](references/case-construction.md) |
| 构建标记（7 种 `NEEDS_*`）、`-fno-automatic` 陷阱与 4 配置 Fortran 基线 | [`../f2c-error-to-test/references/markers-and-baseline.md`](../f2c-error-to-test/references/markers-and-baseline.md) |

## 步骤 5 — 验证与交付（每轮结束前必跑）

```bash
# 1. e2e 案例：全部 4 个 Fortran 套件配置编译+运行 PASS、stderr 为空（含 module 时加 -J /tmp/f2c_mod_$$）
# 2. alforce 测试套件入口必须 FAIL（加 --no-sync 避免写实库队列；unit 案例额外跑 ruff check）
python3 scripts_v2/test.py run --no-sync --filter gap_<原因描述>
```

- 确认 4 配置 Fortran 基线全部 PASS 且 alforce 复现 FAIL 后，**立即停止并将新 `tests/*gap_*` 文件保持 untracked**，交给 `FixWorkflow` 验证提交。

## 强制纪律（全局适用）

- **Module `.mod` 污染守卫**：编译含 `module` 的 Fortran 验证时，gfortran / ifort 必须显式指定 `-J /tmp/f2c_mod_$$`（/ `-module`），验证后删除临时目录；`tests/` 下绝不能残留 `.mod` 文件。
- **白盒优先与防空转**：拿到报错或生成 `.h`/`.cpp` 故障后，前 5 步先读 `.f2c_work/*.json` 与抛出/发射对应的 `src/alforce/` 源码再用单次内存探针确认条件；**禁止**未读源码就在大文件或 `.inc` 切片上盲跑多轮黑盒 `ddmin` / 并发 Bash 缩减脚本。若 `e2e_single`/`codegen_check` 使用伴随头文件，头文件同样必须以 `gap_` 开头命名（如 `gap_<name>.inc`/`.h`），否则放入 `tests/e2e_multi/gap_<name>/`。遇到同输入飘移立刻停下排查 `PYTHONHASHSEED`、无序遍历或求解器预算。
- **临时文件约束**：只写入 `.gitignore` 覆盖目录（`/tmp/*`、`build_*/`、`tests/cache/`）。

## 相关技能

| 技能 | 用途 |
|---|---|
| [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) | 通用测试格式阶梯与独立差距提取 |
| [`alforce-tdd`](../alforce-tdd/SKILL.md) | 下一步：修复 `src/` 使提取案例通过 |
| [`edd-loop`](../edd-loop/SKILL.md) | 外层增量替换循环 |
| [`onboard-project`](../../../ALCorpora/skills/onboard-project/SKILL.md) | 语料构建协议与验收计划 |
