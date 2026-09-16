# fix_log — LAPACK all-cpp 构建问题修复记录

目标：反复执行
`python3 scripts_v2/find_bad_apples.py --all-cpp --mode release -c f2c_lapack.json`，
直到不再产生构建问题。每次修改 `src/` 后以 `./regression_test.sh` 作为门禁。

流程固定：**先红测试 → 修根因 → 跑门禁 → 记录**。

术语约定：**根因**指"哪一处逻辑错了"；**症状**指"编译器报了什么"。
两者数量通常不相等，本文件按根因组织。

---

## R1 — PARAMETER 常量表达式无法折叠（`'tbig' was not declared`）

**症状**：`snrm2.cpp:51: error: 'tbig' was not declared in this scope`，
以及 `safmin/safmax/tsml/ssml/sbig` 等一批同名错误，横跨半个 BLAS。

**根因**：`src/param_expr.py` 的 `_resolve_binary` 用"渲染出来的文本"当作
"值"来算数（`int(lv)`）。只要某个操作数渲染成一次**函数调用**
（`f2c::model_minexponent(0.)`），它下面的每个运算符都返回 `None`，整个
初始化式渲染为空，`param_collect_pass` 丢弃空初始化式的条目 —— 声明随之消失。
BLAS 的 Blue 缩放常数（`tsml/tbig/ssml/sbig/safmin/safmax`）与 LAPACK 的
`la_constants` 全是这个形状。`snrm2` 能"编译到第 51 行"只是因为
`zero/one/maxn` 恰好是纯字面量。

顺带一个**静默错误**：把 `MODEL` 查询留给运行时调用，会按**实参的 C++ 类型**
回答。`0._wp` 渲染成 double 字面量 `0.`，于是 `f2c::model_minexponent(0.)`
答 -1021，而单精度常数要的是 -125 —— 值错了但能编译。

**修复**：给折叠补一条与"渲染"分离的**取值通道**（`_value_of`），用 Python
的任意精度整数/IEEE double 精确求值；`_resolve_binary` / `_resolve_unary`
渲染这个值。`MODEL` 查询按**实参类型**取值（`_MODEL_BY_TYPE`），而不是发
运行时调用。只折叠"值完全由实参值决定"的内建函数；KIND 选择子不取值
（`REAL(A,KIND)` 返回 A 的转换，F2018 16.9.163）。

**红测试**：`tests/unit/test_param_model_inquiry_fold.py` —— 用真实 pipeline
转换 fixture、g++ 编译、与 gfortran 逐位比对 8 个常数（两个宽度）。
精确比对而非近似：缩放下标一旦错了，会静默地把每个范数重新缩放。
`test_lapack_shapes_red.py` 里那条 `xfail(strict)` 的"续行 PARAMETER"
用例由此转绿 —— 续行从来不是原因，算术才是。

**提交**：`382695e4`

---

## R2 — 转换后的源码在"被单独构建的地方"编译不了（overlay 配置漂移）

**症状**：批次构建全绿（215/215 ctest 通过），但 4 个 stem 没有 `.cpp` 产物，
`find_bad_apples` 拒绝判定为 clean：

```
batch judged clean but 4 stem(s) have no .cpp build artifact
(overlay/apply failure): INSTALL/dsecnd_INT_ETIME.f, ...
```

**根因**：LAPACK 的 `INSTALL/` 自成 `project(TIMING Fortran)`，而
`CheckTimeFunction` 用 `try_compile` 的第二形态
（`(RES <bindir> <srcdir> <project> <target>)`）**把它当作顶层工程单独
配置**。嵌套 `project()` 不继承外层的 `include_directories`，所以 overlay
只在根文件写一次的运行期头文件路径在那里不可见，探针的编译死在第一行：

```
CMakeConfigureLog.yaml:
  Run Build Command(s): ninja -v secondtst_INT_ETIME
  [1/5] /usr/bin/c++ ... -c .../INSTALL/second_INT_ETIME.cpp
  .../INSTALL/second_INT_ETIME.cpp:7:10: fatal error:
    runtime/common.h: No such file or directory
```

两个后果，第二个更严重：

1. LAPACK 用这个探针**选择**计时函数。探针失败让选择漂移了：
   **origin（纯 Fortran）`TIME_FUNC=INT_ETIME`；overlay（混合）`INT_CPU_TIME`**。
   overlay 一直在**构建与参照不同的配置**（`second_${TIME_FUNC}.f` /
   `dsecnd_${TIME_FUNC}.f` 会编进 LAPACK 库）—— 而整个 all-cpp 二分就建立在
   两者可比之上。没有任何检查比对过它们。
2. 4 个被探针引用的 stem 因此没有目标文件（INSTALL 的 target 不在默认
   `all` 里，corpus 只在探针内部构建它们），而 `testieee`/`testversion` 命名
   的是 `ilaver.cpp`。于是 `_stem_compiled_as_cpp` 对那些"其实转换正确"的
   stem 回答 False。

**修复**：按文件而非按树注入（`src/cmake_sources.py: ensure_runtime_include`），
放在 `project()` 之后（与 `ensure_cxx_enabled` 同理）。收敛过程中踩了两个坑，
都由"在真实 overlay 上跑"而非测试夹具发现：

