# ALForce — 竞品调研报告

> **背景**：ALForce（Fortran→C++ 转译器）在 README `Why ALForce` 中有一张竞品对比表。
> 本文把对该表所列工具的一份**逐仓库核实**的调研整理落盘，给出结论、原文证据与来源链接，
> 供后续维护 README 对比表或对外介绍时引用。
>
> **调研范围**：netlib f2c、albertony/f2c、fable（cctbx/LBNL）、Beliavsky/Fortran-to-C、
> Fortransformers。
>
> **调研角度**：每个工具是否在文档中提及——(1) ABI / 二进制兼容 / 与未转换代码互链；
> (2) 增量式迁移 / 逐文件替换；以及 (3) 教程 / 手册。

---

## 1. 结论速览

**没有任何一款现有工具**把"ABI 级二进制双向兼容"或"逐文件增量替换、与未转换 Fortran 混编"
作为明确、可用的产品能力加以支持。逐工具差异如下：

| 工具 | 对象级兼容 / ABI | 增量式迁移 | 教程 / 手册 |
|------|-----------------|-----------|------------|
| **netlib f2c** | ✅ 有（"bit-level compatibility"、"same calling conventions as f77"，可对象级混链）——但依赖 f77 的 libF77/libI77 | ❌ 无增量迁移术语（仅对象级共存 + 逐文件 `-P` 原型校验） | ✅ 完整 man + 长篇技术报告（§4=事实上的 quickstart） |
| **albertony/f2c** | ❌ 无（纯 netlib 镜像） | ❌ 无 | ✅ VS 构建教程 |
| **fable**（cctbx） | ❌ 官方即自曝非严格（LOGICAL→bool 1 vs 4 字节）；且把混链视为要消灭的痛点 | ❌ 整段转换 + 手工优化（--top-procedure 抽取子集 ≠ 混链增量） | ✅ 官网 user guide + 论文 |
| **Beliavsky / Fortran-to-C** | ❌ 无（--run-both 各自编译比对 stdout，非链接互调） | ❌ 无（"incremental"仅指转译器自扩覆盖率） | ✅ README 即完整说明 |
| **Fortransformers** | ❌ 无 | ❌ 无 | ⚠️ 构建步骤 + C++Now 2018 talk |

> **一句话总纲**：唯一带"对象级兼容"主张的是 **netlib f2c**，但它 (a) 依赖 f77/libF77 **外部厂商
> 运行库**、(b) 用 "bit-level compatibility / calling conventions" 而非现代 "ABI" 框架、
> (c) 完全没有"大工程逐文件替换、其余保持 Fortran"的增量式迁移方法论。
> 没有任何工具同时提供：对象级二进制兼容 + 自带运行时（不依赖厂商 lib）+ 现代语言封装 +
> 逐文件增量迁移方法论 + 商用可用 —— 这正是 ALForce 的差异化空间。

---

## 2. netlib f2c（Fortran 77 → C）

- **主页 / 文档**：<https://netlib.sandia.gov/f2c/> · <https://www.netlib.org/f2c/f2c.pdf>
- **代码镜像**：<https://gitlab.aei.uni-hannover.de/netlib/netlib-f2c>
- **man page**：<https://netlib.sandia.gov/f2c/f2c.1> · 渲染版 <https://manpages.org/f2c/1>

### 2.1 ABI / 二进制兼容

**有明确论述，但原文不用 "ABI" 一词**，而用 "calling conventions"、"bit-level compatibility"、
"mix C and Fortran"：

- man page DESCRIPTION 末尾：
  > "The resulting C invokes the support routines of f77; object code should be loaded by f77
  > or with ld(1) or cc(1) options -lF77 -lI77 -lm. Calling conventions are those of f77."
