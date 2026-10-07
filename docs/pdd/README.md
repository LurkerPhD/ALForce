# PDD 章（ALCorpora 子模块）— 索引

> 本目录讲 **PDD 层**：`ALCorpora/` 子模块如何把真实 Fortran 工程规范化为
> **构建协议 + 验证协议**，以及语料如何入库、如何验收。
>
> 主仓如何消费这些协议（EDD）见 [`../engine/`](../engine/)；
> 协议字段的逐字段 schema 见 [`../reference/data-structures.md`](../reference/data-structures.md)。

## 章节

| 文件 | 内容（逐行级） |
|---|---|
| [`overview.md`](overview.md) | `alcorpora/` 核心包：`tree_anchor`（`${TREE}` 展开）、`compile_commands`、`flat_cmake`、`seams`、`volatiles`、`verification_plan`、`private_protocol`、`output_layout`、`agent` |
| [`admission.md`](admission.md) | 语料入库与验收：`admit.py`/`bench.py`/fetch skill/onboard skill、`benchmark/` 目录约定、`.corpus-<NNN>/` 暂存、`prepare-ops.json` |

## 两个仓库的接缝

主仓 `src/compile_commands.py:17` 直接 `from alcorpora.tree_anchor import TREE, expand_tree`
——`ALCorpora/` 不是可选附件，是内核的依赖。`${TREE}` 模板的展开规则由
[`overview.md`](overview.md) 的 `tree_anchor` 一节给出，这是两个仓库唯一的语义接缝。

## PDD 的定位（AGENTS.md）

- **PDD** 拉真实项目作为**语料 + 开发需求来源**；语料是**数据**，机器无关。
- **EDD** 在语料上跑转换，把 f2c 的错误隔离成最小复现。
- **TDD** 用最小复现驱动 `src/` 的开发。

本目录只讲 PDD；EDD/TDD 是主仓的方法，见 [`../engine/`](../engine/)。
