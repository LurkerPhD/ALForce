# MYSTRAN 性能标杆 (persistent baseline)

> **本文件是"纯 C++ MYSTRAN 是否已优于纯 Fortran"的唯一标杆来源。**
> 标杆值一经写死不得随手改动;改动必须在本文档留痕(见 §5)。

---

## 1. 标杆值

```
MYSTRAN_FORT_BASELINE = 41.393 s
```

**判定规则(用户 2026-09-14 定):** 待测版本只要**有一次**运行的总 CPU time
**低于 41.393 s**,即判定为"优于纯 Fortran"(clause 2 PASS)。

**该规则的定位:筛选(screen),不是证明。** 理由见 §4 —— 同一个纯 Fortran 二进制
在 18 次运行里有 3 次低于此值。因此"一次低于标杆"是**必要非充分**条件:
它足以**否决**一个版本(跑不进去就是没更快),不足以**确认**一个版本。
确认须走 §4.3 的 A/B 复核。

---

## 2. 被测量的对象

| 项 | 值 |
|---|---|
| 二进制 | `build_mystran/origin_release/bin/mystran` |
| sha256 | `440be21e1ba2ad9603d557de46e7bf71f00b56ce66138d937ac1ed48fb0d5947` |
| 大小 / mtime | 6 185 448 B / 2026-09-13 17:47 |
| 源码 | `benchmarks/MYSTRAN/Source/`(纯 Fortran,无 C++) |
| 编译 | gfortran 13.3.0,-O2 release,**含 `-falign-functions=64`**(两侧同款,见 `f2c_mystran.json` 的 `policy_flags` / `generic_builder.DEFAULT_MODE_FLAGS`) |

## 3. 测量协议

**指标:** `Benchmark Total CPU time` —— 即
`.github/skills/mystran-benchmark/scripts/benchmark_mystran.py` 结尾打印的
"各 deck 子进程 CPU (user+sys) 之和"。它**不是 wall clock**:harness 的文件准备
时间不计入,其他进程抢核也不计入,因此对负载免疫。

**唯一合法命令(只跑纯 Fortran 侧 —— 标杆只由它定义):**

```bash
cd /home/lurker/deepf2c
T=$CLAUDE_JOB_DIR/tmp/baseline
run() { timeout 900 .venv/bin/python \
  .github/skills/mystran-benchmark/scripts/benchmark_mystran.py -x "$1" 2>&1 \
  | grep "Total CPU time" | grep -oE "[0-9]+\.[0-9]+"; }
for i in $(seq 1 9); do run build_mystran/origin_release/bin/mystran >> $T/fort.txt; done
python3 -c "import statistics as s; v=[float(x) for x in open('$T/fort.txt')]; print(min(v), s.median(v), max(v))"
```

**清洁状态要求:** 无 runner 在跑、无并发构建、无第二个测量进程(见记忆
`commit-before-running-regression`);测量前记录 `uptime` 的 load average。

**禁止事项:**
- 不得用 `tests/perf/*.f` 的 micro-benchmark 代替(decks 尺度才代表真实负载)。
- 不得用 wall clock 代替该指标。
- 不得只跑一次就下结论(§4)。

**机器:** AMD Ryzen 9 7900X (12C/24T),Linux 7.0.0-31,zsh。
**编译器:** gfortran / g++ 13.3.0 (Ubuntu 13.3.0-6ubuntu2~24.04.1)。

---

## 4. 必须与规则一起读的噪声事实

### 4.1 实测样本(2026-09-14,同一二进制,清洁状态)

| 会话 | 协议 | 9 次(按时间序) | min | median | max |
|---|---|---|---|---|---|
| A | 无预热 | 41.779 41.864 41.901 41.520 41.297 41.344 41.348 41.247 41.393 | 41.247 | **41.393** | 41.901 |
| B | 预热 1 次后 | 41.819 41.934 41.827 41.838 41.872 41.421 41.376 41.280 41.429 | 41.280 | 41.819 | 41.934 |
| 合并 | — | n=18 | 41.247 | 41.475 | 41.934 |

