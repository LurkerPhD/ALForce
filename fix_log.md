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

## R5 — 裸 EXTERNAL 名与模块过程重名（已知，288 行错误）

**症状**：`slapy2.cpp:30: error: '__la_xisnan_MOD_sisnan' was not declared`
（另有 `disnan.cpp:18: 'dlaisnan_' was not declared`）。

**根因**：LAPACK 有两个 SISNAN：`SRC/sisnan.f`（普通 external，mangled
`sisnan`）与 `SRC/la_xisnan.F90`（模块 LA_XISNAN 的模块过程，mangled
`__la_xisnan_MOD_sisnan`）。无 `USE` 的调用方（所有测试驱动：
`EXTERNAL LSAME, SCASUM, SISNAN, SLAMCH`）把 **CALL 解析成模块拼写**、把
**INCLUDE 解析成普通 external 的头文件**，两种解析不一致，调用没有声明。

**状态**：**既有已知缺口**，不是本次改动引入。已在
`tests/unit/test_lapack_shapes_red.py:277` 以 `xfail(strict)` 钉住。
这是 LAPACK 构建里最大的单一类别（288 行错误）。

**机制（已查到两端，给后续修的人）**：两处独立地回退到那张扁平表，所以**必须
同时改**，否则两边拼写又会不一致：

| 端 | 位置 | 行为 |
| --- | --- | --- |
| 调用点 | `src/lowering/expr_hir.py:476`（`_module_owner_for`） | `resolve_rename` 之后 `module_proc_map.get(name, "")` |
| 前向声明 | `src/passes/forward_decls.py:187`（`_extern_fwd_decls`） | `emit_abi_fwd_decl(..., mod_name=module_proc_map.get(name, ""))` |

`forward_decls.py:96` 的注释自己承认了这个限制：同名过程有多个时，扁平表只装得
下一个。**已有的消歧机制**是 `alias_owners` / `module_rename_owner`
（`_alias_target_fwd_decls`、`expr_hir.py:465`），但它只覆盖
`USE, ONLY: alias => name` 这种通过 rename 消歧的引用。R5 的调用方**没有**
`USE`，只有 `EXTERNAL SISNAN`，所以两张表都是空的，扁平表胜出。

**正解方向**：F2018 —— 一个名字被声明为 `EXTERNAL` 时，它指的是外部过程；除非
该模块被 use-associated，否则不指模块过程。所以规则应是：**该 unit 显式声明了
`EXTERNAL name` 时，`module_proc_map` 的答案不得胜出**（作用域符号上有
`is_external` 可用，`_is_void_ptr_param` 就在用）。两端都要加同一个判断。

**注意**：这动的是核心名字解析，影响面大（288 行错误的来源），必须红测试先行、
小步验证，不能顺手改。**红测试已经存在** —— `test_lapack_shapes_red.py` 的
shape 3，修好后把它从 `xfail` 转正即可，不需要新写。

---

## R6 — 模块 PARAMETER 的 MODEL 查询初始化式无法内联

**症状**：`slartg.cpp:28: error: 'ssafmin' was not declared in this scope`

**根因**：`la_constants.f90` 的 `ssafmin = real(radix(0._sp),sp)**max(...)`
经 `USE ... only: safmin=>ssafmin` 导入后**没有内联**，消费者直接引用了模块的
原始名字。模块 PARAMETER 没有链接符号（转换后的模块把它发成 `constexpr`，
即内部链接），所以内联是唯一正确的渲染方式。

**已隔离到初始化式的"形状"**，不是模块路径、也不是 rename 子句：

| 初始化式 | 是否内联 |
| --- | --- |
| `sone = 1.0_sp`（字面量） | ✅ |
| `a_cont = 1.0_sp + 2.0_sp`（续行） | ✅ |
| `ssafmin = real(radix(0._sp),sp)**max(...)`（MODEL 查询） | ❌ |

**机制**（探针实测，比初版判断更准确）：折叠发生在 `ModuleUsePass` 里
（`_hir_param_init_to_cpp`，被 `_build_converted_module_exports` 调用），
而那条路径拿到的表达式树**每个节点都没有类型**：

```
HirBinaryOp ct=None op=**
  HirFunctionCall ct=None call=real
        HirFunctionCall ct=None call=radix
              HirLiteral ct=None lit=REAL:'0._sp' kind=0   <- 实参无类型
        HirVariable ct=None var=sp
```

原因在流水线**顺序**：

| 顺序 | Pass | 作用 |
| --- | --- | --- |
| #23 | `ModuleUsePass` | 折叠模块 PARAMETER 初始化式（**需要类型**） |
| #28 | `ExprTypeResolutionPass` | 给每个 HIR 表达式盖上语义类型 |

折叠跑在盖类型**之前**。而 #28 的 `requires` 里就有 `module_rename_map` /
`external_module_use` —— 那正是 #23 的产物，所以**不能**把 #28 提前到 #23 之前，
存在循环依赖。实测把 #28 塞进那条派生的迷你链（`_derive_native_modules`）也没用：
这个用例走的是**已转换模块**路径（`_build_converted_module_exports`），根本不经过
那个方法。

