# LAPACK 性能标杆 (persistent baseline)

> **本文件是 LAPACK 三层树(C++ 侧 vs 纯 Fortran 参考侧)性能的唯一标杆来源。**
> 标杆值一经写死不得随手改动;改动必须在本文档留痕(见 §6)。

---

## 1. 标杆值

本语料是 **tree 型**(产物是静态库 + CTest 注册的 215 个驱动,不是单个可执行文件),
所以标杆有两个指标,各自成对;两个指标**不可混用**(见 §3)。

**指标 A —— driver 自报 CPU(各驱动日志里的 `Total time used` 求和):**

```
LAPACK_FORT_REFERENCE_A = 113.44 s   ← 纯 Fortran 参考侧 origin_release(分母)
LAPACK_CXX_CURRENT_A    = 119.22 s   ← 转换后 C++ 侧 curr/build
```

**指标 B —— suite 进程 CPU(`ctest` 调用自身的 user+sys):**

```
LAPACK_CXX_CURRENT_B    = 122.23 s   ← 转换后 C++ 侧 curr/build
LAPACK_MASTER_CXX_B     = 124.95 s   ← origin/master 的 C++ 侧(被取代的锚,仅作参照)
```

**判定规则:** 待测版本按 §3 的协议测 **指标 A**,与 `113.44 s` 比 →
**`current / reference ≤ 1.02`** 即无回归(1.02 是 `all_pass` 验收线,见 §5.4)。

**当前读数(2026-09-22):**

| 对比 | 指标 A(driver) | 指标 B(suite) |
|---|---|---|
| 当前 C++ / 纯 Fortran 参考 | `119.22 / 113.44` = **1.051** | 参考侧未测(记 `-`) |
| 当前 C++ / origin/master C++ | `119.22 / 121.96` = **0.978** | `122.23 / 124.95` = **0.978** |

两个指标给出**同一个方向、同一个量级**(0.978),互为佐证。

---

## 2. 被测量的对象

| 项 | 当前 C++ 侧 | 纯 Fortran 参考侧 | origin/master C++ 侧 |
|---|---|---|---|
| 树 | `build_lapack/curr/build` | `build_lapack/origin_release` | `mw_master/build_lapack/curr` |
| 产物 | `curr/bin/` 下 62 个驱动(105.2 MB) | `origin_release/bin/` 下 62 个驱动 | `curr/bin/` 下 62 个驱动(103.8 MB) |
| 归档标识 | 见 §"证据归档" | 见 §"证据归档" | `lapack_bin` / `lapack_ref_bin` |
| C++ 编译单位 | 6980 个,**全部 `-O3` + `-falign-functions=64`** | — | 7042 个,**全部 `-O3`,0 个对齐** |
| Fortran 编译单位 | 14022 条命令,**0 个对齐** | 14022 条命令,**0 个对齐** | 同左 |

**"产物"是那批驱动可执行文件,不是 `liblapack.a`。** CTest 跑的是
`curr/bin/` 下的 62 个静态链接驱动,被测量的时间属于它们;`.a` 已被链进这些驱动,
不含额外信息,因此归档时排除。

**源码:** `benchmarks/lapack/`(LAPACK 3.x + 自带 BLAS/TESTING),C++ 侧由 deepf2c
把 6794 个 Fortran 源转换而来,EDD 全量替换(`mode=allcpp`)。
**编译:** gfortran / g++ 13.3.0 (Ubuntu 13.3.0-6ubuntu2~24.04.1)。
**机器:** AMD Ryzen 9 7900X (12C/24T),Linux 7.0.0-31,zsh。

**证据归档(master 侧的树已删,二进制在此):**
`benchmarks/history/20260922-134547_1ea3fe10_master/`

