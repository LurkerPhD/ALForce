---
name: mystran-timebench
description: '对比 MYSTRAN 纯 Fortran 参考与最新混合版 (f2c_state.json) 的 benchmark 耗时,生成逐 deck 时间对比报告,定位性能热点并判定 parity。Trigger words: mystran 时间对比, mystran timebench, 纯 vs 混合 性能, timebench_mystran.'
argument-hint: '[--rebuild-mixed] [--rebuild-ref] [--deck-dir DIR] [--quick] [--repeat N] — MYSTRAN 纯 vs 混合 时间对比'
user-invocable: true
---

# MYSTRAN 纯 Fortran vs 混合版 时间对比 Skill

对比**纯 Fortran 参考**与**最新混合版** (由 `build_mystran/f2c_state.json`
的当前状态决定) 在 MYSTRAN 验证 deck 上的耗时,产出逐 deck 时间报告 +
工具级诊断 (strace/perf/time/flamegraph),**找出系统性热点并驱动修复**,
最终 goal:**不断修复直到混合版 benchmark 运行效率与纯 Fortran 相当
(parity),然后提交**。

## 最终 Goal — 修复循环

```
loop:
  1. 跑 timebench → 得到 total_ratio 与热点证据
  2. 若 total_ratio ≤ 1.15x (且单 deck ≤ 2x): STOP,提交
  3. 从报告诊断区读根因 (syscall delta / perf 计数器 / 热点函数)
  4. 定位 src/ 根因 → 修复 (generic, 不硬编码特例)
  5. 重建混合版 (--rebuild-mixed) → 回到 1
```

效率问题是**所有 stem 累积出的系统性问题**(runtime/生成代码模式的通病),
不要按二分法找"个别坏 stem"——用工具证据定位 runtime 层面的系统性根因
(I/O 路径、内存分配、数组抽象开销等)。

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

# 深挖单个热点 (加 ltrace + callgrind, 开销 10-50x)
python3 .github/skills/mystran-timebench/scripts/timebench_mystran.py \
  --deck-dir vic/10 --diagnose 1 --extra

# 需要火焰图符号 (修 [unknown]): 先用 relwithdebinfo 重建再诊断
python3 scripts_v2/edd/generic_builder.py \
  --config f2c_mystran.json \
  --build-dir build_mystran/curr --f2c-state build_mystran/f2c_state.json \
  --mode relwithdebinfo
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

## 工具诊断 (自动内置于报告)

对热点 TOP N deck (默认 5, `--diagnose N` 调整), 报告自动双二进制采集:

| 工具 | 用途 | 报告区 |
|------|------|--------|
| `strace -c -f` | syscall 计数汇总 — I/O 风暴/路径解析证据 | syscall delta 表 |
| `perf stat` | 硬件计数器 (cycles/instructions/cache/branch) | perf 指标对比表 |
| `/usr/bin/time -v` | rusage 拆分 (user/sys/RSS/page faults) | rusage 表 |
| `perf record` + report | CPU 采样热点函数 TOP | 热点函数表 |
| flamegraph (`flamegraph.pl` + `stackcollapse-perf.pl`, 装在 `~/.local/bin/`) | 火焰图 SVG | `work/flame_*.svg` 链接 |
| `ltrace -c` / `valgrind --tool=callgrind` | 库函数追踪/精确指令计数 (开销大) | `--extra` 时启用 |

工具缺失时该工具输出 `missing` 标注, 不阻塞报告 (fallback 缺失即可)。

**经验判读**:
- `sys time` 远大于 `user time` ⇒ syscall 风暴 (readlink/getcwd/openat
  delta 表直接给证据) → 查 `src/runtime/unit_manager.h` 的 reopen/
  register 路径。
- `instructions` 比值 ≈ wall 比值 ⇒ 纯计算量问题 → 看热点函数表/
  火焰图, 查数组抽象 (`array_v2.h`/`fortran_descriptor.h`)、重复拷贝。
- `cache-misses` 比值显著高于 instructions 比值 ⇒ 内存访问模式问题
  (列主序遍历、伪共享)。
- 火焰图符号是 `[unknown]` ⇒ 需要调试信息: 用 `--mode relwithdebinfo`
  重建 (`generic_builder.py --mode relwithdebinfo`, `-O2 -g`, perf 可符号化)。

## 修复循环 (达成 parity 的路径)

1. 跑 `--rebuild-mixed` 的全量 timebench, 读总比值与诊断。
2. 按经验判读定位**系统性根因** (runtime 层, 非"个别 stem"):
   修 `src/` 对应位置 — 修复必须 generic (不分支于具体变量/文件名),
   且遵循"有失败测试先行"的 TDD 约定 (性能修复也要有能复现的测试)。
3. 每轮修复后: 重建 → 重跑 timebench → 比较总比值。
   同时跑正确性验证 (`scripts_v2.edd.bench_cli build_mystran`) 确认输出仍一致。
4. 达成 `total_ratio ≤ 1.15x` 后提交 (skill 改动与修复分开提交)。

## 已消除的系统性 I/O 瓶颈 (2026-08-31)

strace 证据驱动, 三个修复已提交 (commit 5cca2c97), 每个小 deck 消除:
1217 readlink + 3365 ftruncate + 3365 open_memstream:

1. **memstream 复用**: 每条格式化 WRITE 的 open_memstream/fclose → thread_local
   复用流。见 `src/runtime/write.h` 的 `_f2c_batch_ms`。
2. **ftruncate 守卫**: 顺序写只在覆盖旧内容时截断 (缓存 `seq_trunc_end`,
   append 跳过 syscall)。
3. **realpath 缓存**: `INQUIRE(FILE=)` 的 `_norm_path` 加 thread_local memo,
   消除 1200+ readlink。

剩余热点 (perf 证据): 大 deck 计算段 malloc/free ~13%、数组切片临时对象
~3.5%、每 I/O 语句 `sync_position_to_fortran` 的 lseek 桥 (~9000 次/小 deck)。

## 已知正确性缺陷 (非性能, 需另修)

混合版 11 个 LANCZOS deck FAIL (MODE PAIR 数值差异) 源于 **6 个 stem 的
C++ 依赖闭包** (`ARPACK_LANCZOS_EIG` + `LINK0_Interface` +
`SURFACE_FIT_Interface` + 3 个 `EIG_LANCZOS_ARPACK_*_Interface`):
这些 stem 的 Fortran 源在当前 gfortran 下编不过 (dvout 接口 mismatch /
ONE 歧义 / USE PASS 模块), 必须 C++, 而其 C++ 转换版有数值缺陷。
修复属 deepf2c 转换质量问题, 走 TDD (f2c-error-to-test → deepf2c-tdd),
不要归到性能任务。

## 与其他 skill 的关系

- `scripts_v2/edd/generic_builder.py` — 重建二进制 (任何 corpus, 任何状态)。
- `scripts_v2.edd.bench_cli` — 正确性对比 (PASS/FAIL);本 skill 只关心**耗时**,
  不比较输出数值。
- `edd-loop` / `find_bad_apples` — EDD 混合构建与正确性二分;时间归因参考
  其二分机制。

## 临时文件约束 (Temp-file constraint)

任何临时文件 (临时脚本、日志、调试输出、中间产物) 只允许写入被
`.gitignore` 覆盖的目录 (如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等);
严禁写入任何未被 `.gitignore` 覆盖的目录。
