# **ALForce** — **A**bi **L**evel **FOR**tran **C**pp **E**quivalencer

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)

> **F2C** · **转译器** · **ABI 级二进制双向兼容** · **F77/F90/F95** · **gfortran/ifort** · **代理驱动 Harness 工程**

---

## 🧭 What's ALForce

> **ALForce** 即 **A**BI + **L**evel + **FOR**tran + **C**pp + **E**quivalencer —— ABI 级的 Fortran→C++ 二进制等价转译器，同时它也是一个 Harness 工程。


| | 角色 | 作用说明 | 位置 |
|---|------|-----------|------|
| **① 核心转译器** | **产品** | **在汇编/链接层形成与原始 Fortran 二进制双向兼容**的 `C++`代码 | `src/` |
| **② 最小复现案例** | **测试即规格** | 以最小复现案例的形式持久化的开发需求;是 `src/` 的 TDD 开发基础,从真实外部工程的 EDD 流程中沉淀 | `tests/` |
| **③ Harness工程** | **开发/转换流程** | 开发本转译器所使用的harness工程;<br>同时对用户来说，也是安全增量转换目标 Fortran 项目的可控工具 | `scripts_v2/` |

> 除了早期的架构建设阶段，转译器本体 src/ 的真实开发主要由 **AI + agent 完全无人职守的非交互式TDD开发流程** 和 **Vibe Coding 式的交互式重构**组成。;
>
> 转译器的核心开发基于完全的封闭的TDD流程，该流程和任何真实Fortran项目代码是隔离的，唯一的需求来源是 tests/ 下的最小复现案例，这些案例一方面提供了开发驱动力，另一方面也给后续的迭代、修改、重构设置了行为护栏和质量保证。
>
> 而这些最小复现案例本身的唯一来源正是外部的真实大型 Fortran 项目，是由外层的PDD/EDD流程提炼而来。在增量转换尝试中把出现的问题由 AI + agent 自动提取成最小复现案例，交给TDD流程。
> 
> 针对具体语法的转译功能开发完全依赖最小复现案例体现出的语法，完全的无人职守，不依赖人工排期，人为参与的交互式的开发只局限在架构搭建和重构、规范制定（正确性规范可自保证，可读性/性能规范需人为限定）和个别疑难问题解决。
> 
> 而用户面对目标大型 Fortran 项目的安全增量转换流程，也正是由这套 Harness 工程提供。
>

## 🧱 ALForce 的三层：PDD / EDD / TDD

ALForce 不只是一个转译器,而是一条**由真实项目驱动、无需人工排期**的开发流水线,分三层:

| 层 | 官方叙事 | 在哪 |
|---|---------|------|
| **PDD** 项目驱动层 | 不断引入真实、成熟的 Fortran 项目,作为**原始语料与开发需求来源** | **`ALCorpora`**(本仓 submodule) |
| **EDD** 错误驱动层 | 从 Fortran 项目中识别 f2c 带来的**编译、运行错误**,提取为**最小复现案例** | 本仓 |
| **TDD** 测试驱动层 | 基于最小复现案例**自主驱动**转译器开发——**不靠人工排期,只对最小复现案例集负责** | 本仓 |

数据流: **真实 Fortran 项目** →(PDD 归一化)**构建协议 + 验证协议** → 交 EDD 在项目上
驱动转换、识别 f2c 引入的错误 → 提取成**最小复现案例**(`tests/`)→ TDD 用这些案例
**自主**驱动 `src/` 的开发与全量回归。

> PDD 住在一个独立仓库 `ALCorpora`(可归一化**任意**项目,不限 Fortran),以 submodule
> 形式吸收进本仓;EDD/TDD 是本仓的流程引擎(`scripts_v2/`)。

---

**🏆 当前的转译器本体，已在四个真实工业级 Fortran 项目上完成 100% 全量转换验证：**