**性质**：这是我 R1 改动**引入的新依赖** —— 原先的文本解析折叠不需要类型。
R1 改善了本地路径（`ParamCollectPass` 是 #34，跑在 #28 之后，类型齐全），
但模块路径跑得更早，所以 MODEL 折叠在那里拿不到宽度。

**正解方向**（留给后续，不是本轮）：把「已导入 PARAMETER 值的渲染」**推迟**到
#28 之后 —— 即 `ModuleUsePass` 只记录该常量的形态，等类型齐全后由后面的 pass
（或它自己的一个后置阶段）再折叠。这是设计改动，不是补丁。

**为什么不先修**：单看这条常量，`ssafmin` 与其实参恰好同宽，直接用声明的类型
回答就能"修好"；但实参宽度与声明宽度不一致时那会**静默猜错宽度**，比现在这个
响亮的编译错误更糟。


**红测试**：`tests/unit/test_module_param_model_inquiry.py`（`xfail(strict)`，
与 `test_lapack_shapes_red.py` 的约定一致）。

**提交**：`36134f7c`（pin 为已知缺口）

---

## R7 — COMMON 成员与未包装值无法比较

**症状**：
`xerbla_64.cpp:37: error: no match for 'operator!=' (operand types are
'f2c::fstring<0>' and 'f2c::common_ref<f2c::fstring<32> >')`
—— 这个错误让整条二分中止（"build failed for a reason that names none of this
batch's stems — not bisectable"）。

**根因**：`TESTING/EIG/xerbla.f`（每个 `xeigtst*` / `xdmdeigtst*` 及其 `_64`
镜像都链接它）把期望的子程序名放在 COMMON 里，然后与调用方的名字比较：

```fortran
CHARACTER*(*)      SRNAME
CHARACTER*32       SRNAMT
COMMON             / SRNAMC / SRNAMT
IF( SRNAME.NE.SRNAMT ) THEN
```

转换后的两侧类型都是**对的**（assumed-length dummy → `fstring_view`，
COMMON 成员 → `common_ref<fstring<32>>`），但比较**没有任何候选**：
`common_ref<T>` 只通过 `operator T&()` 暴露值，而 C++ 在**推导模板实参时不考虑
用户定义转换**，所以 `fstring_view::operator!=(const fstring<M>&)` 无法从
`common_ref<f2c::fstring<32>>` 推出 `M`；内建运算符又要求算术/指针操作数。

**性质**：这正是 `common.h` 自己已经记录过的限制 ——
"without these, pow_int(common_ref<T>, int) would deduce T=common_ref<T> and
fail"。只是**比较**这一类此前没有对应的重载。

**修复**：在 `common.h` 里为 `==` / `!=` 补两个方向的 `common_ref<T>` 重载，
用 SFINAE 约束"另一个操作数不能也是 `common_ref`"，所以两侧都包装的情形仍走
`operator T&()`，标量比较的解析也不变。

包装侧**解包后按成员运算符的操作数顺序**比较（`b == value`，不是
`value == b`）：`fstring_view` 声明的是 `fstring<M>` 方向，而 `fstring<M>` 没有
反向声明，所以只有一个方向有候选。`==`/`!=` 对称，反转不可见；这里**不定义**
非对称运算符，因为反转在那里就会显形。

顺带：`is_common_ref` 从 `write.h` 移到 `common_ref` 旁边 —— 单一权威。
`write.h` 是被 `common.h` include 的，两份就是每个翻译单元里的重定义。

**红测试**：`tests/unit/test_common_char_compare.py` —— 真实 pipeline + g++
编译 + 与 gfortran 比对**打印的判定**。这个缺陷有一半是静默的：比较解析到错误
操作数照样能编译，只会悄悄改掉 XERBLA 对每个失败测试的判定，所以必须比答案。

**提交**：`0bb24bdf`

---

## 门禁（`./regression_test.sh`）

每次修改 `src/` 后必跑。当前状态（提交 `0ced2c07`）：

| TEST | 内容 | 状态 |
| --- | --- | --- |
| 1 | 最小复现案例回归 | ✔ PASS |
| 2 | 效率复现案例现状 | ✔ PASS |
| 3 | NASTRAN95 all-C++ | ✔ PASS |
| 4 | MYSTRAN 流程 all-C++ | ✔ PASS |

**ALL TESTS PASSED (4 passed, 0 failed, 0 status-only)**

单元测试：`tests/unit` 1351 passed, 3 xfailed（= 三个已知缺口：R5、R6，
以及 test_lapack_shapes_red.py 里另一条既有 shape）。

R7 之后又跑了一次门禁（提交 `0bb24bdf`），结果见下。

**注意**：EDD 循环会拒绝在 `src/` 或 `tests/` 有**未提交改动**时启动
（`scripts_v2/edd/gitguard.py`，"Uncommitted changes in critical paths"）。
第一次跑 TEST 4 失败就是这个原因，不是回归 —— 当时新写的红测试还没提交。
所以流程是：**先提交，再跑门禁**。
