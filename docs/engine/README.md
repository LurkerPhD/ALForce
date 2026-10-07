# EDD/TDD 引擎章 — 索引

> 本目录讲**本仓的流程引擎**（`scripts_v2/`）：EDD 循环怎么在真实语料上逐 stem 做
> Fortran→C++ 替换，TDD 怎么把失败逼成 `src/` 的修改，以及支撑这两者的一整套工具。
>
> 编译器内核（`.f → .cpp`）见 [`../kernel/`](../kernel/)；
> 语料层（PDD）见 [`../pdd/`](../pdd/)；协议/流程的概念说明见
> [`../protocol.md`](../protocol.md)、[`../edd.md`](../edd.md)、[`../tdd.md`](../tdd.md)。

## 章节

| 文件 | 内容（逐行级） |
|---|---|
| [`edd-loop.md`](edd-loop.md) | **EDD/TDD 主循环**：`edd_loop.py` 的 CLI、`mod.py` 的 flow 解释器、`edd_mods.edd_flow()`（真正的 EDD 循环）、`tdd_mods`/`error_to_test_mods`/`bisect_mods` 三个 flow、`todo_v2.py` 状态机、`f2c_state.json`、git 守卫、进度/报告、失败分类、retry/OOM |
| [`edd-orchestration.md`](edd-orchestration.md) | EDD 编排与构建侧：`config.py`/`decision.py`/`flip.py`/`reconcile.py`/`dependency.py`/`verify.py`/`build.py`/`generic_builder.py`/`builder_seam.py`/`agent.py`/`f2c.py` |
| [`tools.md`](tools.md) | 工具脚本：`test.py`（后端是 `edd/runner.py`）/`test_perf.py`/`tdd_loop.py`/`archive_state.py`/`rebuild_from_archive.py`/`compile_facts.py`/`build_plan.py`/`full_cpp_sweep.py`/`protocol_variant.py`，以及 `util/` 全部 |

> **命名澄清（重要）**：`scripts_v2/edd/runner.py` **不是** EDD 循环引擎——它是
> `test.py` 的测试执行后端（`runner.py:1` 自称 "test.py v2 core"，入口 `run_all`
> 在 `runner.py:1483`，全文件无 stem/cycle/flip 逻辑）。真正的 EDD 循环是
> `edd_mods.edd_flow()`（`scripts_v2/edd/modules/edd_mods.py:635`），由
> `mod.run_flow`（`scripts_v2/edd/mod.py:111`）解释执行。

## 一张图

```
        config.json ──prompt/edd/agent──┐
                                        ▼
   ALCorpora protocol.json ──▶ generic_builder ──▶ 编译/链接命令
        │  (compile_commands)   (driver_map 翻译)
        ▼
   edd_mods.edd_flow()  逐 stem（经 mod.run_flow 执行）:
     flip ─▶ build ─▶ verify(verification_plan) ─▶ decision
        │                                              │
        │ PASS: 晋级 .cpp                    FAIL: 交 error-to-test
        ▼                                              ▼
   f2c_state.json 更新                    tests/gap_* ─▶ tdd_loop ─▶ src/
```

细节见 [`edd-loop.md`](edd-loop.md) 与 [`edd-orchestration.md`](edd-orchestration.md)。
