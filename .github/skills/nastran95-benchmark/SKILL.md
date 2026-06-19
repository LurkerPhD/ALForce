---
name: nastran95-benchmark
description: 'Run NASTRAN-95 benchmark suite: build, execute all test cases, compare with demoout reference outputs, and generate a summary report. Use when: validating NASTRAN-95 correctness after changes, generating benchmark data for deepf2c conversion comparison, or running regression tests.'
user-invocable: true
---

# NASTRAN-95: Benchmark Runner

> ⚠️ NASTRAN-95 目录是只读的，禁止修改任何源文件。

## 用途

自动执行 NASTRAN-95 的完整测试流程：
1. 检查/构建 NASTRAN-95 可执行文件
2. 运行所有测试用例（`inp/` 中 ~140 个 + `test/` 中 3 个冒烟测试）
3. 将实际输出与 `demoout/` 中的参考文件做差分比较
4. 生成汇总报告

## 用法

```bash
# 从项目根目录运行
python3 .github/skills/nastran95-benchmark/scripts/run_benchmarks.py

# 指定 NASTRAN-95 目录和输出目录
python3 .github/skills/nastran95-benchmark/scripts/run_benchmarks.py \
    --nastran-dir benchmarks/NASTRAN-95 \
    --output-dir .

# 跳过构建检查（假设已编译好）
python3 .github/skills/nastran95-benchmark/scripts/run_benchmarks.py --skip-build

# 只运行指定测试
python3 .github/skills/nastran95-benchmark/scripts/run_benchmarks.py \
    --test d01011a.inp d01011b.inp
```

## 参数

| 参数 | 说明 |
|------|------|
| `--nastran-dir` | NASTRAN-95 目录路径（默认: `NASTRAN-95`） |
| `--output-dir` | 报告输出目录（默认: 当前目录） |
| `--skip-build` | 跳过构建检查 |
| `--test [names...]` | 只运行指定测试文件 |

## 报告格式

输出文件 `nastran95-benchmark-report.log` 包含：

```
================================================================
  NASTRAN-95 Benchmark Report
================================================================
  Timestamp:     2026-06-19 12:00:00
  Total tests:   143
  Passed:        140
  Failed:        2
  Errors:        1
  Pass rate:     97.9%

  ------------------------------------------------
   Test                                      Status   Time     Notes
  ------------------------------------------------
   d01011a.inp                               PASS     2.3s
   d02022a.sh                                FAIL     1.5s     diff: 12 lines differ
   ...
  ------------------------------------------------

================================================================
  Failure Details
================================================================

  --- d02022a.sh (FAIL) ---
  Runtime: 1.5s
  --- diff output ---
  ...
================================================================
  End of Report
================================================================
```

## 脚本说明

[run_benchmarks.py](./scripts/run_benchmarks.py) 是独立可执行脚本，无外部依赖（仅使用 Python 标准库）。
