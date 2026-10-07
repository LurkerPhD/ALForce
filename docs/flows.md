# 全景流程图 — 语料转译验证闭环

> 本文件画出**跨层的整体形态**：三层（PDD/EDD/TDD）如何首尾相接地咬合成一个闭环。
> 图以两种形式给出：**渲染图（SVG，Markdown 可直接显示）** 与 **可编辑源（drawio）**。
>
> 各层内部的逐行细节见 [`kernel/`](kernel/README.md)、[`engine/`](engine/README.md)、
> [`pdd/`](pdd/README.md)。
>
> **`test.py run` 的双线真值链不在本文件**，它在测试系统章：
> [`testing.md`](testing.md) 的「真值链」一节。

## 0. 图与源文件

| 图 | 渲染 | 可编辑源 | 内容 |
|---|---|---|---|
| 语料转译验证流程（三层闭环） | [`../assets/corpus-pipeline.svg`](../assets/corpus-pipeline.svg)（Markdown 可直接渲染；高保真位图：[`corpus-pipeline.webp`](../assets/corpus-pipeline.webp)） | [`../assets/corpus-pipeline.drawio`](../assets/corpus-pipeline.drawio) | PDD 建协议 → EDD 跑混合构建 → TDD 修转译器 → 全回归 → 回到 EDD |

> 图片放在仓库根的 `assets/`（**被 git 跟踪**）——`docs/` 是 gitignore 的，
> 放在那里 GitHub / 首页都看不到。**`.drawio` 是 XML，Markdown 不能渲染**；但同目录的
> **SVG 可以**（由 `assets/drawio_render.py` 用 drawio 自带的 viewer 在无头 Chromium 里
> 渲染成矢量 PDF 再转 SVG 生成；GitHub 会剥掉 SVG 里的 `<foreignObject>`，
> 所以不能直接用 drawio 网页版的 SVG 导出）。
>
> 测试真值链那张图在 [`testing.md`](testing.md)（源 `../assets/test-verification.drawio`，
> 渲染 `../assets/test-verification.svg`）。重新生成：`./assets/rebuild-diagrams.sh`。

### 语料转译验证流程（原图）

![语料转译验证流程：从 Fortran 语料构建、协议生成、状态表驱动的混合构建，到自校验与最小复现案例回归的闭环](../assets/corpus-pipeline.svg)

---

## 1. 语料转译验证流程（三层闭环）

**读法**：三个大框自上而下是 **PDD 流程 → EDD 流程 → TDD 流程**。
起点是 `fortran语料项目`；`Agent` 在需要泛化判断处介入（识别构建系统、读验收声明）；
`F2C转译器` 是唯一被修复的对象；右侧闭环是"失败 → 最小复现 → 修 `src/` → 全回归 → 复跑"。


**关键读法**（三层怎么咬合）：

1. **PDD 的产物是两种协议 + 一种状态**：`验证协议`（`verification_plan.json`）、
   `纯 fortran / 纯 cpp 版构建协议`（`protocol.json` 在两种语言下的投影）、
   以及从纯 fortran 协议生成的**状态表** `f2c_state.json`。
2. **两道自检验是 PDD 的闸门**：① 用原生二进制对比扁平 fortran 构建（证明**构建协议**合法）；
   ② 自主跑通验证（证明**验证协议**合法）。不合法就回改协议，不是回改代码。
3. **EDD 是"任意混合状态"的构建**：`状态表` 声明每个 stem 用 `.f` 还是 `.cpp`，
   `混合构建扁平 cmake` 据此生成，跑 `验证测试`（对 `黄金标准结果`）。
4. **失败分叉**：`是否开启修复` → 是则走 TDD（提取最小复现 → 修 `F2C转译器`），
   否则记下状态继续；`是否全处理完了` → 否则 `状态生成器` 产生下一状态，回到混合构建。
5. **TDD 的闭环**：`转译器修复 skill` 改 `F2C转译器`（只改 `src/`），
   `全回归测试` 通过后产出新的 `cpp 版源文件`，回到 EDD 再跑。

> **与代码的对应**：`状态表` = `f2c_state.json`（[`reference/data-structures.md`](reference/data-structures.md) §6）；
> 两种协议 = `protocol.json` / `verification_plan.json`（§3/§4）；
> `混合构建` = `scripts_v2/edd/generic_builder.py`（[`engine/edd-orchestration.md`](engine/edd-orchestration.md)）；
> `提取最小复现 / 转译器修复 skill` = [`.github/skills/`](skills.md)。

---

## 2. 编辑与重导出

- **改图**：用 draw.io 打开 [`../assets/corpus-pipeline.drawio`](../assets/corpus-pipeline.drawio)。
- **重生成**：`./assets/rebuild-diagrams.sh` —— 就地覆盖 `corpus-pipeline.svg`
  / `test-verification.svg`（用 drawio 自带 viewer + 无头 Chromium，无需 draw.io 桌面版）。
- **纪律**：`.drawio` 是可编辑**真源**，`.svg` 由脚本生成——改图只改 `.drawio`
  再重跑脚本，**不要手改 SVG**（否则源与图漂移）。

---

*图源来自 `pve-migration/timeline`；`.drawio` 为可编辑真源，`.svg` 由 `assets/drawio_render.py` 生成，`.webp` 为 draw.io 原导出（高保真位图）。*
