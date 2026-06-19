---
name: nastran95-clean-build-test
description: 'Clean build NASTRAN-95 from scratch and run full benchmark suite. Use when: verifying a pristine build, testing after deepf2c modifications, generating fresh benchmark baselines, or debugging build system issues.'
user-invocable: true
---

# NASTRAN-95: Clean Build & Test

> ⚠️ NASTRAN-95 目录是只读的，禁止修改任何源文件。

## 用途

三阶段自动化流程：
1. **Clean** — `make distclean` + 移除所有构建产物（`.o`、`.a`、`configure`、`Makefile.in` 等）
2. **Build** — `aclocal → automake → autoconf → ./configure → make`，从零开始完整编译
3. **Test** — 调用 benchmark runner 运行所有测试用例并生成报告

## 用法

```bash
# 从项目根目录运行
python3 .github/skills/nastran95-clean-build-test/scripts/clean_build_test.py

# 跳过工具检测
python3 .github/skills/nastran95-clean-build-test/scripts/clean_build_test.py --skip-tools-check

# 指定目录
python3 .github/skills/nastran95-clean-build-test/scripts/clean_build_test.py \
    --nastran-dir benchmarks/NASTRAN-95 \
    --output-dir benchmarks/output
```

## 参数

| 参数 | 说明 |
|------|------|
| `--nastran-dir` | NASTRAN-95 目录路径（默认: `benchmarks/NASTRAN-95`） |
| `--output-dir` | 报告输出目录（默认: 当前目录） |
| `--skip-tools-check` | 跳过构建工具预检（gfortran、make 等） |

## 流程输出示例

```
================================================================
  NASTRAN-95 Clean Build & Test
================================================================

================================================================
  STEP: Pre-flight: check build tools
================================================================
  [INFO] All build tools found

================================================================
  STEP: Clean build artifacts
================================================================
  [INFO] make distclean completed
  [INFO] Clean completed

================================================================
  STEP: Regenerate build system (aclocal + automake + autoconf)
================================================================
  [CMD] [aclocal] aclocal
  [CMD] [automake] automake --add-missing
  [CMD] [autoconf] autoconf
  [INFO] Build system regenerated

================================================================
  STEP: Configure
================================================================
  [CMD] [configure] ./configure
  [INFO] configure completed

================================================================
  STEP: Compile (make)
================================================================
  [CMD] [make] make -j$(nproc)
  [INFO] Build successful — mds/nastran (1234 KB)

================================================================
  STEP: Run benchmark suite
================================================================
  ... (benchmark output) ...

================================================================
  COMPLETE — Elapsed: 180s
  Report:   ./nastran95-benchmark-report.log
  Exit:     ALL PASSED
================================================================
```

## 依赖关系

该脚本自动调用 `nastran95-benchmark` 技能中的 [run_benchmarks.py](../nastran95-benchmark/scripts/run_benchmarks.py) 执行测试阶段。如果 benchmark 脚本不存在，则回退到 `make check`。
