# scripts_v2 — EDD/TDD 流程 v2

从零重构的 EDD/TDD 流程脚本。**不动 `_scripts.bak/`**,行为与 v1 兼容
(CLI 参数、`config.json`、`f2c_state.json` 格式均不变)。

## 核心架构:模块表 + 流程=模块列表

**每个动作、每个检查都是注册的原子模块**(`edd/mod.py` 的 `MODULES` 表);
**流程 = 模块的有序组合**(Loop/Branch 节点表达循环与分支)。换流程 =
增删/重排模块,不写新逻辑。

```
edd/mod.py            模块框架:Mod/信号(NEXT/ABORT/EXIT/RETRY)/FlowCtx/
                      register/run_flow 执行器(Loop 循环 + Branch 分派)
edd/modules/          原子模块集(49 个,按域分文件)
  ├── tdd_mods.py     tdd 步骤:todo_parse/next_entry/focus_entry/
  │                   agent_task/check_report_contract/check_git_guard/
  │                   unit_pytest/verify_regression/verify_full_regression/
  │                   commit_src/mark_done/bump_retries/mark_skip
  ├── error_to_test_mods.py error-to-test 提取:ctx_prepare/agent/verify_a/
  │                   collect_tests/verify_structure/verify_fails/commit/
  │                   check_extracted/tdd/verify_tdd/reconvert/keep_wip
  ├── edd_mods.py     edd 流程:git_critical/prepare/ensure_candidates/
  │                   load_state/ensure_origin + baseline(4)+ stem(9)+ summary
  └── bisect_mods.py  二分定位:prepare/split/batch_build/batch_classify/
                      checkpoint/report
edd/*.py              库层(非模块):config/state/log/gitguard/agent/
                      runner/bench/build/decision/gap/report/todo_v2/context
```

### 三个流程 = 同一批模块的不同组合

| 流程 | 入口 | 组合 |
|------|------|------|
| **tdd**(修已有 tests) | `scripts_v2/tdd_loop.py` | entry_loop → [focus/next_entry → attempt_loop → [agent_task → check_report → check_git_guard → verify_by_kind → verify_full → commit → mark_done → bump] → skip_if_exhausted] |
| **edd**(外部取 gap → 调 tdd) | `scripts_v2/edd_loop.py` | setup 5 模块 → main_loop → [baseline | stem] 分支 → stem fix 子流程(extract_loop → tdd → reconvert) |
| **full-cpp sweep**(全 cpp 构建排查) | `scripts_v2/full_cpp_sweep.py` | 全 PASS → 全 cpp 构建 → baseline fix 子流程(extract_loop → tdd → reconvert) → 重构建循环 |
| **find_bad_apples**(二分定位) | `find_bad_apples.py` | prepare → bisect_loop → [split → batch_loop → [batch_build → batch_classify → checkpoint]] → report |

共享:四个流程复用 runner/verify/build/bench/gap/report/todo_v2 等全部库层;
tdd 流程被 edd 与 full-cpp sweep 的 fix 子流程复用(et_tdd 模块调
`scripts_v2/tdd_loop.py`,不传案例名 —— tdd 全量清空 todo_v2.md 的所有
open 条目)。edd 的 baseline 只做现状确认(构建+benchmark 报告),不自动
修复 —— 全 cpp 构建的修复走 `full_cpp_sweep.py`。

### 新增一个流程

```python
# 1. 新模块:在 edd/modules/xxx_mods.py 里注册函数
@register
def my_action(ctx) -> str:
    ...
    return NEXT

# 2. 新流程:组合模块名(Loop/Branch 用 dict 表达)
MY_FLOW = ['todo_parse',
           {'loop': 'my_loop', 'cond': my_cond, 'body': ['my_action', ...]}]
```

### 设计目标(约束 agent 使其确定化)

1. **todo_v2.yml** — Markdown + YAML 元数据块,格式错误即报错。
2. **固定流程 + 输出契约** — agent 执行固定任务书,必须产出
   `tdd_log/<id>_report.json`(带时间戳前缀的文件名亦可,脚本按 `_<id>_report.json` 后缀自动匹配最新一份);脚本逐项校验后再回归、再提交。
3. **test.py v2** — 子命令 CLI / 结构化 results/ JSON(内容指纹缓存)/
   任何失败 → 非 0 退出;五类测试(e2e_single/e2e_multi/custom/
   codegen_check/unit)显式分类,测试方法与验证方法各自分流。
   - `custom`:测试复杂场景下某机制是否正常的场景测试,案例自带验证
     方法(手写 CMakeLists + 自己的 CTest,如 multi_fallback /
     multi_survey);判据 = 多文件目录 CMakeLists 无 deepf2c_add_convert。
   - 三阶段 run_config:转换(全部)→ 内容指纹判定(重转后 .cpp 集合
     没变的测试跳过构建+运行)→ 构建+运行对比;convert no-op 的测试
     走自己的 CTest。

### 与 v1 的差异

| 项 | v1 | v2 |
|----|----|----|
| 流程组织 | 硬编码编排(edd_loop.py 1775 行) | 模块表 + 流程=模块列表 |
| todo 文件 | todo.md(checkbox 文本解析) | todo_v2.yml(YAML 元数据块) |
| agent | 自由 agent + skill 提交(双轨) | 固定任务书 + report 契约 + 脚本提交 |
| test.py | 单入口,DIFF 退出码歧义 | 子命令,任何失败 → 非 0;五类测试分流 |
| 构建目录 | build_test_* | build_test_v2_*(不干扰 v1) |
| tdd 迭代 | 无上限 | 无上限(验证通过即 done,commit 不阻断;--max-iterations 只防条目级死循环) |

## Git 钩子(scripts_v2 自测门禁)

提交暂存区涉及 `scripts_v2/` 时,pre-commit 钩子强制跑 `scripts_v2/tests/`
单测套件(约 0.6s),失败则阻止提交。钩子脚本在 `.githooks/pre-commit`(已入库):

```bash
git config core.hooksPath .githooks   # 启用(新 clone 后执行一次)
git commit --no-verify                # 有意绕过(如 WIP)
```