| 归档成员 | 内容 | 对得上 |
|---|---|---|
| `lapack_bin.tar.zst` | master 的 62 个 C++ 驱动可执行 | 逐字节 62/62 |
| `lapack_ref_bin.tar.zst` | master 的 62 个纯 Fortran 参考驱动 | 逐字节 62/62 |
| `mystran_curr` / `mystran_origin` | master 的 MYSTRAN 两侧 | sha 一致 |
| `lapack_cpp_candidates.tar.zst` | master 的生成 C++(13598 文件) | digest 记于 META |

参考侧驱动的 `f2c::` 符号数为 **0**(纯 Fortran),C++ 侧为 1600 —— 归档的不只是
"两个 tar",而是两侧各自的证据。`.a` 文件**未归档**:它们已被静态链进这些驱动。

> **两侧库大小差 6.5×** 是转换的直接后果(生成 C++ 带来更宽的符号与模板实例),
> 不是缺陷;它也是 §3 判别"这个二进制到底是哪一侧"的依据之一。

---

## 3. 测量协议

**两个指标必须分开,混用会得到无意义的比值:**

| | 指标 A(driver) | 指标 B(suite) |
|---|---|---|
| 是什么 | 各驱动**自己打印**的 `Total time used = X seconds`,按 `TESTING/*.out` 求和 | `ctest` 这次调用的 **user+sys**(`RUSAGE_CHILDREN` 差值) |
| 谁产生 | `lapack_testing.py` 生成的驱动日志 | `scripts_v2/edd/bench_suite.py` 的 `_run_suite` |
| 打印在哪 | 不打印,由阅读者求和 | `Benchmark Total CPU time: X.XXXs` |
| 历史可比性 | **与 master 时代一致**(master 的 `benchmark_lapack.py` 用同一个求和) | 新机制引入 |

**实测二者不等**:同一棵树、同一轮,指标 A `119.22`、指标 B `122.23`,差 3.0s ——
驱动自报的时间不含 ctest 自身的进程开销。**把 A 的分子除以 B 的分母是比较错误的
来源**(本仓库曾据一个混用比值得出 1.005,后修正为 0.978)。

**宽度是测量的一部分。** LAPACK 自己的 `CTEST_JOBS = 8` 被忠实迁进
`verification_plan.json` 的 `run.jobs`,两侧都按 `-j 8` 跑。同一份 `src/` 无关的
Fortran 源,`-j 24` 报 `162.62s`、`-j 8` 报 `113.58s`(1.43×)——**换宽度会静默
使比值失效**。

**唯一合法命令(指标 A,两侧同款):**

```bash
cd /home/lurker/deepf2c
S=$CLAUDE_JOB_DIR/tmp/lapack_base.sh
bash $S mine_fortran build_lapack/origin_release        5
bash $S mine_cpp     build_lapack/curr/build            5
```

脚本每轮清空 `TESTING/*.out` → `ctest -j 8 --timeout 60` → 按 §3 指标 A 求和,
末尾打 `MEDIAN … min … max …`。

**清洁状态要求:** 无 runner、无并发构建、无第二个测量进程;每轮记录
`uptime` 的 load average。**不得**用 `tests/perf/*.f` 的 micro-benchmark 代替
(decks 尺度才代表真实负载),不得只跑一次就下结论(§4)。

---

## 4. 噪声事实

### 4.1 实测样本(2026-09-22,同一会话,交错 A/B,指标 A)

| 树 | 5 次(按时间序) | median |
|---|---|---|
| 我的纯 Fortran 参考 | 113.17 113.45 113.44 113.43 113.50 | **113.44** |
| master 纯 Fortran 参考 | 113.44 113.17 113.22 113.30 113.39 | **113.30** |
| 我的 C++ | 119.22 119.06 119.17 119.33 119.49 | **119.22** |
| master C++ | 122.17 122.22 121.96 121.84 121.80 | **121.96** |

指标 B(suite,交错,同 j8):

