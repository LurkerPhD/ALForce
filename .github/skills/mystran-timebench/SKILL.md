---
name: mystran-timebench
description: '对比 MYSTRAN 纯 Fortran 参考与最新混合版 (f2c_state.json) 的 benchmark 耗时,生成逐 deck 时间对比报告,定位性能热点并判定 parity。Trigger words: mystran 时间对比, mystran timebench, 纯 vs 混合 性能, timebench_mystran.'
argument-hint: '[--rebuild-mixed] [--rebuild-ref] [--deck-dir DIR] [--quick] [--repeat N] — MYSTRAN 纯 vs 混合 时间对比'
user-invocable: true
---

# MYSTRAN 纯 Fortran vs 混合版 时间对比 Skill

对比**纯 Fortran 参考**与**最新混合版** (由 `build_mystran/f2c_state.json`
的当前状态决定) 在 MYSTRAN 验证 deck 上的耗时,产出逐 deck 时间报告,
找出混合版性能热点,最终目标是**混合版 benchmark 效率与纯 Fortran 相当**
(parity)。

## 背景与术语

| 版本 | 二进制 | 来源 |
|------|--------|------|
| **纯 Fortran 参考** | `build_mystran/origin_release/bin/mystran` | 未替换源码的 Release 构建 (golden 参考) |
| **最新混合版** | `build_mystran/curr/bin/mystran` | 按 `build_mystran/f2c_state.json` 当前状态 (PASS stems 用 C++) 的 Release 构建 |

- **"最新版" 的定义**: `build_mystran/f2c_state.json` 当前状态对应的版本
  (即 EDD 混合构建进度: 每个 stem `PASS` = 该 stem 用 C++ 替代)。
  状态文件时间戳晚于 `curr/bin/mystran` 构建时间 ⇒ 二进制可能过期,应
  用 `--rebuild-mixed` 按当前状态重建后再计时。
- **参考端选择**: 计时对比必须用 `origin_release` (Release, 无调试输出)。
  不要用 `fort_ref/bin/mystran` —— 那是带 DBG 调试行的非 Release 构建,
  会慢且产出不可比。

## 用法

```bash
# 完整对比 (用当前二进制, 不重建)
python3 .github/skills/mystran-timebench/scripts/timebench_mystran.py

# 先按当前 f2c_state.json 重建混合版, 再对比
python3 .github/skills/mystran-timebench/scripts/timebench_mystran.py --rebuild-mixed

# 重建混合版 + 重建纯 Fortran 参考
python3 .github/skills/mystran-timebench/scripts/timebench_mystran.py \
  --rebuild-mixed --rebuild-ref

# 快速模式 (跳过慢 deck 重复, 只跑单遍)
python3 .github/skills/mystran-timebench/scripts/timebench_mystran.py --quick

# 只跑某个子集 (例如 vic/10 大 deck)
python3 .github/skills/mystran-timebench/scripts/timebench_mystran.py --deck-dir vic/10

# 调 parity 阈值 / 重复轮数
python3 .github/skills/mystran-timebench/scripts/timebench_mystran.py \
  --target-ratio 1.3 --max-deck-ratio 3.0 --repeat 5
```

> 注意: 脚本用 `python3` 运行 (与 benchmark 一致), 不需要 pypy3。
> 全量 470 deck + Phase-B 重复可能耗时较长 (大 deck 混合版单个 30-40s),
> 建议先 `--deck-dir vic/10` 快速摸底。

## 测量方法

**两阶段** (脚本内置):

1. **Phase A — 全量单跑**: 两个二进制各跑一遍全部 deck, 记录 wall 与
   MYSTRAN 自报 `Total CPU time`, 同时标记 CRASHED / TIMEOUT。
2. **Phase B — 慢 deck 交错重复**: 对参考端 wall `>= --min-time` 的 deck,
   交替运行两个二进制 `--repeat` 轮 (ABAB, 每轮翻转先后顺序以抹平时钟
   漂移), 取各自**中位数**作为稳定耗时。