- 技术报告 [f2c.pdf](https://www.netlib.org/f2c/f2c.pdf)（CS TR No.149）§1：
  > "we sought bit-level compatibility between objects compiled from the C produced by f2c and
  > objects produced by our local f77 compiler … whether some of its modules had been compiled
  > by f2c or all had been compiled by f77 … f2c should follow the same calling conventions as
  > f77 and should use f77's support libraries, libF77 and libI77."
- 摘要：**"F2c lets one portably mix C and Fortran…"**
- §6（反证，说明正常情况可混链）："one cannot safely mix objects compiled from the C produced
  by f2c with objects compiled by the vendor's Fortran compiler …"（当厂商擅自改了 lib 约定时）。

**关键限制**：f2c 的对象级兼容**依赖 f77 的 libF77/libI77 运行库**——生成对象须用
`-lf2c -lm` 链接；它不是自带运行时的独立方案。

### 2.2 增量式 / 部分迁移

"incremental / partial / 逐步迁移"作为**工作流【未提及】**。存在对象级部分转换与逐文件处理的事实：

- 模块级共存（§1）："whether some of its modules had been compiled by f2c or all had been
  compiled by f77"（同一程序里部分模块用 f2c、其余用 f77，是报告设想场景）。
- 逐过程拆分（§6）："splitting the Fortran source into one file per procedure, e.g., with the
  fsplit(1) command, and converting each procedure separately."
- 逐文件独立 + 跨文件校验（§7）：多个文件各自独立处理，`-P` 为每个 `.f/.F` 生成 `.P` 原型，
  再让 f2c 读所有 `.P` 做跨文件 calling sequence / COMMON 长度一致性检查。

**没有**"把大型工程逐文件替换、其余 Fortran 继续共存并混链"式的增量迁移教程——f2c 的角度是
"转出对象与 f77 对象因同调用约定可在链接层共处 + 每文件独立转换 + 用原型做跨文件检查"。

### 2.3 教程 / 手册

无独立 tutorial / getting-started 页。文档 = 完整 man page + 官网长篇技术报告（即用户手册，
man page 是它的附录 B）：

- **重点手册** [f2c.pdf](https://www.netlib.org/f2c/f2c.pdf)：
  - §2 INTERLANGUAGE CONVENTIONS（调用约定/命名章，等同 ABI 章）
  - §4 Example invocations（事实上的 quickstart：`f2c *.f` → `cc -o myprog *.c -lf2c -lm`；
    `cat *.f | f2c -A -R >mystuff.c`；DOT 示例转出 C 头部注明 "You must link the resulting
    object file with the libraries: -lf2c -lm (in that order)"）
  - §5 翻译细节 · §6 可移植性/链接 · §7 原型 · Appendix A 厂商清单 · Appendix B = 完整 man page

---

## 3. albertony/f2c（netlib f2c 的 VS 镜像）

- **仓库**：<https://github.com/albertony/f2c> · 相关 <https://github.com/albertony/libf2c>

仓库性质 = **netlib 官方 f2c 源码的 Visual Studio 工程镜像**。README 自述：

> "The contribution of this repository is the Visual Studio project, the source code is the
> original f2c source code available at netlib.org - with some very small necessary fixes"

- **ABI / 互链**：❌ 通篇无 "ABI"、"binary compatibility"、"calling convention" 论述。唯一相关
  表述是把运行时库另指给 libf2c 项目（给转换后 C 代码的运行时静态库，**不涉及** Fortran↔C 互链）。
- **增量迁移**：❌ 完全未提及。
- **教程**：✅ 有详细 VS 构建教程（Building 段 + "How the Visual Studio project was created"
  10 步重建）。对上游引用 changes / netlib README。
- **结论**：对"A→B 二进制兼容 / 增量替换"无新增论述，纯 Windows 上构建官方 f2c 的工程镜像。

---

## 4. fable（Fortran → C++，cctbx / LBNL 子项目）

- **官方主页**：<https://cci.lbl.gov/fable/>
- **官方仓库**：<https://github.com/cctbx/cctbx_project/tree/master/fable>
- **论文（开放获取）**：R. Grosse-Kunstleve et al., *Automatic Fortran to C++ conversion with
  FABLE*, Source Code for Biology and Medicine 7:5 (2012), <https://dx.doi.org/10.1186/1751-0473-7-5>

### 4.1 身份与定位（重要更正）

- 作者是 **Ralf W. Grosse-Kunstleve**（Lawrence Berkeley National Laboratory / cctbx / PHENIX
  结构生物学项目），共同作者 T. Terwilliger、N. Sauter、P. Adams。**不是** Mike C. Fletcher。
- 名字由来：FABLE = "Fortran ABLEitung"（德语，意为"导数 / 分叉"），与 F# 的 Fable 编译器无关。
- 输入以**固定格式 F77**为主（含为转换 LAPACK 所需的少量 F90）；输出为**可读、可继续开发**的 C++。
- **活跃度**：近乎停更的学术项目——官方页末尾 "Generated on: 2012-06-19"；仅支持 **Python 2.x**
  （">= 2.3 and < 3"）；代码静态保留在仍活跃的 cctbx_project 仓库，但 fable 本身未见持续演进。

### 4.2 ABI / 二进制兼容 / 与未转换 Fortran 混链

**未系统提及** "ABI / binary compatibility / 调用约定"；对"混链"的态度**恰恰相反**——作者把
混链视为要消灭的痛点：

> "In our experience the mix of Fortran and C++ was the root cause of numerous portability
> issues for developers and users." … "The many difficulties of working with a mixed-language
> Fortran/C++ system motivated us to develop a tool for the automatic conversion."

最接近 ABI 的内容只在"调用外部库"语境下被提示：
- 官方页："fable assumes that the Fortran INTEGER type is a C++ int, REAL is a C++ float, and
  DOUBLE PRECISION is a C++ double. On most current computing platforms, the sizes of the
  Fortran types should be identical to the sizes of the corresponding C++ types."
- 论文补充：**"This small asymmetry has to be kept in mind when calling external libraries from
  FABLE-generated C++."**（指 LOGICAL→bool：Fortran LOGICAL 常占 4 字节、bool 常 1 字节。）
- 论文另称 COMPLEX/CHARACTER 映射后内存布局与 Fortran 一致。

**结构上不支持**与未转 Fortran 在二进制层共享 COMMON / 互相调用：设计把所有全局量（COMMON /
SAVE / I/O 单元）收进单个 `cmn` C++ 结构体（"so that the converted C++ code does not have any
global variables"）——这是**封装隔离**，会改变全局内存布局，不是保留布局的二进制互链。

### 4.3 增量 / 部分 / 逐步迁移

**有"迭代"与"抽取子集"，但不同于 ALForce 的"逐文件替换、其余保持 Fortran 并混链"**：

- 论文："our second major decision was to design FABLE as a tool to be applied iteratively"，
  工作流是 "convert-build-test cycles"，官方页建议循环：改 Fortran → 跑 fable → 必要时继续改
  Fortran 源以得到更干净的 C++，直到 C++ 可编译链接通过测试，然后
  "it is possible to leave the Fortran source behind and continue with development of the C++
  code"（**整段换掉**，不是保留部分 Fortran）。
- 部分转换的机制是"按顶层过程及其依赖抽取子集、生成独立自包含 C++"，而非混链：官方页
  "`--top-procedure` option … extract only the specified SUBROUTINE or FUNCTION and all its
  dependencies; unused procedures are not converted"。产物例：lapack_fem/selected.hpp（把部分
  LAPACK 抽成带自己 namespace 的 C++ 头，供 C++ 侧调用）。
- 未转 / 缺失的外部子程序走 **stub 机制**，转换后需**手动**把 stub 体替换成对外部函数的调用。

**结论**：fable 的"增量"= 迭代重转 + 抽取顶层过程子集做自包含转换，**不是** ALForce/NASTRAN
那种"一个文件一个文件替换、其余保留 Fortran、由 edd loop 逐个把 .f 换成 .cpp 混合编译并
benchmark 验证"的模型——文档未描述这种逐文件混合链接迁移。

### 4.4 教程 / 指引

无独立新式 tutorial，官方主页即完备 user guide，论文为主要文档：
- 官方页含：安装/运行（Download-Install-Run）、`fable.cout --example` 自测、转换命令示例
  （`fable.cout main.f input.f calcs.f output.f --namespace=calcs > calcs.cpp`）、`--run`/`--compile`、
  示例文件（sf.f→sf.cpp、lapack_fem/selected.hpp 等）、类型映射清单、推荐转换工作流、fem/fable
  完备度说明。
- 论文开放获取：<https://europepmc.org/articles/PMC3448510> · Springer
  <https://link.springer.com/article/10.1186/1751-0473-7-5> · PubMed
  <https://pubmed.ncbi.nlm.nih.gov/22640868/>
- 论文报告的实际工程应用：SOLVE、LAPACK 3.2.1 子集、MOSFLM、PHENIX；性能对比（C++ 一般比
  Fortran 慢 30–55%，数学库密集型差距小）。

---

## 5. Beliavsky / Fortran-to-C（`xf2c.py`）

- **仓库**：<https://github.com/Beliavsky/Fortran-to-C> · 示例库
  <https://github.com/Beliavsky/Fortran-to-C-Examples>

- **定位**：Python 源码级**子集转译器**，面向**现代自由格式 Fortran** → **可读 C**（供 gcc/
  clang 编译）。README 自述 "not positioned as a full Fortran compiler"、"growing coverage
  incrementally from real Fortran codes"。
- **ABI / 互链**：❌ README 无 ABI/二进制互链论述。它是 `--run-both` **各自编译、分别运行后
  逐字符比对 stdout**，**不是**把转出的 C 与未转 Fortran 链接互调。
- **增量迁移**：⚠️ 它的"incremental"仅指**转译器自身按需扩展覆盖率**（"growing coverage
  incrementally"），**不是**把目标项目逐文件替换成 C 与 Fortran 混编。
- **教程**：✅ README 即完整使用说明（命令、选项、批量、示例、Known Limitations）。

---

## 6. Fortransformers（Fortran 90 → C++）

- **仓库**：<https://github.com/tobias-loew/Fortransformers>

- **定位**：基于 **f2c + Blitz++** 改写的 F90→C++ 翻译工具；需 Visual Studio 2015+。
- **许可**：Boost Software License 1.0，但**明确禁止**以/作为商业 F→C/C++ 转译工具或服务
  使用、分发、销售。
- **ABI / 增量**：❌ README 无 ABI、无增量迁移论述。
- **教程**：⚠️ 有构建/运行步骤；另有 C++Now 2018 talk
  <https://www.youtube.com/watch?v=9jGPe1S17R0>。

---

## 7. 对 ALForce 定位的含义

结合上述调研，ALForce 的差异化主张成立：

1. **ABI 级二进制双向兼容、自带运行时**：竞品中只有 f2c 谈对象级 bit-level 兼容，但它依赖
   f77/libF77/libI77 厂商运行库；fable 反而自曝 LOGICAL→bool 尺寸不对称、并把混链视为要消灭的
   痛点。没有工具以"自带头文件运行时 + 现代 C++ 封装 + 与未转换 Fortran 双向互调"为卖点。
2. **逐文件增量替换、与未转换 Fortran 混编**：竞品要么整段转换（fable）、要么不提供迁移方法论
   （f2c、Beliavsky、Fortransformers）。ALForce/EDD 的"一个文件一个文件替换、其余保持 Fortran、
   混合编译 + benchmark 验证"是可交付的增量迁移路径。
3. **商用可用 + 现代维护**：Fortransformers 禁商用；fable 停更于 ~2012 / Python 2；ALForce 为
   现代 Python + 活跃维护。

---

*本报告基于各工具官方文档 / 主页 / 技术报告 / 论文的一次性核实整理；引文可在上述链接处复核。*