| 树 | 5 次 | median |
|---|---|---|
| 我的 C++ | 121.66 122.08 122.40 122.23 122.27 | **122.23** |
| master C++ | 124.67 124.91 125.06 125.25 124.95 | **124.95** |

### 4.2 控制组:参考侧两次测量相等

**两侧的纯 Fortran 参考树是同一份 Fortran 源码、同一套 flags**(`113.44` vs
`113.30`,`1.001`)。这个控制组说明:本次会话的测量本身可信,`0.978` 的差异
**不来自测量漂移**,来自 C++ 侧。

### 4.3 噪声量级

同一树 5 次全距 ≤ 0.5%(113.17–113.50 / 119.06–119.49),远小于会话间差异。
**⇒ 低于 ~1% 的差异,单次测量分辨不了;≥5 次取中位,且必须交错。**

---

## 5. 规则

1. **两侧都用指标 A 比较**(两侧同款脚本、同宽度、同清洁状态、交错)。
   指标 B 只在两者都为 B 时才比。
2. **控制组先行。** 任何一次"我的 C++ 优于 master C++"的结论,必须伴随
   参考侧两棵树的读数;参考侧不一致就说明测量不可信,结论作废。
3. **不得只跑一次。** 5 次取中位是下限;方向性结论要求范围**不相交**
   (本次 `122.40 < 124.67`)。
4. **1.02 是 `all_pass` 验收线**(AGENTS.md §"Efficiency Criterion")。基准锚是
   `all_pass`(`1ea3fe10`,2026-09-20),它是 C++-vs-C++ 的滚动标尺;纯 Fortran
   参考侧**不是验收线**,只用于回答"离 Fortran 有多远"。使用前必须
   `git rev-parse --short all_pass` 确认它指向哪里——归档目录名里有 "all_pass"
   不等于它就是 tag。
5. **不得为达标而改标杆。** 只在下列情形更新:参考二进制被重建、构建 flags 改变、
   机器/编译器换代。更新时在 §6 追加一行。

---

## 6. 变更记录

| 日期 | 旧值 | 新值 | 原因 | 样本 |
|---|---|---|---|---|
| 2026-09-22 | — | A: ref 113.44 / cpp 119.22;B: cpp 122.23 | 首次建立(用户指示,老方法 5 次取中位) | §4.1 |

---

## 7. 已知残留:参考侧未对齐,且两侧同样

AGENTS.md 的"Global 64-byte function alignment"要求**两侧**都带
`-falign-functions=64`。实测(`ninja -t commands`,权威产物):

- C++ 侧:当前树 6980 个编译单位**有**对齐;master 的 LAPACK C++ **0 个**(该策略
  在 LAPACK 上从未落地——master 的 `_enable_cxx_in_cmake(overlay_dir,
  extra_cxx_flags)` 声明了参数却从未引用)。
- Fortran 参考侧:**两棵树都是 0 个**(各 14022 条命令)。

**⇒ 参考侧(比值的分母)在两次测量里同样未对齐。** 这是违反策略的残留,但它
**不使 §4 的 like-for-like 失效**:两侧处境相同,`0.978` 是"未对齐的 master C++
vs 对齐的当前 C++",不是"对齐 vs 未对齐"的假象。任何引用
C++-vs-Fortran 比值(`1.051`)的人必须先说明参考侧未对齐——这正是 AGENTS.md
警告的"引用比值必须声明参考侧是否对齐"。

对齐参考侧会把分母压低(AGENTS.md 记录参考侧对齐后约快 12.6%),届时
`1.051` 会变大。**这是已知未做的项,不是本标杆的一部分。**

**作者已裁定(2026-09-22):保持现状,只记录,不做。** 理由与前引 AGENTS.md
的残留一致——对齐会改变分母,使已有标杆数字不可比;而 treat 它作为待办会
在下一次基线更新时被误当作"顺手改掉"。**任何引用 `1.051` 的人必须连同
"参考侧未对齐"一起引用。**
