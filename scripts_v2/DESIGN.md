# scripts_v2 — 设计文档(v2)

目标:**约束 agent 使其确定化**。核心手段:

1. **todo_v2.yml**:Markdown + YAML 元数据块 —— 机器字段与人类可读正文分离,
   解析不依赖正文文本(修掉 v1 的字符串匹配脆弱性)。
2. **tdd 固定流程 + 输出契约**:agent 不是自由 agent,而是执行固定步骤的
   "工人",必须产出 `<id>_report.json`,脚本逐项校验契约。
3. **test.py v2**:重新设计(CLI 子命令 / 结构化结果 / 明确退出码)。

---

## 1. todo_v2.yml 格式规范

```markdown
# DeepF2C 待办列表 (v2)

> 更新: 2026-08-06 12:00:00
> 生成: scripts_v2/test.py update
> 来源配置: i4_gfortran, i4_ifort, i8_gfortran, i8_ifort

## open

### gap_ifp1g

```yaml
id: gap_ifp1g
status: open
kind: test_case            # test_case | unit_test | requirement
stem: ifp1g                # 源码 stem(requirement 可为空)
test: gap_ifp1g            # test.py 的测试名(requirement 可为空)
fail_type: BUILD_FAIL      # BUILD_FAIL|DIFF|TIMEOUT|CRASHED|F2C_FAIL|UNIT|OTHER
configs: [i8_gfortran]     # 失败配置;空列表 = 全部配置
log_path: ""
created: "2026-08-06 10:57:24"
retries: 0
```

- [ ] 人类可读描述(不参与解析)

## done

### gap_ifp1g_2          (status: done 的条目,正文同 open)
```

**解析规则**(`todo_v2.py`):
- 条目 = 顶层 `### <id>` 标题 + 紧随的单个 ```yaml 围栏块。
- 必填字段:`id` / `status` / `kind`;缺失或 YAML 非法 → **报错退出**(不静默)。
- `status`: `open` | `done` | `skip`。`done`/`skip` 条目 tdd 循环跳过。
- 打勾 = 改 `status: open → done`(原地,不移动段落)。
- `retries` 由 tdd_loop 递增,`--max-iterations` 超限时标记 `skip` 并告警。

**与 v1 的差异**:v1 用 `- [ ]` checkbox 文本 + 字符串匹配
(`"(测试案例 "`、`[DIFF: ...]`);v2 的机器真相是 YAML 块,正文随便改。

---

## 2. tdd 固定流程 + 输出契约

### 2.1 agent 固定步骤(任务书固定模板)

对每个 open 条目,agent 的任务书只允许以下步骤(顺序固定):

```
① 读 todo 条目元数据 + 相关上下文(fail log / 源文件 / 生成代码)
② 只修改 src/(含 src/runtime/)修复根因
③ 局部验证:只允许单个或子集测试(scripts_v2/test.py run <test> --filter)
④ 写报告到 tdd_log/ 下,文件名须含 <id>_report.json(带时间戳前缀亦可,如 tdd_<ts>_<id>_report.json)
⑤ 结束(禁止:git 操作 / 改 tests/ / 跑全量回归 / 改配置文件)
```

### 2.2 输出契约 `<id>_report.json`

```json
{
  "schema_version": 1,
  "id": "gap_ifp1g",
  "conclusion": "fixed",
  "root_cause": "…根因分析…",
  "files_changed": ["src/…"],
  "verification": [
    {"command": "…", "result": "pass", "note": "…"}
  ]
}
```

**校验规则**(`report.py`,`validate_report()` 返回错误列表):
| 规则 | 说明 |
|------|------|
| 存在且 JSON 合法 | 缺报告 = 契约违约,本轮失败 |
| `schema_version == 1` | 防旧格式 |
| `id` 归属当前条目 | 防错写;允许带前缀(如 `tdd_<ts>_<id>`),按 `_<id>` 后缀归属 |
| `conclusion ∈ {fixed, not_fixed, need_help}` | `fixed` 才进入回归验证 |
| `files_changed` 非空且全部 `src/` 前缀 | 越界 = 违约(回滚) |
| `verification` 每项含 `command` + `result ∈ {pass, fail}` | 验证必须有据 |

### 2.3 脚本事后校验(确定化的最后一道闸)

1. **契约校验**(report.py)
2. **git 校验**:HEAD 未变(agent 没 commit)、`tests/` 零改动、
   `src/` 有改动(结论为 fixed 时)
3. **回归验证**:`scripts_v2/test.py run <test> [--fc … -i …]`
   按条目 `configs` 跑;退出码 0 且无 DIFF 才算过
4. 全过 → 提交 `src/`(commit 由脚本做,agent 不做)→ 条目 `status: done`
5. 任一失败 → `retries+1`,清理违约产物,重新发起(不接续会话,每次新起)

### 2.4 tdd_loop 主循环(伪代码)

```
for attempt in 1..max_iterations:          # 默认 100,CLI 可配
    entry = next_open(todo_v2)
    if not entry: exit 0
    rc = agent.run(build_task(entry, attempt))
    if rc != 0: retries+1; continue
    errs = validate_report(entry)
    if errs: retries+1; cleanup; continue
    errs = git_guard_check(entry)
    if errs: retries+1; cleanup; continue
    if not verify_regression(entry):
        retries+1; continue
    commit_src(entry); mark_done(entry)    # 条目级事务