**标杆取 A 会话的中位值 41.393 s。** 合并 18 次的中位值 41.475 s 与之相差
0.2%,作为佐证记录。两者都远小于会话间差异本身。

### 4.2 三个可复现的系统性效应

1. **每个会话的前 ~5 次偏慢,之后回落到平台。** A 的前 3 次 41.78–41.90、
   B 的前 5 次 41.82–41.93;两个会话的后段都落在 41.25–41.43。
   预热**不是**跑一次就够 —— B 预热了 1 次,其前 5 次仍未落回平台。
   该漂移持续约 4 分钟(≈5 次运行)。
2. **同一二进制跨会话中位值差 1.03%**(41.393 vs 41.819)。
3. **同一二进制 18 次全距 1.66%**(41.247–41.934)。

**⇒ 结论:低于 ~2% 的差异,单次测量分辨不了。**

### 4.3 同一会话内前段与后段**不可比**

§4.1 的 A 会话已自证:同一二进制、同一会话,前段 41.78–41.90、后段 41.25–41.43。
**一个样本在会话里所处的位置会改变它的值约 1%。**

**⇒ 要比两个版本,必须交错(interleaved A/B),不能"先跑完 A 再跑完 B"。**
两侧各自与同一个绝对标杆比时不受此影响 —— 这正是标杆取绝对值的意义:
被测量的是"某版本离 41.393 有多远",不是"两个版本相差多少"。

**标杆值本身只由纯 Fortran 侧定义。** 被测版本(C++ 侧)不参与标杆的建立,
也不需要为建立标杆而测量 —— 它只在应用 §5.1 规则时被跑。

---

## 5. 规则

1. **clause 2 判定。** 待测版本**从当前 HEAD 重建**(静态二进制不会变慢,
   跑旧二进制得不到信息),跑**与 §3 相同的指标**(`Benchmark Total CPU time`)
   与相同的清洁状态要求,≥9 次;任一次 < 41.393 s ⇒ 该版本 clause 2 记为"曾达标"。
   §3 的命令是**标杆侧**(纯 Fortran)的命令,不适用于待测版本 —— 只共用指标与状态要求。
2. **确认。** 一次低于标杆不足以定论(§4.2 第 3 点:同一二进制 18 次里有 3 次
   低于该值)。要宣布"确实更快",须补一次**交错 A/B**(`test_perf.py` 的
   `run_abab` 形状,或手工 ABAB),Fortran 侧用当前 `origin_release` 二进制,
   比较**比值**而非绝对值。A/B 不成立 ⇒ 记为漂移,不改结论。
3. **不得为达标而改标杆。** 标杆只在下列情形更新:纯 Fortran 二进制被重建
   (sha256 改变)、构建标志改变、机器/编译器换代。更新时在 §6 追加一行,
   写明旧值、新值、原因、新样本。
4. **clause 3(门禁)与本标杆无关。** 门禁走 `regression_test.sh`,
   验收线是 `all_pass` tag(见记忆 `performance-acceptance-line-is-all-pass`)。
   本标杆只服务 clause 2。
5. **标杆被写死在此处,不进 `docs/audit_series_20260908.md`。** 审计系列只收
   逐轮报告;标杆是单一真源,复制一份就多一个会漂移的副本。

---

## 6. 变更记录

| 日期 | 旧值 | 新值 | 原因 | 样本 |
|---|---|---|---|---|
| 2026-09-14 | — | 41.393 s | 首次建立(用户指示) | 会话 A 9 次 median;合并 18 次 median 41.475 佐证 |

---

## 7. 被测量对象(C++ 侧)

**不参与标杆的建立。** 只在 §5.1 规则下被跑,且每次都应重新构建当前 HEAD ——
静态二进制不会"变慢",跑旧二进制得不到任何信息。

当前参考(重建于 `all_pass` = `2dd0ccdc`,sha256 `0f5b4412...`):
min 45.678 / median 47.107(§4.3 的热状态使该绝对比偏高;不据此下结论)。