被任一二进制 CRASHED / TIMEOUT 的 deck **不参与求和与比值**,但单独列入
"排除" 报告 (排除不是隐藏, 可能本身就是问题)。

### Parity 判定

```
total_ratio = mixed_total_wall / fort_total_wall   # 仅统计两端都 OK 的 deck
PASS 当  total_ratio <= --target-ratio  且  每个 deck 比值 <= --max-deck-ratio
```

默认 `--target-ratio 1.15` (整体慢不超过 15%)、`--max-deck-ratio 2.0`
(单 deck 不慢超过 2 倍)。

## 输出

结果写入 `build_mystran/timebench/<label>/`:

| 文件 | 内容 |
|------|------|
| `report.md` | 人类可读: 汇总表、parity 判定、最慢 TOP、比值劣化 TOP、排除列表 |
| `report.json` | 完整结构化数据 (逐 deck 全字段) |
| `times.csv` | 逐 deck wall/cpu/ratio 表 |

## 报告解读 — 找问题的路径

1. **看总比值**: `> 1.15x` 即为 parity FAIL, 需优化。
2. **看比值劣化 TOP**: 高比值 deck 提示热点。
3. **看最慢 TOP**: 大 deck 的绝对耗时才是优化收益最大的地方 (小 deck
   省下的毫秒对整体 wall 无意义)。
4. **区分固定开销 vs 计算差异** (重要诊断):
   - 小 deck 比值高 (7-8x) 但绝对量小 (< 0.1s) ⇒ 多为**固定启动开销**
     (C++ 运行时初始化、IO 缓冲、进程启动), 对整体影响小。
   - 大 deck 比值 3-4x 且绝对量大 (秒级) ⇒ **真实计算热点**, 需深挖。
   - 用 `report.json` 里 wall 与 cpu 自报的差异辅助判断 (MYSTRAN 的
     `Total CPU time` 反映求解段, wall 含 IO/启动)。
5. **定位到 stem**: 找到热点 deck 后, 用 `edd-loop` skill 或
   `find_bad_apples.py` 的时间归因手段定位具体 C++ stem (见
   "时间二分归因" 一节)。

## 时间二分归因 (定位热点 stem)

当报告显示某 deck 混合版明显更慢时, 用以下流程定位是哪些 PASS stem 的
C++ 代码导致的:

1. **确认热点 deck** 能稳定复现 (单跑 + 组合都慢, 排除偶发)。
2. **用 find_bad_apples 思路做时间归因**: 构造只含部分 PASS stems 的
   `f2c_state` 子集 (其余按 Fortran), 对比时间, 二分出拖慢的 stem。
   `scripts_v2/find_bad_apples.py` 的批量二分机制可参考
   (`--batches`, BFS, checkpoint/resume)。
3. **验证**: 单个可疑 stem 单独作为 C++ 构建, 与纯 Fortran 对比该 deck
   耗时; 确认是它后, 修复逻辑 (通常是非计算开销: 数组复制、越界重分配、
   IO 缓冲、缺少 `-O2` 优化、动态分配热点等)。
4. **回归**: 修复后重跑 timebench, 确认该 deck 比值回到 ~1x 且全量
   parity 达标。

> 注意: 时间归因与 EDD 的 **正确性** 二分 (DIFF) 是两回事。这里比的是
> 耗时, 不是 PASS/FAIL。修复性能问题时不能只跑 benchmark 正确性 —
> 必须同时确认输出仍一致。

## 与其他 skill 的关系

- `mystran-build` — 重建二进制 (`--rebuild-mixed/--rebuild-ref` 内部调用它)。
- `mystran-benchmark` — 正确性对比 (PASS/FAIL);本 skill 只关心**耗时**,
  不比较输出数值。
- `edd-loop` / `find_bad_apples` — EDD 混合构建与正确性二分;时间归因参考
  其二分机制。

## 临时文件约束 (Temp-file constraint)

任何临时文件 (临时脚本、日志、调试输出、中间产物) 只允许写入被
`.gitignore` 覆盖的目录 (如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等);
严禁写入任何未被 `.gitignore` 覆盖的目录。