```

---

## 3. test.py v2(重新设计)

### 3.1 CLI

```
scripts_v2/test.py list                     # 列出测试
scripts_v2/test.py run [tests...]           # 跑测试(默认全部)
    --filter STR  --fc gfortran|ifort  -i 4|8  -j N  --timeout S
scripts_v2/test.py update                   # 全量跑 + 生成 todo_v2.yml
scripts_v2/test.py report                   # 汇总 tests/cache/results/
```

### 3.2 结果与退出码

- 每个 (test × config) 结果写 `tests/cache/results/<test>_<fc>_<i4|i8>.json`:
  ```json
  {"test": "...", "fc": "...", "int": 4, "status": "PASS|FAIL|DIFF|TIMEOUT|BUILD_FAIL|SKIP",
   "elapsed": 12.3, "log": "…尾部…"}
  ```
- 终端只出摘要表;详细日志仍进 `build_test*/`(复用 CMake 构建体系)。
- **退出码:任一 FAIL/DIFF/TIMEOUT/BUILD_FAIL → 非 0**(修掉 v1 的
  "DIFF 时退出 0 + edd_loop 读 ctest_output.log 补救" hack)。
- **缓存(三阶段,内容指纹)**:`run_config` 分 A 转换 / B 结果缓存 / C 编译运行。
  - 阶段 A 总是请求 `f2c_<t>_convert` targets —— CMake DEPENDS 图
    (src/ .py + runtime .h + 测试源)决定 deepf2c 是否重转;结果缓存
    **永不跳过转换**(否则 agent 修复后验证会命中旧缓存)。
  - 阶段 B 用 **内容 md5 指纹** 判定冗余:`md5(测试源) ⊕ md5(生成的
    .cpp/.h 集合) ⊕ md5(runtime 全部 .h) ⊕ md5(g++ 版本)`。
    src/ 改动若未改变某测试的 .cpp 集合 → 该测试跳过编译+运行(冗余);
    多文件测试按整个产物集合判定。`MISSING-ARTIFACTS`(转换失败)
    永不命中 —— 失败的转换不被缓存,每次重试。
  - **缓存只记录最后一次 PASS**:FAIL/DIFF/TIMEOUT/BUILD_FAIL 不产生
    指纹(save_results 删除其缓存文件),失败的测试每次调用都真跑,
    直到通过;旧的非 PASS 缓存条目在 load 时一律拒绝。
  - unit / convert_only 无运行产物,保持保守指纹(测试源内容 +
    src/ mtime)。

### 3.3 构建机制

复用现有 `tests/CMakeLists.txt` + CTest(v1 已打通的编译/运行/比较体系,
重写它属于另一个工程);重新设计的是 **CLI / 结果记录 / 退出码 / 缓存 / 报告**。
生成 todo_v2.yml 的逻辑(按 fail_type/configs 聚合)在 v2 内新写。

---

## 4. 模块划分与 API(复用已写模块)

```
scripts_v2/
├── test.py              薄 CLI → edd.runner
├── tdd_loop.py         薄 CLI → edd.tdd
├── edd_loop.py         (后续)
└── edd/
    ├── log.py          tee/ts/color/write_log           [已写]
    ├── state.py        状态常量/state 文件/统计          [已写]
    ├── config.py       配置/Tuning/builder 解析          [已写]
    ├── context.py      EddContext                        [已写]
    ├── gitguard.py     git 分类/回滚/verify               [已写]
    ├── agent.py        agent 调用(run/agent_name)        [已写]
    ├── bench.py        benchmark/计数/origin              [已写]
    ├── build.py        混合构建+基准编排                   [已写]
    ├── decision.py     select/classify/advance            [已写]
    ├── f2c.py          转换块                             [已写]
    ├── reconcile.py    cpp_candidates 一致性              [已写]
    ├── todo_v2.py      todo_v2.yml 解析/校验/打勾          [新增]
    ├── report.py       agent 输出契约 schema 校验         [新增]
    ├── gap.py          gap 测试路径分类/清理              [新增]
    ├── verify.py       测试失败/通过验证、回归             [新增]
    ├── runner.py       test.py v2 实现(CMake 编排+结果)    [新增]
    ├── tdd.py          tdd 固定流程编排                   [新增]
    └── fix.py          edd fix 流程(error-to-test→tdd)   [新增]
```

**API 简洁原则**:模块只导出少数几个函数;参数显式;无模块级可变状态
(共享状态只在 EddContext / 显式参数)。

---

## 5. 待确认的可调整项

1. test.py v2 复用 CMake/CTest 构建体系(推荐)还是彻底自建构建?
2. `requirements` 类条目(无 test 字段)的验证方式:人工确认后手动标 done?
3. gap 测试提取(error-to-test)是否也套同一份 report 契约(输出文件清单)?
