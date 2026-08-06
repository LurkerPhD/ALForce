# scripts_v2 — EDD/TDD 流程 v2

从零重构的 EDD/TDD 流程脚本。**不动 `scripts/`**,行为与 v1 兼容
(CLI 参数、`config.json`、`f2c_state.json` 格式均不变),但架构完全不同:
主流程一眼可读,子流程与判断逻辑全部做成独立"块",改变流程 = 增删/重排块。

## 设计目标

**约束 agent 使其确定化**(见 `DESIGN.md`):

1. **todo_v2.md** — Markdown + YAML 元数据块:机器字段与正文分离,
   解析不依赖正文文本(修掉 v1 的字符串匹配脆弱性)。
2. **固定流程 + 输出契约** — agent 执行固定任务书,必须产出
   `tdd_log/<id>_report.json`;脚本逐项校验契约后再回归验证、再提交。
3. **run.py v2** — 子命令 CLI / 结构化结果 / 明确退出码
   (任何 FAIL/DIFF/TIMEOUT/BUILD_FAIL → 非 0,修掉 v1 的歧义)。

## 主流程

```
edd_loop.py main
  ├─ ① EddContext.load()      配置 + 状态 + 环境检查(一次)
  ├─ ② gitguard.check()       git 守护:关键路径必须干净
  ├─ ③ f2c.ensure()           cpp_candidates 缺失则自动转换
  ├─ ④ bench.ensure_origin()  origin golden 生成
  └─ ⑤ loop.run_edd(ctx)
        └─ while True:
             ├─ baseline.run(ctx)   ← 无 WIP:全量重建 + 基准
             │     build → bench → classify → PASS? advance : (fix | abort)
             └─ stem.run(ctx)       ← 有 WIP:单 stem 增量
                   ├─ select(key)            判断块:选下一个 stem
                   ├─ build_and_bench(key)   构建块:混合构建 + benchmark
                   ├─ classify(...)          判断块:输出 → 状态
                   ├─ apply_status(...)      落地块:PASS/FAIL + fallback 清理
                   ├─ advance(ctx)           推进块:标记下一个 WIP
                   └─ fix.run(...)           修复块(--fix):五阶段
                        extract-gap → Verify A/B/C → commit gap
                        → tdd_loop --entry → commit src → reconvert

tdd_loop.py main — todo_v2.md 驱动的确定化修复循环
  for iteration in 1..max_iterations:
      entry = next_open(todo_v2)
      agent.run(任务书)          # 固定步骤 ①读 ②只改 src/ ③局部验证 ④写报告 ⑤停
      validate_report(entry)     # 契约: schema/id/conclusion/files/verification
      git_guard_check(entry)     # 无 commit、tests/ 零改动、src/ 有改动
      verify_regression(entry)   # run.py 按条目 configs 跑
      commit_src(entry)          # 脚本提交,agent 从不做 git
      mark_done(entry)           # 条目级事务

run.py — 子命令测试入口
  list / run [tests...] / update(全量+pytest+生成 todo_v2.md) / report
```

## 目录

```
edd_loop.py / tdd_loop.py / run.py   入口(仅 CLI + 编排)
edd/
├── context.py    EddContext — 单次运行共享上下文(路径/状态/统计/计时)
├── config.py     配置加载、edd 调参(Tuning)、builder/脚本解析、setup
├── state.py      状态常量、f2c_state.json 读写、统计、color_status
├── log.py        Tee、时间戳、颜色、日志写入
├── gitguard.py   git 状态分类、dirty 检查、回滚、verify
├── agent.py      agent 调用封装(profile/rc 检查)
├── decision.py   判断块:select_next_stem / classify / advance_next
├── f2c.py        转换块:scan → state → pipeline → organize → F2C_FAIL
├── reconcile.py  cpp_candidates 新鲜度检查 + 触发重转
├── bench.py      benchmark 套件、计数解析、origin 管理
├── build.py      构建块:builder 加载 + build+benchmark 编排
├── runner.py     run.py v2 实现:CMake/Ninja/CTest 封装在 run_config 接口后
├── gap.py        gap 测试路径分类(格式阶梯)、清理
├── verify.py     验证块:unit/e2e fail、fortran pass、回归
├── report.py     agent 输出契约 schema 与校验
├── todo_v2.py    todo_v2.md 解析/校验/打勾/生成
├── tdd.py        tdd 固定流程编排(任务书/契约校验/提交)
├── fix.py        修复块:extract-gap → Verify → commit → tdd → reconvert
├── stem.py       单 stem 迭代块(块序列)
├── baseline.py   baseline 迭代块
└── loop.py       主循环调度
tests/            模块自测(19 个):todo_v2 格式/往返、report 契约
```

## 块约定

- **块 = 普通函数**:`run(ctx) -> str`,返回值是给调度器的信号
  (`'exit'` / `'abort'` / `'retry'` / `'giveup'` / `'done'` / `'continue'`)。
- **判断 = 纯函数**:`decision.select / classify / advance` 只读状态、
  返回决策,不落地。
- 共享可变状态只存在于 `EddContext`(替代 v1 的模块级 global 与嵌套闭包)。
- 与外部系统(builder/convert_project/run.py/benchmark.py)的契约
  与 v1 完全一致,仅调用不修改;run.py v2 的构建后端(CMake)封装在
  `runner.run_config()` 接口之后,换构建体系不动流程。

## 与 v1 的差异(有意为之)

| 项 | v1 | v2 |
|----|----|----|
| todo 文件 | todo.md(checkbox 文本,字符串匹配解析) | todo_v2.md(YAML 元数据块,格式错误即报错) |
| tdd agent | 自由 agent + 事后 Verify | 固定任务书 + report.json 输出契约 + 四道事后校验 |
| git 操作 | agent 经 skill 提交(双轨) | 全部脚本化(agent 禁止 git) |
| tdd 迭代上限 | 无(死循环风险) | `--max-iterations`(默认 100)+ 单条目 `--max-entry-attempts`(默认 5,超限 skip) |
| agent rc | tdd 不检查 | 非 0 即失败重试 |
| run.py | 单入口,DIFF 时退出码歧义 | 子命令,任何失败 → 非 0 |
| 构建目录 | build_test_* | build_test_v2_*(不干扰 v1) |
| 状态/统计 | 模块级 global + 嵌套闭包 | EddContext |