- **幂等陷阱**：`_ensure_overlay` 只在 overlay **不存在**时拷贝 corpus，所以
  从第二次构建起每个 CMake 文件已经是 `.cpp`，`rewrite_fortran_sources` 报告
  0 处改动 —— `if rewritten:` 于是跳过所有文件，路径**根本没落地**。判据必须
  是文件自身的属性（`names_converted_source`）。
- **移除陷阱**：`rewrite_fortran_sources` 是**双向**的（stem 退出转换集时把
  `.cpp` 改回 `.f`），所以文件可能**不再**命名转换。只增不减的块会残留，
  让 overlay 与状态表不一致。改为：函数自己剥离旧块、仅当文件仍命名转换时
  重新添加；调用方**无条件**调用。

**验证**（真实 overlay）：重新配置后
`--> Will use second_INT_ETIME.f and dsecnd_INT_ETIME.f`，`TIME_FUNC=INT_ETIME`，
与 origin 一致；`ninja secondtst_INT_ETIME` 能编译原本死在 `runtime/common.h`
的转换源码。

**红测试**：`tests/unit/test_lapack_overlay_include_scope.py` —— 用真实 cmake
驱动两文件树，并**按 try_compile 的方式单独配置子目录**。
（该测试初版用 `add_subdirectory`，它会继承，因此**对着 bug 通过**；
真正复现探针的是单独配置。）

**提交**：`d0fe73d0`（初版）、`ac6ea980`（幂等 + 移除两个陷阱）

---

## R3 — COMPLEX PARAMETER 用实数值初始化时丢失类型

**症状**：`crotg.cpp:16: error: conversion from 'double' to 'f2c_c8' is ambiguous`

**根因**：Fortran 的 COMPLEX 常量是**有类型**的值 —— 实数初始化式在 COMPLEX
语境下是"实部为该值、虚部为 0"。只渲染那个标量就丢掉了声明给的类型。
二义性只是这个丢失在此处的**表现形式**：`f2c_c8` 同时有 `(int)` 与
`(f2c_r4, f2c_r4=0)`，`double` 到两者是**等秩**的一次标准转换，所以编译不过；
换个构造函数不二义的地方，同一个丢失就会变成**值错但能编译**。

两条路径都中招，且是折叠里两个不同分支：

```cpp
static f2c_c8 czero = 0.0;      // 实数 LITERAL：czero = 0.0_wp
static f2c_c8 chalf = 0.5;      // 命名 REAL 常量引用：chalf = rhalf
```

**修复**：`_as_complex`（单一 helper，两条分支共用）；包装类型名由声明自身的
类型决定（`_complex_type_name`），与 `FORTRAN_INTRINSIC_TO_C` 里 `{w}` 占位符
读的是同一个权威。

**性质**：R1 解封的**既有**缺陷 —— `crotg` 以前更早死在未声明的 `safmin` 上，
根本没走到这一行。

**红测试**：`tests/unit/test_param_complex_from_real.py` —— 真实 pipeline +
g++ + 与 gfortran 比对打印值，所以"能编译但值错"的那一半也过不了。

**提交**：`a247beeb`

---

## R4 — 整数字面量的 KIND 后缀被当成值的一部分（我自己引入的回归）

**症状**：无编译错误 —— 这是**静默错误值**。

**根因**：R1 新增的取值通道把 INTEGER 字面量的 `value` 整块读成数字，但那个
字段是字面量的**源文本**：`2_8` 是"整数 2、kind 8"。整块读会解析成 28，于是
`2_8 + 1` 折叠成 `29`。

关键点：R1 替换掉的"文本解析"折叠在这种输入上返回 `None`（`int("2_8")` 抛
异常），所以新通道**比它替换掉的东西更不小心** —— 把一个"响亮的未解析"变成了
"静默的错误常量"，正是这个项目反复要挖的那类缺陷。KIND 后缀现在走 REAL 分支
用的同一个权威（`split_literal_kind_suffix`）。

**同时钉住的两个相邻情形**（都是"折叠不能凭空造值"）：

- `.NOT.` 与符号运算符共用 unary 节点，结果是逻辑值 —— `_resolve_unary` 现在
  只折叠 `+`/`-`，`.NOT.` 不会回答操作数的值。
- INTEGER ** 负 INTEGER 是本折叠不建模的整数运算，保持未解析，而不是返回源
  代码从未要求的浮点值。

**红测试**：`TestConstantValueChannel`（`tests/unit/test_param_text_fold.py`）。

**提交**：`c3d544a4`

---

## 待处理（已定位，未修复）

### R5 — 数值 DIFF（批次 016，未隔离）

**症状**：`BENCHMARK FAILED: 36 ctest test(s) failed; 77 LAPACK other error(s)`，
二分报 `DIFF (unknown)`，正在逐层拆分。R1 之前该批次死在编译阶段，所以这也是
被解封的既有差异。**待做**：等二分隔离到单 stem，再判断是转换缺陷还是基准噪声。
（当前正在跑的 sweep 是在多次 `src/` 改动**中途**跑的，批次状态是混合的；
需要在当前提交上重跑一次干净的。）