| 🚀 项目 | Fortran 标准 | 📄 文件数 | 🔢 代码行数（仅 Fortran） | ✅ 正确性 | ⚡ 性能（对锚） | 🔗 链接 |
|:-------|:------------|----------:|------------------------:|:--------:|:-------------:|:-------|
| **NASTRAN-95** | `Fortran 77` | 1,850 | 284,013 | 132 项 PASS / 0 FAIL | 1.010（3.059s） | [nasa/NASTRAN-95](https://github.com/nasa/NASTRAN-95) |
| **MYSTRAN** | `Fortran 90/95` | 1,958 | 148,253 | 485 项 PASS / 0 FAIL | 1.007（48.614s） | [MYSTRAN/MYSTRAN](https://github.com/MYSTRAN/MYSTRAN) |
| **Reference-BLAS** | `Fortran 77` | 169 | 48,000 | 自校验 31.6 万项零误差 | ≈ 1.05 | [Reference-LAPACK/BLAS](https://github.com/Reference-LAPACK/lapack) |
| **Reference-LAPACK** | `Fortran 90/95` | 2,141 | 910,000 | 计划断言 215 项 PASS / 0 FAIL；自校验 544.4 万项零误差 | 1.009（117.541s） | [Reference-LAPACK](https://github.com/Reference-LAPACK/lapack) |

> ✅ 四项的 C++ 转换结果均已与原 Fortran 版在**同一算例集**上做输出一致性比对（位移、应力、应变等物理量）。
> ⚡「对锚」= 同机交替跑当前构建与 `all_pass` 锚定二进制（sha 与归档 `META` 核对一致）的三次比值；
> MYSTRAN 的锚区间与 current 区间不重叠，即真差异约 0.8%，在 1.2 门限之内。方法见 `docs/performance.md`。
> 规模为库源码行数（含注释空行，不含测试与三方子模块）。

> 📚 四个工程如何被**规范化 → 增量转换 → 验证**的完整闭环见下方「三层」与流程图。

---

## 🔄 三层如何咬合：一张闭环图

ALForce 不是"转译器 + 测试"，而是一条**自驱动的闭环**：真实项目进来，协议与状态表被生成，
逐文件增量替换、混合构建、对锚验证，失败则提炼成最小复现回灌给转译器，再全量回归。

![ALForce 三层闭环：PDD 建协议 → EDD 混合构建 → TDD 修转译器 → 全回归 → 回到 EDD](assets/corpus-pipeline.svg)

> 上图为 **SVG**（仓库内 `assets/corpus-pipeline.svg`）——**Markdown/GitHub 直接渲染**。
> 它由 **`assets/drawio_render.py`** 从可编辑源 `assets/corpus-pipeline.drawio` 生成：
> 用 drawio 自带的 viewer 在无头 Chromium 里渲染成矢量 PDF、再转 SVG（无需 draw.io
> 桌面版，无需联网）；改图后跑 `./assets/rebuild-diagrams.sh` 重新生成。
> （draw.io 的 `.drawio` 是 XML，**不能**被 Markdown 渲染；SVG 才能。）


> 各层内部的逐行细节见 `docs/kernel/`、`docs/engine/`、`docs/pdd/`；
> 完整流程图页 `docs/flows.md`；`test.py run` 的双线真值链见 `docs/testing.md`。

---

## 🤔 Why F2C

科学计算领域沉淀了数十年的 Fortran 遗留代码。这些代码是经过行业反复验证的数值算法资产，却难以融入现代工程生态——三方库、内存安全、测试工具链、静态分析、人才供给、团队建设都偏向 C++/现代语言。实际上，历史上数家头部CAE公司都曾尝试进行Fortran代码现代化的尝试，按目前结果来看可能进展都未能最后落地（当然可以想象这些公司的方案都是基于当时最新的软件工程技术和思路进行的重构级别的改写，并非单纯的Fortran转译）。

本项目的出发点是：**我们希望获得一种风险可控的增量式Fortran现代化方案**，它不能让过程式的Fortran语言自动改写成面向对象或是函数式编程，但至少再保证行为一致的前提下，通过切换更现代的语言获得生态上的收益。

---

## 🎯 Why ALForce

ALForce并不是历史上第一次类似的尝试，事实上，本项目的需求来源就是对fable的改造尝试和深度使用而来。这些已有工具中最出名的就是netlib的f2c项目，但经调研发现，由于该场景较为细分，市面上并不存在一个开箱即用的成熟的解决方案：

| 工具 | 输入 Fortran | 输出 | 二进制兼容 / 增量替换 / 文档 | 实现/定位 | 链接 |
|------|-------------|------|-----------------------------|-----------|------|
| **f2c**（netlib 经典） | Fortran 77 | C | ✅ 对象级 bit-level 兼容（沿用 f77 调用约定，但**依赖厂商 libF77/libI77**）；✖️ 无增量迁移；✅ man + [f2c.pdf](https://www.netlib.org/f2c/f2c.pdf) 技术报告 | 经典官方 F77→C 转译器 | [netlib/f2c](https://gitlab.aei.uni-hannover.de/netlib/netlib-f2c) |
| f2c（第三方工程化） | Fortran 77 | C | ✖️ / ✖️ / ✅ VS 构建教程 | 经典 f2c 的 VS/维护版镜像 | [albertony/f2c](https://github.com/albertony/f2c) |
| **fable** | Fortran（多方言） | C++ | ✖️（官方即非严格：LOGICAL→bool 1 字节 vs 4 字节）；✖️ 整段转换+手工优化；✅ 官网文档+[论文](https://dx.doi.org/10.1186/1751-0473-7-5) | 本项目前身深度使用过的 F→C++ 参考 | [cci.lbl.gov/fable](https://cci.lbl.gov/fable/) |
| **Beliavsky / Fortran-to-C** | 现代自由格式 Fortran | C | ✖️（--run-both 各自编译比对，非链接互调）；✖️ 仅转译器自扩覆盖；✅ README 即完整说明 | Python 源码级子集转译器 `xf2c.py`，非全量编译器 | [Fortran-to-C](https://github.com/Beliavsky/Fortran-to-C) |
| **Fortransformers** | Fortran 90 | C++ | ✖️ / ✖️ / ⚠️ 构建步骤 + C++Now talk | 基于 f2c + Blitz++；需 VS2015+，Boost 许可且**禁商用** | [Fortransformers](https://github.com/tobias-loew/Fortransformers) |
| **ALForce** | F77/F90（固定+自由格式） | C++ | ✅ **ABI 级二进制双向兼容**（自带运行时，不依赖厂商 lib）；✅ **逐文件增量替换、与未转换 Fortran 混编**；✅ 本文档 | 本项目 | — |


在使用过程中，已有工具主要体现出两类局限：
- 转换前的 Fortran 代码和转换后的 Cpp 代码必须是一个自包含的结构，属于"All or Nothing"式的迁移，不支持中间状态，不支持增量式迁移。对于少数文件的小项目尚且可行，对于几十万或几百万行的工业软件不具备可操作性
- 这类工具往往针对某个 Fortran 标准，例如F77或F90，但现实中的还在使用的 Fortran 这类远古代码往往经历了几十年的迭代，往往各类Fortran标准混用，事实上，gfortran/ifort 编译器也确实支持多种标准，另外 Fortran 还具有一些标准外的扩展语法（例如Cray pointer），这使得单个工具无法完整转换项目，而不同工具间基础设施又不能兼容。


> 🎯 **这个现状（需求）从一开始就决定了本项目死磕的两个重点：**
>
> ### 重点一 · 🔗 Fortran 与 C++ 的**二进制双向兼容**
>
> 转译出的 `Cpp` 与原始 `Fortran` 必须在二进制层面**双向可互调、可共存**，这意味着：
>
> - `caller` 与 `callee` 都可能是 `cpp` 版本 **和/或** `fortran` 版本
> - `module` 的生产者 / 消费者都可能是 `cpp` 版本 **和/或** `fortran` 版本
> - 全局 `common` 数据块的定义者 / 使用者都可能是 `cpp` 版本 **和/或** `fortran` 版本，必须指向同一块内存，并且不能有同名多重定义
> - 备用返回(Alternative return)函数必须正确的返回到`caller`对应的错误处理分支上
> - ……等等
>
> ### 重点二 · 🧩 尽可能覆盖 `F77 / F90 / F95 / F03`
>
> 这是对**重点一**的补充：即使本项目无法完全覆盖某段语法，也因已满足二进制双向兼容，
> 可以**安全地通过 fallback 机制回落到原始 `Fortran` 版本**，继续参与混合编译而不错一处。


### 为什么双向 ABI 兼容如此重要

现有工具大多只做"语法层面的翻译"——把 Fortran 源码转成等价的 C/C++ 文本，但转换结果与原始 Fortran 在二进制层面互不相认：Fortran 与 C++ 两边的目标文件无法互相链接，无法共享全局内存。这意味着用户一旦开始转换，就**必须一次性全部转换完**，任意的转换失败就陷入"半 Fortran 半 C++ 却无法互通"的死局。

**ALForce 最重要的特性，就是 Fortran/C++ 的双向 ABI 兼容。** 由此带来三个直接好处：

#### 好处 1：增量替换，大幅降低迁移风险

因为两边在二进制层面可以互相调用、共享内存，用户可以在**任意粒度**上替换：一次只转换一个文件、一个模块、甚至一个子程序，转换后立刻与其余 Fortran 代码混编、跑基准验证。风险被限制在"当前这一个文件"的范围内，任何行为偏差都能立刻定位、回退或修复——而不是把整个项目的风险一次性押在一次大迁移上。

#### 好处 2：转换失败也能 fallback 到"次好结果"——混合版本

ALForce 不可能覆盖全部 Fortran 语法。但当某个文件转换失败时，你**不会**被卡死：

- 该文件**保持 Fortran 原样**，其余文件继续转成 C++；
- 因为双向 ABI 兼容，这个"混合版本"（部分 C++ + 部分 Fortran）**依然可以正常编译、链接、运行**；
- 这是一个完整可用的中间成果——你已经拿下了"最容易转的那部分"，剩下难啃的骨头可以在后续版本逐步消化。

对大型遗留项目来说，"总能交付一个可用的混合版本"本身就是巨大的价值——没有任何其他工具能提供这条退路。

#### 好处 3：ABI 兼容复刻"原始意图"，同时保证正确性

Fortran 是面向科学计算的历史遗留语言，包容了大量在现代语言看来**匪夷所思**的特性：

- **形参/实参数量不匹配**：调用方传 4 个参数，被调子程序只声明 2 个；反之亦然（多余实参被忽略或透传）
- **类型不匹配**：实参是 `INTEGER`，形参声明为 `REAL`，程序照样跑（ifort 下尤甚）
- **IMPLICIT 隐含类型**：不写 `IMPLICIT NONE` 时，变量类型由名字首字母决定
- **COMMON / EQUIVALENCE 共享内存**：多个过程通过同一块内存"悄悄"共享全局状态
- **CHARACTER 隐藏长度参数**：字符串长度随调用约定作为隐藏参数传递
- **ENTRY 多入口**：一个子程序可以声明多个入口点，调用任意入口都从该处开始执行
- **函数名带空格**：固定格式下空格不参与语义，`SUBROUTINE A8 2 INT` 与 `A82INT` 是同一个名字
- **备用返回（Alternative Return，`RETURN 1`）**：`CALL sub(*10, *20)` 由调用方传入语句标签，被调方通过 `RETURN n` 选择跳转到第 n 个标签
- **Cray 指针、算术 IF / GOTO 跳转、SAVE 静态变量**……

这些特性违反了现代语言的类型系统与调用约定，但**它们就是原始程序的真实语义**。一个只做语法翻译的转换器，要么拒绝这些写法（覆盖率断崖），要么用"看起来差不多"的方式翻译——结果数值行为与原始程序不一致，产生难以排查的 bug。

ALForce 的双向 ABI 兼容在**二进制层面逐项复刻这些原始意图**：参数怎么传、符号叫什么、内存怎么排，都和 Fortran 编译器一致。转换后的 C++ 与原始 Fortran 行为逐字节一致，正确性由 ABI 设计保证，而不是靠"语义近似"碰运气。

---

## ⚙️ ① 核心转译器(产品,`src/`)

### ✨ 主要功能

- **🔗 ABI 级二进制兼容** — 生成的 C++ 与原始 Fortran 在调用约定层面完全兼容，支持跨语言直接互调
- **📦 增量迁移** — 可按文件/目录逐个转换，无需"All or nothing"的迁移
- **📐 固定/自由格式** — 同时支持 F77 固定格式与 F90 自由格式源码
- **🔧 当前目标是gfortran/ifort** — 支持一些特定行为和扩展语法（实参不匹配、Cray 指针等非标准写法）
- **🧪 丰富测试集** — 1000+ 最小化测试用例覆盖常见 Fortran 语法特性
- **⚡ 增量式流水线** — 7 步转换流水线，支持任意步骤断点续跑与步骤控制

### 🛠️ 双向兼容目标下的关键技术方案

#### 1. 名称修饰（Name Mangling）

Fortran 编译器在链接层会按约定改写过程符号名，且不同编译器规则不同：

| 场景 | gfortran | ifort (Linux) |
|------|----------|---------------|
| 普通过程 `foo` | `foo_`（小写 + 下划线） | `foo_` |
| module `bar` 中的过程 `foo` | `__bar_MOD_foo` | `bar_mp_foo_` |

ALForce 通过 `src/runtime/abi_mangle.h` 中的 `F2C_ABI_PROC(name)` / `F2C_ABI_MODULE(mod, name)` 宏，按目标编译器（`-DF2C_ABI_GFORTRAN` / `-DF2C_ABI_IFORT`）生成对应的链接符号，使 C++ 目标文件与 Fortran 目标文件能够互相链接。

#### 2. 形参处理：`void*` 擦除类型 + 函数开头恢复类型

Fortran 按地址传参且类型约束松散。ALForce 将所有形参统一声明为 `void*`（类型擦除），在函数开头用 `static_cast` 恢复为实际类型：

```cpp
extern "C" void my_sub_(void* a_ptr, void* b_ptr) {
    auto& a = *static_cast<f2c_real*>(a_ptr);      // 恢复类型
    auto& b = *static_cast<f2c_integer*>(b_ptr);   // 恢复类型
    // 过程体
}
```

`void*` 把类型检查推迟到运行时，从 ABI 层面复刻了 Fortran 的弱类型容忍度（如实参 INTEGER、形参 REAL 也能正常调用）。

**CHARACTER 形参自动附加隐藏长度参数**：按 Fortran ABI，`CHARACTER` 实参会在可见形参之后追加一个隐藏的整型长度参数（`CHARACTER*(*)` 与定长 `CHARACTER(n)`、字符数组均如此）。ALForce 在生成的签名中自动保留 `_f2c_len_<name>` 槽位，并在调用点自动补传长度——两侧规则由单一权威实现（`src/abi/calling.py`）保证不漂移。

#### 3. MODULE 名称修饰与分层机制

module 内声明的过程与变量使用 `F2C_ABI_MODULE(mod, name)` 宏生成 Fortran 修饰符号（`__mod_MOD_foo` 或 `mod_mp_foo_`）。module 变量、跨文件 `USE` 导入的变量与数组，一律通过修饰符号引用；同一 module 的变量按定义所在单元（而非使用单元）发出符号，保证"谁定义、谁出声"的分层一致，避免多文件链接时的符号冲突或重复定义。

#### 4. COMMON 块共享内存

COMMON 块生成共享的字符缓冲区，各文件通过 `reinterpret_cast` 按偏移访问成员：

```cpp
// common_blocks.h
extern char _f2c_common_foo_[16];

// 生成代码内部
auto& x = *reinterpret_cast<f2c_real*>(_f2c_common_foo_ + 0);
auto& y = *reinterpret_cast<f2c_integer*>(_f2c_common_foo_ + 4);
```

COMMON / EQUIVALENCE 的成员顺序、偏移、对齐与列主序数组索引都按字节级映射到 C++，保证 Fortran 与 C++ 两侧读写的是**同一块内存**——这是增量替换能成立的地基。

---

## 📋 快速开始

### 环境要求

- **Python** 3.8+
- **C++ 编译器**：g++ 8+（用于编译生成的 C++）
- **Fortran 编译器**：gfortran 或 ifort（用于验证测试）
- **CMake** 3.14+

### 基本用法

> **Python 解释器**：优先用 `pypy3`（更快）。若没有 `pypy3`，换成 `python3` 或 `python`。

```bash
# 转换单个 Fortran 文件
pypy3 scripts_v2/run_pipeline.py path/to/source.f

# 转换整个目录
pypy3 scripts_v2/run_pipeline.py src/fortran/

# 步骤控制 —— 只解析，不生成
pypy3 scripts_v2/run_pipeline.py src/ --to-step parse

# 从指定步骤续跑
pypy3 scripts_v2/run_pipeline.py --from-step analyze

# 指定生成的 C++ 的整数/实数宽度
pypy3 scripts_v2/run_pipeline.py src/ --int8 --real8

# 查看流水线状态
python3 scripts_v2/run_pipeline.py --status
```

### 运行测试

```bash
# 跑全部测试（默认：gfortran + ifort × i4 + i8）
python3 scripts_v2/test.py run

# 跑指定测试
python3 scripts_v2/test.py run add_reals array_ops

# 按名字子串过滤
python3 scripts_v2/test.py run --filter common

# 并行构建
python3 scripts_v2/test.py run -j 16

# 指定编译器：
python3 scripts_v2/test.py run --fc ifort
python3 scripts_v2/test.py run --fc gfortran

# 指定整数宽度：
python3 scripts_v2/test.py run -i 8

# 列出测试 / 汇总已保存结果：
python3 scripts_v2/test.py list
python3 scripts_v2/test.py report

# 跑全部配置并更新 todo_v2.yml
python3 scripts_v2/test.py update
```

---

## 🤖 ② Harness 工程(让"AI 写编译器"成为可能,`tests/` + `scripts_v2/`)

核心转译器 `src/` 是**产品**。但它不是手写出来的——整个项目的开发、修复与
验证由 **DeepSeek 模型 + 各种 Agent 工作流**驱动完成。要让 AI 安全地改一个
编译器，必须有配套工程把"错误驱动闭环、铁律、可验证性"固化成流程。这套
工程就是 `tests/` + `scripts_v2/` 共同构成的 **Harness 工程**。

### 🔄 开发流程（LLM 驱动）

- **EDD 三层流水线**（错误驱动开发）：外层 `edd-loop` 在真实项目上逐文件替换并验证 → `f2c-error-to-test` 把失败模式隔离成最小测试用例 → 内层 `alforce-tdd` 通过 DeepSeek 驱动的 Agent 修复 `src/` 并跑全量回归。
- **多 Agent 分工**：编码 Agent 负责修复，评审 Agent 负责逐条代码审查（硬编码、跨层违例、静默吞异常等），各有专属 Skill 定义其职责边界。
- **铁律约束**：每个 `src/` 修改必须由已提交的最小失败测试驱动，修复必须落在语义权威层而非代理层，全量回归必须 0 FAIL / 0 DIFF。

### 💎 Harness 工程的核心价值

- **错误驱动闭环**：真实项目跑出错误 → 隔离成最小测试 → Agent 修复 → 全量回归，每一步都有可复现的证据
- **铁律编码进流程**：提交按层分离、禁止手改生成代码、禁止硬编码特例……这些约束不是文档建议，而是被脚本强制执行的关卡（git guard）
- **可验证性**：任何一次 `src/` 修改都必须以"0 FAIL / 0 DIFF 的全量回归"作为通关凭证

### 🗂️ 项目结构：转换器 + Harness 工程

仓库由三大组成部分构成，职责泾渭分明：

| 部分 | 角色 | 定位 |
|------|------|------|
| `src/` | 转换器本体 | 产品（完全由 Vibe Coding 生成） |
| `tests/` | 最小复现案例集 | Harness 工程 |
| `scripts_v2/` | EDD / TDD 流程引擎 | Harness 工程 |

#### `src/` — 转换器本体

真正的编译器核心：从 Fortran 源码到 C++ 的完整转换管线，采用标准 LLVM 风格 Pass 架构：

```
Fortran .f → Lex → Parse → AST → [分析 Pass → 降级 Pass → 发射 Pass] → C++ .cpp/.h
```

| 目录 | 职责 |
|------|------|
| `src/lexer` / `src/parser` | 固定格式 (.f) 与自由格式 (.f90) 的词法 / 语法解析 |
| `src/hir` | 带类型的中间表示（HIR） |
| `src/passes` | 分析 / 降级 Pass 流水线（每个 Pass 一个文件） |
| `src/lowering` | HIR → CppIR 逐节点降级（表达式、语句、调用、I/O、COMMON、EQUIVALENCE、ENTRY） |
| `src/cpp_ir` | C++ 中间表示（CppIR）节点、类型、发射器 |
| `src/abi` | ABI 适配层（调用约定、名称修饰、类型映射） |
| `src/runtime` | 头文件式 C++ 运行时库（20+ 头文件，含 Eigen3） |

> 这一层完全由 **Vibe Coding**（AI 对话式编程）生成——从 Pass 架构到降级逻辑，每一行都由 DeepSeek + Agent 在 EDD/TDD 循环中产出并验证。

#### `tests/` — 最小复现案例集

1000+ 个最小化测试用例，是转换器语义的"真值锚点"：

- 单文件用例 `tests/e2e_single/`、多文件用例 `tests/e2e_multi/`
- 每个用例三目标验证：Fortran 编译运行 → alforce 转换 → C++ 编译运行 → 输出逐字符 diff
- `gap_*.f` 是曾经令转换器失败的"间隙案例"，修复后永久保留防回归
- `blacklist.json` 记录已知不支持模式（用户掌控，转换器不得触碰）

#### `scripts_v2/` — EDD / TDD 流程引擎

驱动 AI 开发流程的脚本与模块化流程引擎：

| 入口 | 流程 | 职责 |
|------|------|------|
| `run_pipeline.py` | 转换 | 7 步转换流水线，可断点续跑 |
| `test.py` | 回归 | 全量 / 过滤 / 编译器选择测试运行器 |
| `tdd_loop.py` | **tdd** | 内层：挑失败用例 → Agent 修复 `src/` → 全量回归 |
| `edd_loop.py` | **edd** | 外层：真实项目逐文件增量替换 + 验证 |
| `find_bad_apples.py` | **bisect** | 二分定位批量失败 stem |
| `full_cpp_sweep.py` | **sweep** | 全 C++ 构建排查 |

流程引擎采用"模块表 + 流程 = 模块组合"架构：每个动作/检查是注册的原子模块，流程就是模块的有序组合，新增流程只需增删/重排模块。

---

## 🏗️ 流水线阶段

`discover → survey → preproc → parse → fallback → analyze → transform → generate → package`

transform 阶段运行 `src/passes/pipeline_def.py` 定义的规范 Pass 流水线（`Fortran AST → HIR → CppIR → C++ 文本`）。

---

## 📦 运行时库

生成的 C++ 依赖一组轻量的头文件式运行时：

| 头文件 | 用途 |
|--------|------|
| `common.h` | 类型别名（`f2c_integer`、`f2c_real` 等）、平台导出宏 |
| `fortran_string.h` | 定长 Fortran 字符串 `f2c_string<N>`、空格填充、1 基切片 |
| `intrinsics.h` | 内建函数封装：SIGN、DIM、MOD、MODULO、NINT、AINT 等 |
| `array.h` | 多维数组、列主序存储、1 基索引 |
| `array_intrinsics.h` | 数组内建：SIZE、SHAPE、LBOUND、UBOUND 等 |
| `common_manager.h` | COMMON 块内存管理 |
| `unit_manager.h` | I/O 逻辑单元号管理 |
| `write.h` / `stop.h` | WRITE / STOP 语句实现 |

---

## 🧪 测试策略

测试框架采用**双编译比对**策略验证 ABI 兼容：

1. **Fortran 侧**：编译原始 `.f` → 运行 → 捕获 stdout
2. **C++ 侧**：ALForce 转换 → g++ 编译 → 运行 → 捕获 stdout
3. **比对**：两侧输出必须**逐字符**一致

Fortran 侧输出缓存在 `tests/cache/`（由 git 管理）。v2 runner 把结构化结果写入 `tests/cache/results/`，并可用 `python3 scripts_v2/test.py update` 重新生成 `todo_v2.yml`。

### 测试命名

测试是 `tests/e2e_single/` 下的单个 `.f`/`.f90` 文件。多文件测试是带自己的 `CMakeLists.txt` 与 `f2c_convert.txt` 的子目录。每个测试必须产生 stdout 输出（PRINT/WRITE）。

### 黑名单机制

`tests/blacklist.json` 按编译器对已知失败分类：

- `gfortran` / `ifort` — 编译器无法编译该源码
- `convert` — 流水线转换失败
- `build` — C++ 编译失败
- `diff` — 输出不一致

---

## 📖 文档

开发手册在 [`docs/`](docs/README.md)——它是自足的（旧的 `docs/spec/` 那套已并入其中）。建议阅读顺序：

1. [项目总览](docs/00-overview.md)
2. [上手](docs/01-getting-started.md)
3. [IR 与符号表 / 类型系统](docs/kernel/symbols-and-types.md)
4. [技术架构](docs/architecture/README.md)
5. [ABI 等价](docs/kernel/abi.md)
6. [语法覆盖索引](docs/syntax/index.md)
7. [脚本 / CLI 参考](docs/reference/scripts.md)

修复文档按 `NN-<kebab-case-slug>.md` 命名，含以下章节：问题描述（中文）、修复方案、改动文件、测试结果。

---

## 📄 License

MIT License — 详见 [LICENSE](LICENSE)。
