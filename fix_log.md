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

---

## R8 — 文件自己的过程被当成跨文件（默认实参重复）

**症状**（`build_lapack/f2c_log/baseline.log`，23 处）：

```
zblat3.h:21: error: default argument given for parameter 6 of
  'chkxer_(void*, ..., f2c_i4)' [-fpermissive]
TESTING/LIN/chkxer.h:9: note: previous declaration
```

**根因**：LAPACK 的 BLAS 测试驱动**每个都是自包含的** —— `zblat3.f` 自带
`SUBROUTINE CHKXER`（3701 行）和 `SUBROUTINE XERBLA`（3740 行）。而
`TESTING/LIN/` 里有**另一个**签名恰好相同的 `CHKXER`。转换后的调用方仍然
include 了别处那份的头文件 → 同一 TU 里同一符号两份声明、**两份默认实参**。
C++ 规定一个函数在给定作用域内**只能有一处**默认实参（[dcl.fct.default]/4），
所以这是错误而非无害重复。

机制在 `CrossFileIncludePass`：

```python
def_fid = sc.func_def_file.get(cname_lower)   # 一个名字 → 一个文件（first wins）
if def_fid:
    if def_fid != sc.current_fid:             # 只比对了 first-wins 的那一个
        sc.includes.append(f'"{hdr}"')        # ← 于是加了别处的头
```

`func_def_file` **表达不了"两个文件都定义了这个名字"**，所以当"别处那份"赢了
这张表时，本文件**自己定义**的名字被当成了跨文件。

**修复**：`_ScanContext` 增加 `local_proc_names`（本文件定义的各程序单元名），
是本文件自己的过程就不 include —— 调用会解析到本文件自己的定义，同一 TU 就会
发出它。字段**带默认值**（空集），因为它是被七个既有测试发现的：那些测试直接
构造 `_ScanContext`，加必填字段会 TypeError。

顺带修掉同一族的上层缺陷：`_merge_external_fwd_decls` 被传的是 `includes`
而不是 `cpp_includes`。前者初始为空、之后只装 struct include，所以那条
"被调方头文件已 include，其带类型声明即权威"的守卫**从未生效**。

**红测试**：`tests/unit/test_fwd_decl_no_default_arg.py` —— 复现**形状**（驱动
自带 CHKXER + 兄弟子树里一份同签名 CHKXER），**逐 TU 编译**（该缺陷是单 TU 内
的声明冲突）。已用"禁用修复"验证为红：报出的正是语料原话。
不链接：语料里两个 CHKXER 属于不同可执行文件、从不在链接期相遇。

**提交**：`1a283093`

---

---

## R9 — 字面 FORMAT 标签没被解析成格式串

**症状**（`build_lapack/f2c_log/baseline.log`，15 处）：

```
sblat2.cpp:3267: error: no matching function for call to ‘read(f2c_i8&, int)’
 3267 |         auto _f2c_r = f2c::read(nin, 9984);
```

**根因**（最小复现：`READ(NIN, FMT=9984)` + `9984 FORMAT( A10, L2 )`）：

解析出的 IO 节点是 `fmt: 9984`（**int**）、`fmt_label: 0` —— 标签存进了 `fmt`，
而 `fmt_label` 仍是 0。下游 `io_hir._resolve_io_fmt` 里那条标签解析分支的判据是：

```python
if (fmt_raw and fmt_raw != "*" and not stmt.fmt_label and
    fmt_raw in ctx.assigned_targets):     # ← 只为 ASSIGN label TO var 准备
```

`FMT = 9984` 是**字面标签**，`fmt_raw` 是字符串 `"9984"`，永远不在
`assigned_targets` 里。于是落到 `else` 分支：因为 `"9984"` 不以引号或 `(` 开头，
被当成**变量名**处理 → 原样输出 → `f2c::read(nin, 9984)`。

**正确判据**应是：`FMT=<int>` 里的整数只能是语句标签，必须与位置形式
`READ( NIN, 9984 )` 落到**同一个字段** `fmt_label`。

**注意 `write` 侧是同一缺陷、但被掩盖了**：`write.h:4317` 有个
`write(int unit, f2c_i4 fmt_val)` 重载（注释说是给 Hollerith 用的），它把标签
`9999` 当**打包字符**解码 → **能编译但静默读成垃圾格式**。所以修法**不是**给
`read` 补对称重载（那只会让它也静默读错），而是修标签解析本身。

**修法**（`src/parser/parser.py`，`_parse_io_specifier_value` 的 INTEGER_LIT 分支）：
specifier 是 `FMT` 且值是整数字面量时写 `io.fmt_label` 而非 `io.fmt`。这与位置形式
（`_parse_read_write_specifiers:5407`）和 `PRINT 9984`（:5280）的既有处理一致，
是三个入口统一到同一语义。

**红测试**：`tests/unit/test_fmt_keyword_label.py`（2 例）。断言形式选的是
**两种拼写的相等性**而非硬编码格式串——两个 fixture 是同一个程序做一次
`FMT = ` 替换得到的，所以 Fortran 保证它们语义相同，测的是语言规则本身，
不是我读 FORMAT 语法的结论：

| 拼写 | 修前 | 修后 |
| --- | --- | --- |
| `READ( NIN, FMT = 9984 )` | `f2c::read(nin, 9984)` ❌ 编译失败 | `"A10"` ✔ |
| `READ( NIN, 9984 )` | `f2c::read(nin, "A10")` ✔ | `"A10"` ✔ |

第二例单独钉住**外部 unit**形状（`baseline.log` 的原始报错类）：内部 unit 走
`f2c::sscanf`，它有 Hollerith 重载，整数字面量能编译且静默读错，**编译通过不构成证据**；
外部 unit 没有这个重载，所以语料是响亮地失败而不是安静地错。

**验证（两侧都验，不只编译）**：

1. **read 侧（外部 unit）**：真实语料 `benchmarks/lapack/BLAS/TESTING/sblat2.f`
   转译后 `g++ -fsyntax-only` **0 错误**（此前 15×2 条），且输出中不再有
   `f2c::(read|write|sscanf|sprintf)(…, <整数>)` 形状（0 处）。
2. **write 侧（内部 unit）**：这一侧此前被 Hollerith 重载**掩盖**——能编译、
   静默读成垃圾，所以"编译通过"对它**不构成任何证据**。端到端跑了一次：

   ```fortran
   N = 42
   WRITE( LINE, FMT = 9984 )N          ! 9984 FORMAT( 'N=', I4 )
   WRITE( LINE, 9985 )N, N+1           ! 9985 FORMAT( 2I5 )
   ```

   生成 `f2c::sprintf(line, "('N=',I4)"), n;`，输出与 gfortran **逐字符一致**：

   ```
   gfortran: [N=  42    ]  [   42   43  ]
   deepf2c:  [N=  42    ]  [   42   43  ]
   ```

   即标签真的解析成了格式串，而不是被解码成别的东西后侥幸编译。

---

## R10（撤销）— 尾部 FORMAT 标签导致重复 `MAIN__`？

**结论：不成立，是我的 fixture 非法。**

一度以为"带标签的 FORMAT 语句出现在程序单元末尾会让 emitter 产出两个
`MAIN__()` 和两个 `int main`"（对应 `baseline.log` 的 4×`redefinition of 'void MAIN__()'`、
4×`redefinition of 'int main(int, char**)'`、4×`return-statement with a value`）。

探针确实复现了重复，但 **fixture 把 `9984 FORMAT( A10, L2 )` 写在了 `END` 之后**。
gfortran 同样拒绝该输入（`Error: Two main PROGRAMs at (1) and (2)`）—— 即
deepf2c 的行为与 gfortran **一致**，不是缺陷。

把 FORMAT 放回 `END` 之前（真实源 `sblat2.f` 的形状：`9984 FORMAT` 在 431 行、
单元 `END` 在 3448 行）后，read 侧与 write 侧都只产出 1 个 `MAIN__`。

`baseline.log` 里那 4 处 `redefinition` 属于 `BLAS/TESTING/dblat1.f` 一类，
**另有原因**，仍待查（见下方"待查"）。教训与
[measure-the-input-you-think-you-are-measuring] 同源：fixture 本身非法时，
"复现"到的是自己造出来的假象。

---

## 待查（R9 修复过程中新发现，独立于 R9）

1. **`L2` 逻辑字段的运行时解析**。修好 R9 后，`READ( LINE, 9984 )SNAMET, LTEST` +
   `9984 FORMAT( A10, L2 )` 在 `LINE='DGEMM     T'` 下：`SNAMET` 正确得到
   `"DGEMM     "`，但 `LTEST` 为 `.FALSE.`，而 gfortran 为 `.TRUE.`。
   字符字段对、逻辑字段错 → 是 `f2c::sscanf` 的 `L` 字段解析问题，
   与标签解析无关。**注意错误方向是"丢真"（false negative），比"误真"安全**。
2. **`baseline.log` 剩余类别**（`data` 成员 16×、`operator=`/`operator+` on `f2c_c8`、
   `real(f2c::arr<double…` 4×、`conflicting declaration of C function 'sdiff_'` 6×）。
   注意该 log 生成于 23:16、overlay 生成于 22:16，**都早于 R8（23:30）**，
   所以其中的 `default argument given`（chkxer/xerbla/schk* 等 100+ 处）
   大概率已被 R8 修掉，需重跑 edd 后才能确认下一批。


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

### 门禁记录：R8 + R9 + R11 之后（提交 `95cd3872` 起的冻结树）

| TEST | 内容 | 状态 |
| --- | --- | --- |
| 1 | 最小复现案例回归 | ✔ PASS |
| 2 | 效率复现案例现状 | ✔ PASS |
| 3 | NASTRAN95 all-C++（1846 文件全流程） | ✔ PASS |
| 4 | MYSTRAN 流程 all-C++（1964 文件全流程） | ✔ PASS |

**ALL TESTS PASSED (4 passed, 0 failed, 0 status-only)**

**一次失败的操作教训**：该门禁的第一次尝试在 TEST 3 失败于
`[ERROR] Uncommitted changes in critical paths`（`scripts_v2/edd/gitguard.py`，
关键路径 = `src/`、`tests/`、`benchmarks/NASTRAN-95/`、`build_nastran`）。
**那不是回归** —— 是我在门禁运行期间新写了红测试（未提交），gitguard 挡住了
TEST 3 的 edd 启动。所以流程必须严格是：
**先提交完 → 起门禁 → 跑动期间不碰 `src/`/`tests/` → 拿到 verdict → 再动下一批**。

单元测试：`tests/unit` 1351 passed, 3 xfailed（= 三个已知缺口：R5、R6，
以及 test_lapack_shapes_red.py 里另一条既有 shape）。

R7 之后又跑了一次门禁（提交 `0bb24bdf`），结果见下。

**注意**：EDD 循环会拒绝在 `src/` 或 `tests/` 有**未提交改动**时启动
（`scripts_v2/edd/gitguard.py`，"Uncommitted changes in critical paths"）。
第一次跑 TEST 4 失败就是这个原因，不是回归 —— 当时新写的红测试还没提交。
所以流程是：**先提交，再跑门禁**。

---

## R11 — `COMPLEX*N` 函数返回类型的 kind 没归一化（字节数 ≠ 分量宽）

**症状**（`build_lapack/f2c_log/baseline.log`，7 处）：

```
zblat1.cpp:1002: error: no match for 'operator=' (operand types are 'f2c_c16' and 'f2c_c32')
zblat2.cpp:2588: error: no match for 'operator+' (operand types are 'f2c_c32' and 'f2c_c16')
zblat3.cpp:4298: error: no match for 'operator+' (operand types are 'f2c_c32' and 'f2c_c16')
```

生成代码：`a[...] = F2C_ABI_PROC(zbeg)(...) + transl;`，头文件里是
**`f2c_c32 F2C_ABI_PROC(zbeg)(void* _p_reset);`** —— 而源里写的是
`COMPLEX*16 FUNCTION ZBEG( RESET )`（zblat2.f:2891/3271），应为 `f2c_c16`。
`ZDOTC`/`ZDOTU` 同理（zblat1.f:389 `COMPLEX*16 ZDOTC, ZDOTU` + `EXTERNAL`）。

**最小复现**：

```fortran
      COMPLEX*16 Z
      COMPLEX*16 ZBEG
      EXTERNAL   ZBEG
      Z = ZBEG( 1 )
      END
      COMPLEX*16 FUNCTION ZBEG( RESET )
```

parse.json 对比（同一个 `COMPLEX*16`，两条路径不一致）：

| 位置 | 字段 | 值 |
| --- | --- | --- |
| 变量 `Z` | `fortran_type.kind` | **8** ✔ 已归一化 |
| 函数 `ZBEG` | `return_kind` | **16** ✘ 原样存了字节数 |

`_scalar_cpp_type` 把 kind 交给 `type_mapping`，而该权威（实测）把 COMPLEX 的
`kind` 解释为**分量宽度**：

```
COMPLEX kind=0  -> f2c_c8      (默认)
COMPLEX kind=8  -> f2c_c16
COMPLEX kind=16 -> f2c_c32
COMPLEX kind=32 -> 报错 "no C++ type for 'COMPLEX*64' — refusing to silently drop the kind"
```

于是 16 被当成 kind → 32 字节 → `f2c_c32`。**REAL 无此歧义**（`*N` 即字节数即分量宽），
只有 COMPLEX 需要 `÷2`。

**根因：同一段语法有两个解析器，规则只写在其中一个。**

- `parser.py:_parse_kind_suffix`（变量声明路径，:2613-2620）**有**：
  ```python
  if var_type == "COMPLEX":
      kind = kind // 2      # COMPLEX*8 = 8 bytes = 2 × 4-byte components → kind=4
  ```
- `parser.py:_parse_return_type_suffix`（函数头路径，:997-1002）**没有**。

两处代码形状相同、注释都在讲 `*n` 后缀，所以漏掉的那份读起来完全正常。

**修法**：把规则提成模块级具名权威 `star_suffix_kind(var_type, size)`
（`src/parser/parser.py`），`_parse_kind_suffix` 与 `_parse_return_type_suffix`
（`*N` 与 `*(N)` 两个分支，共三处）都改调它。**不是在函数头那份再抄一遍** ——
抄写正是本次漂移的成因。

**红测试**：`tests/unit/test_typed_function_star_suffix.py` —— 同一个
`COMPLEX*16` 同时声明为**变量**和**函数结果**，要求两者得到同一个 C++ 类型；
再带上 `REAL*8` 的两种角色作对照：REAL 的字节数与分量宽重合，所以"无条件 ÷2"
的修法会让它失败，这条对照把那种修法挡在门外。断言是编译 + 与 gfortran 比打印值
（数值依赖返回值的实数部分），所以"能编译但类型窄了"也过不了。

**验证**：真实语料 `zblat2.f` 的 `zblat2.h` 由
`f2c_c32 F2C_ABI_PROC(zbeg)` 变为 **`f2c_c16`**。

**提交**：见下一节门禁记录。

---

## R12 — 同名单元跨文件串味：`SA` 被当成数组（`sa.data()`）

**症状**（`build_lapack/f2c_log/baseline.log`，16 处）：

```
cblat1.cpp:356:45: error: request for member 'data' in 'sa', which is of
  non-class type 'f2c_r4' {aka 'float'}
    F2C_ABI_PROC(csscal)(&n, sa.data(), cx.data(), &incx);
                                ^^^^^^^^^^
```

同一行里 `n` / `incx` 用了 `&`（发射器知道它们是标量），**唯独 `sa` 用了 `.data()`**。

**决定性证据：隔离实验**。只转 `cblat1.f` 一个文件：

```
$ run_pipeline.py <只有 cblat1.f 的目录>
F2C_ABI_PROC(csscal)(&n, &sa, cx.data(), &incx);      ← 正确
```

全量转换同一行变成 `sa.data()`。**单文件正确、进语料就错 → 是跨文件污染，不是该文件的语义问题。**

**根因**：分类器的作用域按**单元名**索引，而单元名不唯一。

| 文件 | `SUBROUTINE CHECK1` 里的 `SA` |
| --- | --- |
| `sblat1.f` | `SA(10)` — **数组** |
| `dblat1.f` | `SA(10)` — **数组** |
| `cblat1.f` | `REAL SA` — 标量 |
| `zblat1.f` | `DOUBLE PRECISION SA` — 标量 |

四个单元**都叫 `check1`**。`src/symbol_table.py` 里
`self._unit_scope[unit_name.lower()] = self._scopes[-1]` —— 键只有单元名，
同名单元互相覆盖。于是给 `cblat1` 的 `check1` 分类时，
`gs.get("sa")` 解析到 `sblat1`/`dblat1` 的**数组** `SA` → `sym.is_array` 为真
→ `_classify_arg` 返回 `"array"` → `arg_abi="array"` → `sa.data()`。

`call_abi_classifier._classify_unit` 的注释声称这能防住：

> Resolve symbols against this unit's own scope (innermost-first) so a
> same-named variable in an unrelated unit cannot skew the ABI class
> (flat-table pollution, see scope_nested).

**它防住了同文件内的同名单元，没防住跨文件的。** 键少了"文件"这一维。

`set_host` 的 docstring 里其实已经承认了同一机制（"same-named CONTAINS
children under different hosts would overwrite each other in the name-keyed
map"）—— 那里用显式 `host_name` 绕开了；跨文件这一维没有对应机制。

**性质**：与 R8（`func_def_file` 每名字只装一个文件）**同一类**：一张按名字索引的
表被当成了"名字 → 唯一实体"。LAPACK 里同名单元遍地（4 个 `CHECK1`、
多个 `CHKXER`/`XERBLA`/`SDIFF`），所以这可能不止 `sa.data()` 一处症状。

**修法方向**：`_unit_scope` 的键要含文件维度（`(file_id, unit_name)`），
而不是名字；或分类器按单元**身份**（HirUnit 对象 / 其 `file_id`）取符号。
这是符号表的结构性改动，影响面大，**必须红测试先行、小步验证**。

**红测试**：需要**两个文件各定义一个同名单元**，其中一个里面同名变量是数组、
另一个是标量。单文件夹具**必然测不出来**（这正是我的首版探针一次次"通过"的原因）
—— 夹具必须双文件，这是本条的关键。

**状态**：已诊断，待修。

### R12 补充：作用域是**故意合并**的，所以修法不是"加一维键"

`src/symbol_table.py: enter_scope` 的 docstring 写明了设计意图与理由：

> The per-unit scope dict is keyed by the unit NAME alone (the original design
> assumed unique unit names). Cross-file internal subprograms may share a name
> (MYSTRAN has three CONTAINS `GET_MAX_MIN_ABS` in different host units); a
> second registration must not REPLACE the first unit's scope or the first
> host's local declarations (e.g. its `ll`) vanish from the shared dict and
> H007 reports them unresolved. **Reuse the existing dict so declarations
> accumulate** — the same-named units never reference each other's locals
> (host association only reaches the enclosing host), **so accumulation is
> safe**.

最后那句"safe"的**前提被证伪了**：合并的是**同一个 dict**，
`self._unit_scope[unit_name.lower()]` 两边指向同一张表，所以
`cblat1` 的 `check1` 里 `gs.get("sa")` 会拿到 `sblat1` 的数组 `SA`。
docstring 论证的是 host association 范畴（同名单元不互相看局部变量），
但实际效果是**共享字典**，查找确实会穿过去。

于是有**两条对拉的需求**：

| 来源 | 需求 |
| --- | --- |
| MYSTRAN | 同名 CONTAINS 子程序必须**累积**，否则声明消失、H007 误报未解析 |
| LAPACK | 同名跨文件顶层单元**不得**互相泄漏类型（本条症状） |

所以修法**不是**把键改成 `(file_id, unit_name)` —— 那会把 MYSTRAN 那条
累积需求打掉。可选的正确方向有两类，需权衡后选一：

1. **让调用点拿被调方自己的声明**：分类器已经有 `callee_params`
   （`_build_call_args` 里在用），从**被调方**的参数类型判定 ABI，
   而不是从本单元的名字查找推。文件正确性由"被调方是谁"天然保证，
   不依赖符号表的作用域键。
2. **符号表按身份累积**：同名单元各留一张表，但"解析"时按
   （文件, 单元）选表；H007 的存在性检查走**并集**视图，类型解析走**本单元**视图。

方向 1 改动面小且不碰核心符号表，**优先验证**。无论哪条，都必须：
双文件夹具的红测试 + MYSTRAN 的 H007 不能回归（`test_lapack_shapes_red.py`
之外的既有 MYSTRAN 用例）。

**修法（已落地）**：符号表同时维护**两张**视图，一张回答问题、"另一张回答"是什么"：

| 视图 | 键 | 回答的问题 | 消费者 |
| --- | --- | --- | --- |
| `_unit_scope`（不变） | 单元名 | "这个名字在该单元名下**存在**吗" | host 链查找、H007 存在性检查 |
| `_qualified_unit_scope`（新） | `(file_id, 单元名)` | "它在这里**是什么**" | 知道自己在哪个文件的调用点 |

`declare_current` 写入**两张**（own 优先，合并表同步），所以存在性视图仍然完整
（MYSTRAN 的 H007 不受影响），而带文件的查找拿到本文件自己的声明。
`set_current_unit`/`enter_scope` 新增**可选** `file_id`：
**省略即今天的合并行为**，因此不需要文件上下文的调用点行为逐位不变。

只改了两处调用点（最小面）：`symbol_collector`（注册时带上 `hu.file_id`）与
`call_abi_classifier`（症状现场，`hu` 就在形参里）。

**验证**（真实语料，四个同构驱动一起转）：

```
cblat1.cpp:  F2C_ABI_PROC(csscal)(&n, &sa, cx.data(), &incx);            ← 标量 sa 用 & ✔
sblat1.cpp:  F2C_ABI_PROC(sscal)(&n, f2c_arg(sa[(incx-1)*5+np1-1]), …)  ← 数组 SA 仍正确 ✔
```

**关键是两半都对**：修好标量那半的同时，数组那半没有被打坏
（曾出现一次中间态回归 —— 我把 own 作用域做成**新空字典**，声明落进合并表、
读取读 own 表，于是 `unit 'CHECK1' references variable 'n' which resolves to no
symbol`；改成"写入两张表"后消除）。

**编译**：`cblat1.cpp` 与 `sblat1.cpp` **0 错误**。

**状态**：✔ **已修（重做版）**。首次尝试被门禁否决并回退，下面是根因与正解。

### R12 重做：根因是"声明用覆盖层判定存在性"

回退后探针给出决定性事实：`enter_scope` 两次都拿到 `file_id` 且 own=SET，
但 **`declare_current('sa')` 只发生了 1 次**（两个文件都该声明）。
追到 `symbol_collector.py:793`：

```python
existing = self._symbols.lookup_current(vname)   # ← 被当作"存在性"判定
if existing is None:
    existing = HirSymbol(...)
    self._symbols.declare_current(vname, existing)   # ← "没找到"才声明
```

`lookup_current` 成了**覆盖层**之后，它会从**合并表**里找到另一个文件的 `sa`
→ `existing` 非空 → **根本不声明** → 本文件 own 表永远为空 → R12 原缺陷复现。
**同一个方法被当成两个问句用**："我的作用域里有吗"（声明用）与
"这个名字指向什么"（读用）。

**正解**：把这两个问句分开。

| 方法 | 语义 | 使用者 |
| --- | --- | --- |
| `lookup_own`（新增） | **只看本单元自己的（文件限定）作用域** | 声明路径的存在性判定 |
| `lookup_current` | **覆盖层**：own 先，未命中回落合并表 | 读/解析 |

并把**写入侧**也补齐（此前只有读侧带文件）：

- `module_use_pass.py:193`：`set_current_unit(uname)` → `set_current_unit(uname, file_id=fid)`
  —— 该循环本就是 `for (fid, uname), vnames in module_use_map.items():`，`fid` 在手
  （`key = (fid, uname)`，见 :446）。USE 导入的名字从此进 own 表。
- `symbol_collector.py` 的 **7 处** `lookup_current` 改为 `lookup_own`：声明门
  （局部变量、COMMON 成员、dummy）以及"找到就改"的四处
  （`is_external = True`、`used_as_variable = True`、COMMON 成员类型）
  —— 它们若走覆盖层就会去改**别的文件**的同名符号，那正是污染本身。

**验证（三类同跑，这是上次失败的教训）**：

| 验证项 | 结果 |
| --- | --- |
| R12 红测试 `test_same_named_unit_scope.py` | ✔ PASS（移除 xfail 后） |
| `e2e_multi/gap_proc_name_shadows_module_array` | ✔ `999 1 2`（上次在此崩溃） |
| `e2e_multi/gap_common_member_module_array_abi` | ✔ `me/ke = 3.0`（上次 DIFF） |
| 真实语料四驱动 | ✔ `cblat1` → `&sa`（标量）、`sblat1` → `sa[...]`（数组） |
| 全量单测 | ✔ **1357 passed, 5 xfailed, 0 failed** |

上次只用 `?blat1` 四个同构驱动验——它们**各有自己的声明**，所以"USE 导入的名字"
那条路径完全没被覆盖，而那两个 e2e_multi 夹具恰好只走那条路。

### R12 回退记录：它确实修好了症状，但打坏了 USE 导入的名字

**门禁 TEST 1 给出否决**：新增 2 个 DIFF ×4 配置。`.r2`（通过）与本次对比：

| | `.r2`（`95cd3872`） | 本次（含 R12） |
| --- | --- | --- |
| DIFF | **0** | **2** |
| `gap_proc_name_shadows_module_array` | 未提及（通过） | DIFF |

**归因过程（先排除，再定位）**——两次"猜测"都被实验否掉：

1. 先怀疑 R12 → 临时强制 `_own_scope = None`，**切片行毫无变化**（`range{0, 0}` 依旧）。
   （那次 `git stash push` 因三处已提交而**无内容可存**，回退实验实际没生效，属我的操作失误。）
2. 再怀疑 R16 → 换回 R16 之前的 `common.h`，**同样无变化**。
3. **用 worktree 在 `95cd3872` 上跑同一夹具**（决定性对照）：

   | 版本 | `main.cpp:22` | 运行结果 |
   | --- | --- | --- |
   | `95cd3872`（通过） | `F2C_ABI_PROC(mysort)(&n, grid.base());` | `999 1 2` ✔ |
   | HEAD（含 R12） | `F2C_ABI_PROC(mysort)(&n, &grid);` | **崩溃无输出** ✘ |

   切片行两版**相同**，所以差异不在我一开始盯的地方 —— 而在实参的 ABI。

**机制**：`grid` 是 `USE mdata` 导入的**模块可分配数组**，**不在 main 自己文件里声明**。
而 USE 导入的声明走的是**不带 `file_id`** 的路径（`module_use_pass` 的
`gs.declare_current`），所以它只落进**合并表**；ABI 分类器带 `file_id`、只读 **own 表**，
于是查不到 `grid` → 回落到全局符号 → 命中同名的**全局过程**符号 → 判为标量 →
发 `&grid`（描述符地址）。而 `mysort` 的哑元是显式形状数组（**数据指针 ABI**），
写入即打坏描述符 → 之后 `grid(1,1)` 段错误。

**探针实测**（不是推理）：`own=SET ownhas=False` 出现 8 次、`ownhas=True` 仅 1 次
——即 own 表在**声明时基本是空的**，因为声明路径不带 `file_id`。

**结论**：own 作用域只能做**覆盖层**（先查 own，未命中回落合并表）；但那样又会让
R12 重新被跨文件污染（实测：改回覆盖层后红测试再次变红）。**同一张表上两条需求
无法同时满足**，根因是**不对称**：

> 读侧带了 `file_id`，写侧（`module_use_pass` 的导入声明）没带。

**正解**（后续修 R12 的起点）：
**让声明路径也带 `file_id`**（`module_use_pass` 的一批 `declare_current` 调用），
使 own 表真正装全"本文件声明的 + 本文件导入的"名字；**然后** own 才能安全地做覆盖层。
在写入侧补齐之前，任何"读侧只认 own"的改法都会打坏 USE 导入。

**流程含义**：这暴露了我此前验证的盲区 —— R12 我只用 `?blat1` 四驱动验，
它们**各有自己的声明**，所以"USE 导入的名字"这条路径从未被覆盖。
e2e_multi 里那两个夹具（都在 `todo_v2.yml` 的未修列表里）**恰好只走这条路径**，
所以门禁一跑就抓到。

---

## R13 — `SDIFF` 冲突声明（6 处，**跨模块变体**）

**症状**：

```
dblat1_64.cpp:24:  #include "…/xblat1z_64_sources/zblat1_64.h"
zblat1_64.h:14:25: error: conflicting declaration of C function
                   'f2c_r8 sdiff_64_(void*, void*)'
```

**要点**：症状出现在 **`_64` 变体**里，且是 `dblat1` 的 TU 包含了 **`zblat1` 的头文件**。
`SDIFF` 在 `{s,d,c,z}blat1.f` 四个文件里各定义一次，签名按类型不同
（`REAL FUNCTION SDIFF` / `DOUBLE PRECISION FUNCTION SDIFF`），
而 `_64` 变体的 mangling 让它们**在 C 链接层面同名**（`sdiff_64_`）。

所以这**不是** R8 那种"每名字只装一个文件"的简单重复，而是：
**跨 kind 变体的名字碰撞**。在本批次（`--mode release` 非 `_64`）里 6 处的
完整成因要等重跑后确认——`baseline.log` 是 **R8 之前**生成的，
其中 `_64` 路径是否仍受影响未知。

**状态**：已见症状，**待重跑确认**（不在本轮修）。

---

## R14 — elemental 内建函数施加在整数组实参上（4 处）

**症状**（`dblat1.cpp:1271`，`_64` 与非 `_64` 各 2 处）：

```
error: no matching function for call to 'real(f2c::arr<double, 1>&)'
  F2C_ABI_PROC(testdsdot)(… f2c_arg(f2c::real(sx)) … f2c_arg(f2c::real(sy)) …)
```

**源**（`dblat1.f:781`）：

```fortran
CALL TESTDSDOT(REAL(DSDOT(N,REAL(SX),INCX,REAL(SY),INCY)),
     $             REAL(DT7(KN,KI)),REAL(SSIZE1(KN)), .3125E-1)
```

`DSDOT` 的哑元 `SX`/`SY` 声明为数组，所以 `REAL(SX)` 是 **elemental 内建函数
施加在整个数组上** —— Fortran 语义是逐元素，结果是与 `SX` 同形状的数组。
gfortran 接受。deepf2c 把它原样发成 `f2c::real(sx)`（`sx` 是 `f2c::arr`），
没有对应重载。

注意同一行里 `REAL(DT7(KN,KI))`、`REAL(SSIZE1(KN))` 是**标量元素**，
发成 `f2c::real(dt7[...])` 是**正确**的 —— 所以这不是"REAL 映射错了"，
而是"**数组实参**没走 elemental 展开"。

**最小复现**（哑元是数组时）：

```fortran
      SUBROUTINE T(N, SX)
      REAL SX(N)
      R = REAL(SDOT(N, REAL(SX)))
```

生成：`r = f2c::real(F2C_ABI_PROC(sdot)(f2c_arg(n), f2c_arg(f2c::real(sx))));`
—— `f2c::real(sx)` 无重载（`sx` 是数组视图）。

**状态**：已诊断 + 已复现。**修法试过又撤回**，原因见下（R17）。

---

## R17 — `f2c_arg(f2c::ido(...))` 把**生成器对象**交给了被调方

**这是 R14 修法的前置阻塞项，且比 R14 本身更严重。**

**实证**（用**既有**的 `SQRT` 路径，与我的 R14 改动无关）：

```fortran
      R = FSUM( N, SQRT( SX ) )      ! FSUM 的哑元是数组
```

生成：`F2C_ABI_PROC(fsum)(f2c_arg(n), f2c_arg(f2c::ido(1, 4, [&](int _i){ return std::sqrt(sx[(_i-1)]); })));`

| | 输出 |
| --- | --- |
| gfortran | `10.0000` |
| deepf2c 生成程序 | **`0.0000`** |

**机制**（`src/runtime/common.h:945` 起）：`f2c_arg` 有两条路径——

```cpp
// 有 data() 的（f2c::arr / slice_proxy …）→ 取数据指针   ✔
// 没有的 → 取这个临时对象自身的地址
template<... !f2c_has_data_ptr<D> ...> inline void* f2c_arg(T&& val) {
    return const_cast<void*>(&val);        // ← implied_do 没有 data()
}
```

而 `implied_do`（`f2c_implied_do.h:47`）是**惰性生成器**：只有 `for_each(Visitor)`，
没有 `data()`/`capacity()`。于是交给被调方的是**生成器对象自己的地址**，被调方
按数组去读它 → 全错。

**为什么没在语料里爆出来**：`f2c::sum(ido(...))` 会**编译不过**（`sum` 要 `data()`
/`capacity()`），所以在被构建的语料里，这个形状此前都是**响亮的编译失败**。
R14 的 4 处 `REAL(SX)` 恰好是**传给 `DSDOT` 的实参**（`REAL(DSDOT(N, REAL(SX), …))`），
一旦 R14 改成走 ido，它们就会从"编译失败"变成"**编译通过但静默算错**"。

**这正是本项目反复要挖的那类转换**（响亮失败 → 静默错值），所以**试过的 R14 修法
已撤回**（`git checkout src/lowering/expr_hir.py`）。

**R14 的正确修法必须先解决 R17**，二选一：

1. 给 `implied_do` 一个**物化**路径：调用点遇到 `ido` 实参时先 `to_arr()`
   落到 `f2c::arr`（拥有所有权、有 `data()`），再 `f2c_arg`。
   （`expr_hir` 里对"有界切片"已有同类物化先例：`to_arr()`。）
2. 让 `f2c_arg` **识别** `implied_do` 并拒绝/物化，使其不能静默取错指针。

方向 1 更贴近既有机制（切片物化），且能同时修好 `SQRT(SX)` 作为实参这条既有缺陷。

**红测试**：`tests/unit/test_elemental_conversion_intrinsic.py` **已就位**（按语料形状：
`REAL/DBLE` 数组实参传给数组哑元，与 gfortran 比**打印值**）——它对 R14 是红的，
且修好 R17 之前**不该**变绿。另需补一条 `SQRT(SX)` 作为实参的用例（R17 的独立证据）。

**性质**：**既有缺陷**，非本轮引入；但它是 R14 的前提。

### R8 的独立验证（含一处措辞纠正）

早先我用"`sblat2.f` 转译后 0 错误"作为 R8 有效的证据 —— **那不是 R8 的证据**：
单独转 `sblat2.f` 时输入里**没有** `TESTING/LIN/chkxer.f`，也就**没有孪生声明可撞**，
所以那次编译本来就不涉及 R8 的机制。

真正能验证 R8 的实验是把两者放一起（`sblat2.f` 在 :3316 定义了自己的 `CHKXER`、
:3388 `XERBLA`，正是该形状）：

```
$ run_pipeline.py <sblat2.f + TESTING/LIN/chkxer.f>
$ grep '#include' out/sblat2.cpp
  #include "runtime/common.h"
  #include "runtime/abi_mangle.h"
  #include "common_blocks.h"
  #include "sblat2.h"          ← 没有 TESTING/LIN/chkxer.h ✔
$ g++ -fsyntax-only out/sblat2.cpp
  0 条 error
```

第 28 行的 `#include "TESTING/LIN/chkxer.h"` 已经消失 —— 那是 R8 的修法在起作用。

---

## 本轮之后仍需重跑才能确定的类别

`baseline.log` 生成于 **23:16**、overlay 生成于 **22:16**，**都早于 R8（23:30）**。
所以下列类别**必须先重跑 edd** 才知道还剩多少：

| 类别 | log 中条数 | 判断 |
| --- | --- | --- |
| `default argument given for parameter N of 'void chkxer_…'` | 100+ | R8 大概率已修（正是它针对的形状），待确认 |
| `no matching function for call to 'read(f2c_i8&, int)'` | 15 | **R9 已修** |
| `invalid conversion from 'int' to 'const char*'` | 15 | **R9 已修**（同站点的第二条诊断） |
| `request for member 'data' in 'sa'` | 16 | R12，待修 |
| `real(f2c::arr<double, 1>&)` | 4 | R14，待修 |
| `conflicting declaration of C function '… sdiff_'` | 6 | R13，待确认 |
| `no match for 'operator='/'operator+'` on `f2c_cN` | 7 | **R11 已修** |
| `'__la_xisnan_MOD_sisnan' was not declared` 等 | 288 | R5，待修（最大类别） |
| `'ssafmin' was not declared` | — | R6，待修 |

### R5 复现与修法（已可执行，待门禁通过后落地）

**精确复现**（用 `test_lapack_shapes_red.py:277` 的夹具，四个文件一起转）：

```
usenan.cpp:10:  #include "SRC/sisnan.h"                            ← 普通 external 的头
usenan.cpp:19:  F2C_ABI_MODULE(la_xisnan, sisnan)(f2c_arg(temp));  ← 模块拼写
$ g++ -fsyntax-only usenan.cpp
error: '__la_xisnan_MOD_sisnan' was not declared in this scope
```

调用点与包含**各选了一个 SISNAN**，所以调用没有声明。这就是 288 行的来源。

**修法**：`usenan.f` 里 `EXTERNAL SISNAN` 是**显式声明**，按 F2018 该名字指外部过程
（除非该模块被 use-associated，而这里没有）。所以**显式 EXTERNAL 必须压过
`module_proc_map`** —— 那张表是全局的 name→module 映射，无法表达"两个过程同名"，
不该为被显式声明为 external 的名字作答。

主改点（`src/lowering/expr_hir.py: _module_owner_for`），在回退到扁平表**之前**：

```python
    # 该 unit 显式声明为 EXTERNAL 的名字不得由 module_proc_map 作答：
    # 后者是全局 name→module 表，装不下"两个过程同名"，而显式 EXTERNAL
    # 按 F2018 就指外部过程。lookup_current 只看本单元自己的作用域。
    _sym = ctx.global_symbols.lookup_current(name) if ctx.global_symbols else None
    if _sym is not None and getattr(_sym, 'is_external', False):
        return ""
    return ctx.module_proc_map.get(resolve_rename(name, ctx), "")
```

配对改点（`src/passes/forward_decls.py:189`）：同一个判断，`mod_name` 传 `""`，
否则调用点与前向声明又会各说各话（**两端必须一起改**，这是 R5 的原始机制）。

**验收**：把 `test_lapack_shapes_red.py` 的 shape 3 从 `xfail(strict)` 转正，
不需要新写测试。**另需确认**：`lookup_current` 走的是本单元作用域，
所以这个改动**顺带**对 R12 的跨单元泄漏免疫（不是修它，但不会被它带偏）。

⚠️ **风险**：这是核心名字解析，影响面 288 行错误。必须小步：先只改 `_module_owner_for`
一处 → 转正 xfail 测试 → 跑门禁，确认 NASTRAN/MYSTRAN 不回归，再改 forward_decls 那端。

---

## 贯穿性主线：三处"按名字索引的表"都假设了名字唯一，语料在 102 处违反

R8、R12、R5 看着是三个 bug，实测是**同一个错误假设的三次重复**：

| 项 | 被名字索引的表 | 键 | 语料事实 |
| --- | --- | --- | --- |
| R8 | `func_def_file` | 过程名 → **一个**文件 | 同文件自带的 `CHKXER` 与 `TESTING/LIN` 的另一份同名 |
| R12 | 符号表单元作用域 `_unit_scope` | 单元名 → **一张**作用域 | `check1` 在 8 个文件里 |
| R5 | `module_proc_map` | 过程名 → **一个**模块 | `SISNAN` 既是 external 又是模块过程 |

**实测语料规模**（`benchmarks/lapack`，3612 个文件 / 3338 个单元）：

```
cross-file duplicate unit names: 102
  xerbla   in 9 files      chkxer  in 9 files
  header   in 8 files      check1  in 8 files
  check2   in 8 files      stest   in 8 files
  stest1   in 8 files      itest1  in 8 files
  schk1..schk6, smake  in 4 files each
```

**这正是这些缺陷反复出现在 BLAS/TESTING 的原因**：那 24 个 `?blat?` 测试驱动
是**同构**的（每个都自带 `HEADER`/`CHECK1`/`CHECK2`/`STEST`/`XERBLA`/`CHKXER`），
所以"名字唯一"的假设在那里被违反得最密集。

**方法论含义**：修这类缺陷时，**"这个名字在本语料里唯一吗"必须是一个被问出来的问题**，
而不是默认成立。我的 R12 探针数次"通过"就是因为夹具只有一个文件
（见 [determinism-needs-independent-samples] 的同源教训）。

**因此 R12 的修法（按 (文件, 单元名) 建作用域键）优先级上调**：它不是修 16 处
`sa.data()`，而是拔掉这一类里最深的一根。R8 已修、R5 有方案，R12 是剩下那根。

### R12 的可执行改法（向后兼容，等 edd 跑完再落地）

**调用点形状实测**（`grep set_current_unit`，共 75 处）：

| 实参 | 处数 | 说明 |
| --- | --- | --- |
| `None` | 25 | 复位/清除当前单元 —— **无需改** |
| `hu.name.lower()` | 16 | **`hu` 在手**，可顺带传 `hu.file_id` |
| `uname` / `unit_name` / `saved…` 等 | 34 | 字符串形式，多为复位或降级；文件上下文已建立 |

**改法（不破坏 MYSTRAN 的 H007 累积需求）**：注册时**同时**建两张索引 ——
精确键 `(file_id, unit_name)` 与今天的合并键 `unit_name`：

```python
enter_scope(unit_name, file_id=None)
    # 精确：self._unit_scope[(file_id, name)] = scope      （file_id 给定时）
    # 合并：self._unit_scope_merged.setdefault(name, {}).update(...)  ← 今天的行为
set_current_unit(unit_name, host_name=None, file_id=None)
    # file_id 给定 → 用精确作用域；省略 → 用合并作用域（**即今天的行为**）
```

于是：

- **16 处** 传 `hu.name.lower()` 的改为传 `file_id=hu.file_id` → 拿到精确作用域
  （其中包括 ABI 分类器那处，正是 R12 症状的现场）。
- **其余 59 处** 一字不改，行为与今天**逐位相同** → MYSTRAN 的 H007 不可能因此回归。
- **增量可验证**：先只改分类器那一处 → 跑 R12 红测试转绿 → 跑门禁确认
  MYSTRAN 不回归，再逐步把其余 15 处切过去。

**为什么这是"拔根"而不是"补症状"**：R12 的症状是 16 处 `sa.data()`，但按实测
**102 个跨文件重名单元**，同一个错误假设还会以别的形式冒出来。精确作用域是
"名字不唯一"这个事实的正确表达。

⚠️ **纪律**：`edd_loop.py` 自身调用 gitguard（关键路径含 `src/`、`tests/`），
**跑动期间改这两个目录会让本轮 edd 失败** —— 与门禁同一条纪律。

---

## 本轮 edd（提交 `97af508b` 之后）：错误 450 → 44 行，剩 4 个根因

`python3 scripts_v2/edd_loop.py allcpp --mode release -c f2c_lapack.json`
（提交 `97af508b`，冻结树）结果：

| 阶段 | 结果 |
| --- | --- |
| 转译 | `6794 / 6794 files have .cpp`，`pipeline.log` 0 错误 |
| overlay | 10067 文件；3427 处 Fortran 引用指向 `.cpp` |
| baseline 构建 | **`StemState.BUILD` → aborting** |

**消失的类别**（证明前几轮修复生效）：

| 类别 | 修前条数 | 现在 |
| --- | --- | --- |
| `default argument given … chkxer_/xerbla_/schk*` | 100+ | **0**（R8） |
| `no matching function for call to 'read(f2c_i8&, int)'` | 15 | **0**（R9） |
| `invalid conversion from 'int' to 'const char*'` | 15 | **0**（R9） |
| `no match for 'operator='/'operator+'` on `f2c_c16`←`f2c_c32` | 7 | **0**（R11） |
| `'__la_xisnan_MOD_sisnan' was not declared` 等（R5 类） | 288 | **0** |
| `'ssafmin' was not declared` | — | **0** |

**剩余 44 行，集中在 9 个文件（`?blat1`/`zblat2`/`zblat3`，各有 `_64` 与非 `_64` 两份），4 个根因**：

| 根因 | 条数 | 状态 |
| --- | --- | --- |
| **R12** `request for member 'data' in 'sa'` | 16 | 红测试+夹具已备、改法已设计 |
| **R15** `redefinition of MAIN__` + `return-statement with a value` | 12 | 已见证据，最小 arrange 未找到 |
| **R16** `ambiguous overload`（`operator=` c16←i8、`operator\|\|` l8/l4） | 12 | 根因已定位（见下） |
| **R14** `real(f2c::arr<double,1>&)` | 4 | 已复现 |

---

## R15 — 文件最后一个单元的体被发成第二个 `MAIN__`

**症状**（`zblat1.cpp`，12 条 = 3 组 × 4 文件）：

```
zblat1.cpp:1385:6: error: redefinition of 'void MAIN__()'
zblat1.cpp:1389:12: error: return-statement with a value, in function returning 'void'
zblat1.cpp:1399:27: error: redefinition of 'int main(int, char**)'
```

`zblat1.f` 只有一个 `PROGRAM ZBLAT1`，但生成的 `.cpp` 里 `void MAIN__()` 出现**两次**，
且 `int main` 也两次。第二个 `MAIN__`（1385）的体是：

```cpp
void MAIN__() {
    f2c_r4 dxvals = {0};
    f2c_r4 x = {0};
    dxvals = x;
    return 0;          // ← void 里 return 0，即那条 return-statement 报错
}
```

**它来自 `zblat1.f` 末尾的 CONTAINS 子函数**：

```fortran
      RETURN
      CONTAINS
      DOUBLE PRECISION FUNCTION DXVALS(XX,K)     ! zblat1.f:1090
      ...
      DXVALS = X
      RETURN
      END
      END
```

`DXVALS` 是 `ZB1NRM2` 的内部函数，**没有**出现在 `F2C_ABI_PROC(...)` 名单里，
却以 `MAIN__` 的名字发射了一遍。注意生成体里的类型是 `f2c_r4`，而源里是
`DOUBLE PRECISION` —— 类型也丢了。

**已排除的假设**（都做了夹具，均**不触发**）：

1. 单纯"函数是文件末尾"（`PROGRAM` + 末尾 `DOUBLE PRECISION FUNCTION`）→ 正确发射。
2. `CONTAINS` 子函数（`SUBROUTINE OUTER` + `CONTAINS FUNCTION INNER`）→
   `INNER` 干脆**不发射**（另一种缺陷），`MAIN__` 只有一个。

所以触发条件还要别的成分（`ZB1NRM2` 的 `PARAMETER`/`INTRINSIC HUGE`/多处 `RETURN`？）。
**红测试可直接用真实文件** `benchmarks/lapack/BLAS/TESTING/zblat1.f` 作 fixture
（该缺陷就是"这个文件产出两个 `MAIN__`"），不必等 arrange 找齐。

---

## R16 — 复数/逻辑类型的 `operator=` 与 `operator||` 二义

**根因（已定位）**：`f2c_c16` 只声明了

```cpp
f2c_c16& operator=(f2c_r8 v);   // common.h:183
f2c_c16& operator=(int   v);    // common.h:184
```

赋一个 `long int` 时，两者都需**一次转换**（`long→double` 与 `long→int`），
**等秩 → 二义**；字面量 `0` 同理。`f2c_c8` 更甚（三个重载 `f2c_r4`/`f2c_r8`/`int`
**全是转换**，任何算术类型都二义）。

行 5306 报的是 `‘f2c_c16’ and ‘long int’`（**甚至连复数都不是**）——说明同一行上
还叠了别的类型问题。

`operator||` 同理：`f2c_l8 || f2c_l4` 对
`operator||(f2c_l8, f2c_l8)` 与 `operator||(f2c_l8, bool)` 都需一次转换
（`f2c_l4→f2c_l8` / `f2c_l4→bool`），等秩 → 二义。只有 `?blat3` 的 `_64` 变体命中，
因为那里 `f2c_l8` 与 `f2c_l4` 相遇。

**修法方向**（与 R7 同类，属 runtime 头文件自包含修复）：

- `operator=` 用**模板 + 约束**（或给整型宽度补非模板精确重载），使
  `T=整数` 走一条**非转换**路径，消掉等秩。
- `operator||`/`&&` 对 `(l8, l4)` 补一个精确重载，或同样改模板。

**修法（已落地）**：`src/runtime/common.h` 两处，都是"给出精确匹配，让所有转换项出局"。

1. **整数赋值**：给 `f2c_c16` 与 `f2c_c8` 各加一个 `std::enable_if_t<
   std::is_integral<I>>` 的 `operator=` 模板。模板推导出确切类型 → 转换序列是
   **恒等** → 严格优于两个非模板候选（它们从 `long` 出发都要一次转换）。
   约束成整型是必要的：`REAL*16`（`f2c_r16`）的赋值必须继续走 `f2c_r8`
   重载，不能被这个模板静默截断。
2. **混合宽度逻辑**：给 `f2c_l8` 补 `(l8, l4)` 与 `(l4, l8)` 的 `&&`/`||`
   精确重载，返回**较宽**的 `f2c_l8`（链式 `a || b || c` 留在 l8）。

**编译器候选清单（不是我推理的重载排名）**——`f2c_l8 || f2c_l4` 的二义来自：

```
candidate: 'operator||(bool, bool)' (built-in)      ← `||` 走语境转换到 bool，
                                                      两个类型都声明了 explicit operator bool
candidate: 'f2c_l8 operator||(f2c_l8, bool)'        ← l4→bool 一次转换
candidate: 'f2c_l4 operator||(bool, f2c_l4)'        ← l8→bool 一次转换
```

三者都无法胜过彼此，故二义。

**红测试**：`tests/unit/test_runtime_complex_int_assign.py` —— 直接对 runtime 头
写一个小 TU，**编译并校验数值**（不是只编译）：整数赋值必须得到 `(n, 0)`，
`F||F` 为假、其余为真（`&&`/`||` 两个方向都测）。只编译的话，"加了转换但截断"
或"设了虚部"这类错误会溜过去 —— 对数值 runtime 而言那才是要紧的失败模式。

**两处我自己犯的测试错误**（都被"校验数值"挡住，说明这个断言选对了）：
初版把 `z16=0` 的断言写成 `==7.0`（前一次赋值的残值）；第二版把**值为假**的
`F||F` 直接 AND 进 `ok`，于是 `ok` 必然为假。两者都靠打印真值定位，不是靠猜。

**验证**：真实语料 `zblat3.cpp` / `cblat3.cpp` / `zblat2.cpp`（原共 12 条 ambiguous）
现均 **0 错误**。

⚠️ **覆盖面说明（诚实标注）**：`baseline.log` 里这几条**只出现在 `_64`（ILP64）
变体**，而上面那次验证跑的是**非 `_64`**（默认 `-i4`）—— 该产物里原本就没有这些
错误。所以这 12 条要由**门禁 / 下一次 edd** 才算真正验过；`_64` 下 `f2c_l8` 与
`f2c_l4` 才是不同宽度（默认构建里两者都是 f2c_l4）。

**状态**：✔ 已修（12 条），待 `_64` 路径复核。


### 门禁记录：R12 重做 + R16 之后（提交 `97bcebb1`）

| TEST | 内容 | 状态 |
| --- | --- | --- |
| 1 | 最小复现案例回归 | ✔ PASS（**上次在此被否决**，2 DIFF） |
| 2 | 效率复现案例现状 | ✔ PASS |
| 3 | NASTRAN95 all-C++（1846 文件） | ✔ PASS |
| 4 | MYSTRAN 流程 all-C++（1964 文件） | ✔ PASS |

**ALL TESTS PASSED (4 passed, 0 failed, 0 status-only)**

**R12 两次尝试的对比（值得记住的一条）**：

| | 第一次 | 第二次 |
| --- | --- | --- |
| 改动 | 只改**读**侧（own 作用域） | 读 + **写**侧一起（加 `lookup_own` 与声明路径的 `file_id`） |
| 验证 | `?blat1` 四驱动（**各有自己的声明**） | 四驱动 + **两个 e2e_multi 夹具**（只走 USE 导入那条路） |
| 门禁 TEST 1 | ✘ 2 DIFF ×4 配置 | ✔ PASS |

第一次失败的不是"改得不够多"，而是**验证的样本不够独立**：四个同构驱动的
声明路径完全一样，测不出"USE 导入的名字"那条路。缺的样本恰好就在仓库里
（`e2e_multi` 两个夹具，且都在 `todo_v2.yml` 的未修列表上）——
**先跑门禁再下结论**，比我自己挑样本更可靠。


---

## R12 第二次回退：它与「假定大小数组」的声明侧不一致

**edd 第 3 轮的否决**：错误 **44 → 531 行**，新增大类
`'a'/'aa'/'as'/'rj'/'ri' cannot be used as a function`（共 **507** 条）。

**归因**（这次基准取对了 —— 第一次我误取 `5cd59431^`，那其实就是 R12 本身，对照无效）：

| 版本 | 多文件集（`BLAS/TESTING/*.f` → `sblat2.cpp`）编译错误 |
| --- | --- |
| `7ea6f6e4`（无 R12，有 R16） | **0** |
| `5cd59431`（R12 重做） | **37** |

产物 diff 只有一处形状，却横跨全文件：

```cpp
// 无 R12（两侧一致）
f2c_r4* a = static_cast<f2c_r4*>(_p_a);      // 声明：裸指针
a[((j-1))*((1)*(nmax)) + ((i-1))] = ...;     // 使用：扁平下标

// 有 R12（两侧打架）
f2c_r4* a = static_cast<f2c_r4*>(_p_a);      // 声明：仍是裸指针
a(i, j) = ...;                               // 使用：数组类索引 → 507 条编译错误
```

**根因**：`src/abi/calling.py:219` 对假定大小数组**有意**发射裸指针：

```python
# Assumed-size arrays → raw pointer cast (no f2c::arr wrapper).
if getattr(p.type, 'is_assumed_size', False):
    deref_lines.append(f"{elem_type}* {safe_pname} = static_cast<{elem_type}*>({vname});")
```

`SMAKE` 的哑元是 `REAL A( NMAX, * )`（sblat2.f:30，假定大小最后维）。R12 之前，
使用侧解析到的声明让索引走**扁平**路径，于是与指针声明"碰巧"一致；
R12 之后使用侧解析到**本文件自己的** `A(NMAX,*)`，索引改走 `operator()`，
而声明侧没变 → 两侧不一致。

**结论**：R12 的"文件限定作用域"方向是对的（它确实修掉了 16 条 `sa.data()`），
但它**改变的是全局的名字解析**，凡是有"声明侧与使用侧各自独立决策"的地方都会暴露
新的不一致。本轮又抓到一处。**已第二次回退**（回到 `7ea6f6e4` 的 src，保留 R16），
红测试重新标 `xfail(strict)`。

**给下一次修的人**：R12 不能只改符号表 —— 必须同时检查/统一
`_emit_array_derefs`（声明侧）与数组索引降级（使用侧）对**假定大小**形态的判定。
两处对 `is_assumed_size` 的处理必须一起定，否则修好一处就在另一处炸。

---

## edd 第 4 轮（树 = `7ea6f6e4`，R12 已回退、R16 在内）：32 行，3 个根因

```
total error lines: 32
  16  request for member 'data' in 'sa'                  → R12（两次尝试两次回退）
  12  redefinition of 'void MAIN__()' / int main /       → R15（第二个 MAIN__）
      return-statement with a value
   4  no matching function for call to 'real(f2c::arr<double, 1>&)'  → R14（受阻于 R17）
```

**误差收敛轨迹**：450 → 44 →（R12 回归 531，已回退）→ **32**。

**已修复并过门禁**：R8（同文件自带过程的孪生声明）· R9（`FMT=<标签>`）·
R11（`COMPLEX*N` 的 kind）· R16（runtime 整数→复数赋值、混合宽度逻辑运算符）。

**剩余三个根因的性质**（都不是"改一行"）：

| 根因 | 为什么难 |
| --- | --- |
| R12 | 方向对但**爆炸半径 = 全局名字解析**：两次尝试分别打坏 USE 导入的名字与假定大小数组。修它必须**同时统一声明侧与使用侧**对 `is_assumed_size` 的判定（`_emit_array_derefs` 与索引降级）。 |
| R15 | 已确证"文件末尾 CONTAINS 子函数的体被发成第二个 `MAIN__`"（`zblat1.f` 的 `DXVALS`，含类型也丢了），但两次最小 arrange（末尾函数 / CONTAINS 子函数）都**不触发**，还缺一个成分。 |
| R14 | 修它会让语料的 `DSDOT(N, REAL(SX), …)` 从"编译失败"变成"静默错值"，因为 R17：`f2c_arg(f2c::ido(...))` 把**生成器对象的地址**交给被调方。必须先给 `implied_do` 一条物化路径（`to_arr()` 先例在 `expr_hir.py:3105`）。 |

**方法论收获（本批最重要的产出）**：R8/R12/R5 是**同一个错误假设的三次重复**——
"名字是唯一的"。实测 `benchmarks/lapack` 有 **102 个跨文件重名单元**（`xerbla` 9 个文件、
`header`/`check1`/`check2`/`stest`/`itest1` 各 8 个），24 个 `?blat?` 驱动是同构的，
所以这个假设在那里被违反得最密集。


---

## R15 — `END IF` 结束整个单元，尾部语句泄漏成第二个 `MAIN__`（12 条）

**症状**：`zblat1.cpp:1385: redefinition of 'void MAIN__()'` + `int main` 重复 +
`return-statement with a value, in function returning 'void'`（12 条 = 3 组 × 4 文件）。

**最小复现**（PROGRAM + FUNCTION + CONTAINS 子函数，子函数体里一个普通 `IF` 块）：
`zblat1.f` 的 `ZB1NRM2` → `CONTAINS` → `DOUBLE PRECISION FUNCTION DXVALS`，其体含
`IF / ELSE IF / END IF`。parse.json 里多出一个
`UNIT Program 'implied_program' nbody=2`，体正是 `DXVALS = X` 与 `RETURN`
**（`END IF` 之后的语句）** → 发射时按主程序命名为 `MAIN__`。

**两个独立缺陷**（都修了，缺一不可）：

| # | 位置 | 问题 |
| --- | --- | --- |
| 1 | `_parse_one_contained` | 判断"类型前缀 + FUNCTION"时**只看紧跟类型词的第一个 token**。`DOUBLE PRECISION FUNCTION` 里 `DOUBLE` 后面是 `PRECISION`，于是被判定为**不是函数** → 整个子函数被**逐行跳过**，体泄漏进外层单元。 |
| 2 | `_parse_contains_section` | 循环里 `match(KEYWORD,"END")` 会匹配 **`END IF`** → 在第一个 `END IF` 处**截断 CONTAINS 段**。 |

**修法**：新增模块级权威 `_BLOCK_END_KEYWORDS`（`IF`/`DO`/`SELECT`/`WHERE`/
`FORALL`/`BLOCK`/`ASSOCIATE`/`CRITICAL`/`INTERFACE`/`TYPE`/`ENUM`/`TEAM`/`PROCEDURE`），
三处共用：`_parse_unit_end`（构造结束 ≠ 单元结束）、`_parse_contains_section`
（构造结束 ≠ 段结束）、`_parse_module_end`（原本自带一份同样的清单，
现改为共用，消除第二份抄写）。缺陷 1 改为**扫描**类型前缀（容许 `PRECISION`/
`COMPLEX`）后再判断 `FUNCTION`。

**红测试**：`tests/unit/test_contains_child_end_if.py` —— 断言生成单元里
**`void MAIN__()` 恰好出现一次**（结构性断言，即使泄漏体恰好也能编译也能抓到），
并与 gfortran 比对打印值。

**验证**：
- 真实 `zblat1.f`/`dblat1.f`：`MAIN__` 计数 **2 → 1**
- **整个 `BLAS/TESTING` 集**（13 个 .cpp，非同构样本）：错误 **10 条**（余下为 R14/其他根因）
- 全量单测 **1357 passed, 6 xfailed, 0 failed**


### 门禁记录：R15 之后（提交 `492f3cc8`）

| TEST | 内容 | 状态 |
| --- | --- | --- |
| 1 | 最小复现案例回归 | ✔ PASS |
| 2 | 效率复现案例现状 | ✔ PASS |
| 3 | NASTRAN95 all-C++（1846 文件） | ✔ PASS |
| 4 | MYSTRAN 流程 all-C++（1964 文件） | ✔ PASS |

**ALL TESTS PASSED (4 passed, 0 failed, 0 status-only)**

**R15 与前两次 R12 的对比（说明"修在根因上"的差别）**：

| | R12（回退两次） | R15（一次通过） |
| --- | --- | --- |
| 改动性质 | 换掉一个**全局假设**（名字解析） | 修**两个局部判定**（`END` 后跟什么、类型前缀几个词） |
| 验证 | 四个同构驱动（不够） | 整个 `BLAS/TESTING` 集 + 全量单测 |
| 门禁 | ✘ 两次 | ✔ 一次 |

教训不是"小改就好"，而是：**当一个改动换掉全局假设时，必须把它的下游一致性一起处理**
（R12 的两次失败都是"声明侧与使用侧各自决策"的下游没跟上）。


---

## edd 第 5 轮（树含 R15）：**20 行**，仅余 2 个根因

```
total error lines: 20
  16  request for member 'data' in 'sa'                     → R12
   4  no matching function for call to 'real(f2c::arr<double, 1>&)'  → R14（受阻于 R17）
```

**收敛轨迹：450 → 44 → 32 → 20。** R15 的 12 条已消失。

### R12 的关键新线索：使用侧**本已**正确处理假定大小

`_lower_array_ref`（`src/lowering/expr_hir.py`）的注释写明了正确规则：

> an assumed-size host dummy is a raw pointer (T*), so the element access must
> be C-style `[]` (flat, lower-bound-adjusted), never `f2c::arr operator()`.
> … ``a(imid, i)`` on the host's assumed-size dummy emitted as a call).

**所以 R12 第二次失败的耦合点不在"使用侧缺判据"**，而在**它解析到的符号变了**：
R12 之后使用侧解析到**本文件自己的** `A(NMAX,*)` 符号，而该符号的
`is_dummy` / `is_assumed_size` 属性与它此前解析到的那个不同，
于是 `_lower_array_ref` 走了 `operator()` 分支。

**这把 R12 的修复面从"统一两处判定"缩小到"符号归属"一处** —— 下一步应做的是：
让使用侧与声明侧**解析到同一个符号**（或让两处对"这个符号是不是假定大小哑元"
给出同一答案），而不是去改判定规则本身。

### R17 的修复位置（R14 的前置）

`f2c_arg(f2c::ido(...))` 走的是 `src/abi/call_lowering.py: wrap_call_arg` 的
**非命名变量**分支（`implied_do` 是表达式，ABI 分类为 `literal`），最终
`CppF2CArg` → `f2c_arg` 的 `&val` 重载（`implied_do` 没有 `data()`）。
物化已被运行时支持：`src/runtime/array_v2.h:471` 的
`arr& operator=(const implied_do<Func>&)`。缺的是在**实参位置**建一个
`f2c::arr<T,N>` 临时量再传——`extra_stmts` 通道正是为此存在。


### R12 机制完全定位：`is_param` 是唯一的开关

追到底了。`src/lowering/expr_hir.py` 的降级链：

```
_lower_array_ref
  sym = ctx.global_symbols.get(name)                       ← R12 改变了这里的答案
  is_param = _is_unit_param(name, ctx) or sym.is_dummy
  cstyle = _lower_cstyle_ref(name, indices, sym, ctx, safe_name, is_param)
              └─ if not _use_cstyle_subscript(sym, is_param, name, ctx): return None
                                                                  ↓ None 落回
                                                        CppFortranArrayRef → a(i,j)
```

而 `_use_cstyle_subscript` 的**最后一行**：

```python
return (_cpp_t is None
        or (_has_name and not _is_ptr_array)
        or (isinstance(_cpp_t, _CAT) and is_param))      # ← is_param 为真必然 True
```

**`is_param` 为真 ⇒ 必然走 C 风格扁平 `a[...]`**，与假定大小一致。
所以那 507 条错误里 `a(i,j)` 的产生，唯一原因就是 **`is_param` 变成了 False**
（`_is_unit_param` 与 `sym.is_dummy` 双双为假）。

**结论（比上一版更收窄）**：R12 的修复点**不是**改判定规则（规则本来就是对的），
而是让**使用侧解析到与声明侧同一个符号**——`sym.is_dummy` 是符号属性，
R12 让 `gs.get(name)` 换了答案，属性随之翻转。
下一步应验证：R12 版本下 SMAKE 里 `a` 的 `gs.get` 命中的到底是什么符号
（很可能是**另一个文件同名单元**的 `a`，其 `is_dummy=False`），
若是，则 R12 的正确形态是"**局部符号优先，但 USE 导入/宿主/外层作用域仍须可达**"，
而不是"只认 own 作用域"。


### R12 探针实测：同名**程序单元**也声明了 `a`

在 `sblat2.f + sblat3.f` 集合上探针 `declare_current`，`a` 的声明分布：

```
unit='sblat2'  is_dummy=False      ← PROGRAM SBLAT2 里的一个局部数组 a
unit='smake'   is_dummy=True       ← SMAKE 的哑元 A(NMAX,*)（正确）
unit='schk1'..'schk6','smmch','schke'  is_dummy=True/False
```

**两个事实**：

1. `smake` 自己的 `a` **正确地**带 `is_dummy=True` —— 所以当前树里
   `is_param=True` → C 风格扁平 `a[...]` → 编译通过。
2. **同名程序单元 `sblat2` 也声明了一个 `a`（`is_dummy=False`）**。今天它俩在
   不同作用域（`'smake'` vs `'sblat2'`），所以不冲突。

**这解释了 R12 第二次为何失败**：R12 改变了 `gs.get('a')` 的答案，
使 smake 体内该查询命中了**另一个单元的 `a`**（`is_dummy=False`）→
`is_param=False` → `_use_cstyle_subscript` 返回 False → 落回
`CppFortranArrayRef` → `a(i,j)` → 507 条错误。

**下一步该验的**（未做，留给后续）：R12 版本下在 smake 体内打印
`gs.get('a')` 命中的单元归属。若确为 `sblat2`，则 R12 的正确形态是
"**本单元符号优先，但必须保证当前单元的符号确实在表内**"，
而不是"只认 own 作用域"——即 R12 需要在**写入侧**保证每个单元的 dummy
都落进它自己的作用域（本轮已做），并**验证读取时的当前单元与写入时一致**。


### R12 完整定位：第三个读写不对称点 —— **降级阶段进入单元时没带 file_id**

隔离 worktree（`97bcebb1`）上的探针给出了确凿答案。在**整个 `BLAS/TESTING` 集合**下：

```
DBG arrayref a: unit='smake' file=None dummy=False cpp=CppArrayType   ×29
```

**`file=None`** —— 降级期间符号表的"当前文件"是 None，于是 `_own_scope=None`，
`lookup_current` 回落到**合并作用域**，取到的是**别的单元那个非哑元 `a`**。
（单文件时同一位置打印 `dummy=True`、`sym_is_same=True`，所以单文件全部正常。）

**缺失点**（`src/passes/lower_to_cppir.py`）：

| 位置 | 调用 | 问题 |
| --- | --- | --- |
| `:2628` `_enter_child_context` | `set_current_unit(c_name, host_name=…)` | 进入 CONTAINS 子程序时**没带 `file_id`** |

`ctx.file_id` 在该 pass 里已经就位（`:722` `file_id=cur_file_id`），
所以这是**纯粹的遗漏**，不是设计冲突。

**R12 的读写不对称点共三处**，前两处已在第二次实现里补上，这一处是最后一处：

1. `symbol_collector` 的声明/属性路径（已补）
2. `call_abi_classifier` 的分类路径（已补）
3. **`lower_to_cppir` 的降级进入路径（漏了）** ← 本次定位

**这解释了 R12 两次失败的完整图景**：第一次只补了 0 处（只改读侧语义），
第二次补了 1、2 但漏了 3，于是"进入 smake 体内做降级"时文件上下文丢失 →
`is_param=False` → `a(i,j)` → 507 条错误。

**下一次实现 R12 的清单**：三处一起补 file_id，再用三类夹具验证
（R12 红测试 + 两个 e2e_multi 夹具 + **整个 `BLAS/TESTING` 集**）。


---

## R12 第三次尝试：**同样失败**，且第三次的破坏面与第二次不同

按上一节定位的"三处读写不对称点"全部补齐（`symbol_collector`、`call_abi_classifier`、
`module_use_pass`、**以及 `lower_to_cppir` 的单元进入点**——含主进入路径
`set_current_unit(...)` 在 `_current_file_id` 赋值**之前**调用的顺序错误），
单测 `test_same_named_unit_scope.py` **通过**，但整个 `BLAS/TESTING` 集：

| 版本 | `BLAS/TESTING` 总错误 |
| --- | --- |
| 回退态（HEAD） | **10** |
| R12 v1（只改读侧） | 被门禁否决（2 DIFF ×4） |
| R12 v2（读+写侧） | 507 条（`a(i,j)` on raw pointer） |
| **R12 v3（补全三处 file_id）** | **300 条** |

且**错误类别又变了**：

```
5  redeclaration of 'f2c_i4 nout'
1  'sa' was not declared in this scope; did you mean 'sfac'?
1  'ns' was not declared in this scope; did you mean 'n'?
1  'len_' was not declared in this scope; did you mean 'len'?
```

即：**每次补全一处不对称，破坏面就转移到另一处**，且症状各不相同
（第一次是 USE 导入、第二次是假定大小数组、第三次是**声明可见性**）。

### 结论：R12 的这个方向**不应再以"给读侧加文件维度"的形式尝试**

三次尝试、三种不同的破坏机制，是"该假设不可局部替换"的强证据。
`_unit_scope` 的**按名字合并**不是遗留缺陷，而是被多处**依赖**的既有约定：

- 声明侧靠合并避免同名单元互相替换（MYSTRAN 的 H007）
- `_is_unit_param` / `is_dummy` 等属性查询**默认**当前作用域能回答
- 宿主回退、USE 导入、模块过程解析都建立在"合并视图可达"之上

**若将来仍要修 R12**，应当换一个**不改变全局名字解析**的形态，
例如：**只改 `_lower_array_ref` 一处**——当 `is_param` 为假、但该名字在
**本单元的参数列表**（`_is_unit_param`）或**宿主链**中时，仍走 C 风格扁平下标；
即把"是否假定大小哑元"的判断与"符号表解析到谁"**解耦**，
而不是让符号表换答案。这条路不触碰合并作用域，破坏面可控。

**状态**：R12 未修，测试保持 `xfail(strict)`，树 = 门禁验证态（`BLAS/TESTING` 10 条）。


---

## R12 第四次尝试（**纯增量**形态）：仍是无效改动，已回退

**思路（比 v1–v3 克制得多）**：既然 v1–v3 失败都源于改动 `lookup_current` 的**语义**
（以及 `lower_to_cppir` 的单元进入点），这次只做**纯增量**：

- `_qualified_unit_scope[(file_id, unit_name)]` 新表，**只被 `lookup_own` 读取**
- **`lookup_current` 语义一字未动**（仍是合并视图）
- **`lower_to_cppir` 一字未动**
- 只让 ABI 分类器改问 `lookup_own`（该处正是缺陷现场）

**结果**：`BLAS/TESTING` 集 **10 条 —— 与基线完全相同**，即**没有任何回归**
（这是四次尝试里唯一一次不倒退的），但 **R12 本身也没修**：
`cblat1` 仍发 `sa.data()`。

**探针定位了为什么无效**：

```
DBG classify sa: unit='check1' own=SET ownhas=True is_array=True   ×4
```

`check1` 的 own 作用域**存在且含 `sa`**，但拿到的是 **`is_array=True`（数组那个）**。
即使修掉了 `enter_scope` 里"只有第一个文件才创建 qualified 作用域"的 bug
（第二个文件的同名单元此前**根本没有** own 表），结果依旧。

**结论**：`declare_current` 写入 own 表的**时机**与分类器读取时**不是同一个作用域对象**——
声明发生时的 `_own_scope` 与读取时的 `(file_id, unit_name)` 指向不同字典。
要修就得让"当前文件"在**所有声明路径**上都是可靠的，而这又回到 v3 那条路
（会破坏声明可见性）。

**四次尝试、四种不同形态，全部失败。** 这已不是"还没找对改法"，
而是**该方向与现有架构不兼容**的强证据。**已回退，树 = 门禁验证态。**


---

## R17 — 已修：`implied_do` 获得物化访问器（`data()`）

**修法（只动 runtime 头，最小面）**：给 `implied_do` 加一个**物化访问器**：

```cpp
using value_type = std::decay_t<decltype(std::declval<const Func&>()(0))>;
template<typename V = value_type,
         std::enable_if_t<!is_implied_do<std::decay_t<V>>::value, int> = 0>
value_type* data() const {           // 首次调用时物化，返回缓冲区
    if (!_materialized) { _buf.clear();
        for_each([&](auto&& v){ _buf.push_back(static_cast<value_type>(v)); });
        _materialized = true; }
    return _buf.data();
}
```

**为什么这样就够**：`f2c_arg` 用 `f2c_has_data_ptr<T>` 分流——它检测的正是
"有 `data()` 成员且返回指针"。所以 `f2c_arg(f2c::ido(...))` 从此走**数据指针**分支，
交给被调方的是**生成器的缓冲区**而不是**生成器对象本身**。

嵌套展开（lambda 返回另一个 `implied_do`）被 SFINAE 排除：其叶子是内层生成器的值，
一层缓冲的布局是错的，那样会静默编造结构——保持旧的 `&val` 行为更好。

**验证**：`tests/unit/test_elemental_conversion_intrinsic.py::
test_an_elemental_expansion_passed_as_a_call_argument` 由 `xfail` 转 **PASS**
（该测试与 gfortran 比对打印值：`FSUM(N, SQRT(SX))` = 10.0000）。
全量单测 **1358 passed, 5 xfailed, 0 failed**。

**R14 回退说明**：把 `REAL/DBLE/SNGL` 加入逐元素路径后**编译通过但值错**
（35.3750 vs gfortran 130.0000）——即把"响亮的编译错误"变成"静默错值"，
与上次判断一致地**更糟**。已回退该改动（R17 的 runtime 修复保留），
R14 的 xfail 恢复为 strict。


---

### 门禁记录：R17 之后（提交 `42910b8f`）

| TEST | 内容 | 状态 |
| --- | --- | --- |
| 1 | 最小复现案例回归 | ✔ PASS |
| 2 | 效率复现案例现状 | ✔ PASS |
| 3 | NASTRAN95 all-C++（1846 文件） | ✔ PASS |
| 4 | MYSTRAN 流程 all-C++（1964 文件） | ✔ PASS |

**ALL TESTS PASSED (4 passed, 0 failed, 0 status-only)**

**这一轮门禁跑了 4 次才拿到干净结果，两次失败都不是代码问题，值得记下来**：

| 第几跑 | 结果 | 原因 |
| --- | --- | --- |
| 1 | ✘ TEST 1：2 DIFF（均 `[i8_ifort]`） | **我和自己并发**：以为旧 gate 死了，又起了一个，两份共用 `build_test_v2_i8_ifort/`；而 `gap_unf_fortran_open` 会在工作目录写 1300 万条记录的 `d.dat`，两份进程互相读对方的残缺文件。第 2 跑在同一棵树上 TEST 1 全过，即证。 |
| 2 | 进程消失，无裁决 | 启动方式是 `nohup … &`，gate 变孤儿（该次 TEST 3 的实质已通过：NASTRAN build OK / 1846 stems PASS / benchmark OK，只是没来得及打印裁决） |
| 3 | 进程消失，无裁决 | 同上（同样的孤儿启动方式，同样死在 TEST 3 EDD 之后） |
| 4 | ✔ 4/4 | 把 gate 作为后台任务的**前台进程**启动，生命周期归任务所有 |

**教训（操作层，与代码无关）**：
1. **门禁不要并发跑**，判"是不是真回归"之前先确认只有一份在跑。
2. 启动长任务不要用 `nohup … &`（Bash 调用瞬间返回 → 任务变孤儿）；用
   `run_in_background` 让 gate 成为该任务的前台进程。
3. 判门禁结果一律**读日志里的 `PASSED`/`FAILED`**，不看进程退出码 ——
   第 2/3 跑的启动命令都报了 "completed (exit code 0)"，而 gate 其实没跑完。
## R14 + R18 — 已定位（同一个根因）：转换内建函数**不携带默认 kind 的宽度**

**证据链**（全部先测量、后修改）：

1. **R14 的现象**：`real(f2c::arr<double,1>&)`，4 条（dblat1/zblat1 各 2，
   含 64 位变体共 4 行）。源码 `dblat1.f:781`：
   `CALL TESTDSDOT(REAL(DSDOT(N,REAL(SX),INCX,REAL(SY),INCY)), REAL(DT7(KN,KI)), REAL(SSIZE1(KN)), .3125E-1)`
   而 `TESTDSDOT` 的 `SCOMP,STRUE,SSIZE,SFAC` 全是 `REAL`。
2. **第一次尝试（上一批）回退的真因**：把 REAL/DBLE/SNGL 加进
   `ELEMENTAL_ARRAY_IMPLIED_DO` 后**能编译**，但算出 **35.3750**（gfortran
   130.0000）。当时结论是"f2c_arg(ido) 交出去的是生成器地址"。**这个结论是错的**：
   35.3750 **恰好**是从 8 字节 double 缓冲区里按 4 字节 float 读出来的结果
   （0+1.9375+0+2.125，float 位型 (3,0,4,2)），也就是传给被调方的**是 8 字节元素**。
3. **真正的机制**：`f2c::real(f2c_r8)` 返回 `f2c_r8`（恒等）。所以
   `REAL(double)` 只丢掉了字面类型，**没丢宽度**。Fortran 里 `REAL(x)` 的
   默认 kind 由 `-r8/-r4` 决定；gfortran 实测 `REAL(1d0/3d0)` 在无 `-r8` 时
   得到 `0.33333334326744080`（4 字节），即**这是一次收窄**。
4. **R18（新发现，比 R14 更严重）**：同一个根因在**已经能编译**的标量路径上。
   `CALL SUBR(REAL(D))`（D 为 DP，哑元 `REAL A`）生成
   `subr(f2c_arg(f2c::real(d)))`，实测打印 **0.0000**，gfortran 打印 **1.5000**。
   即：**静默算错值**，而它一直在门的样本之外。

**修法（类型导向的显式宽度转换）**：

- `intrinsics.conversion_cast_width(name, operand_cpp_name, real_width)` 是新的
  唯一权威：`REAL/FLOAT` 取**操作数的 kind**（COMPLEX 取**分量** kind），
  其余数值类型取文件默认宽度（`-r8` 时为 8）；`DBLE/SNGL` 的结果 kind 与操作数
  无关，仍然交给运行时重载（返回 None）。
- `FORTRAN_INTRINSIC_TO_C["REAL"]` **保持 "f2c::real" 不动** ——
  `tests/unit/test_intrinsics.py:130` 直接断言了这张表的值，而且参数化 KIND 形式
  （`REAL(a,8)`）走的 `real_cast_type_name` 本来就正确。
- 四个站点各挂一次：元素化展开的 **lambda body**、嵌套转换的**内层**调用、
  标量站点的直接调用；标量站点另加一条"只包转换调用本身"的守卫，
  否则会把 `f2c::ido(...)` 整个包进 cast（非法）。
- **`REAL(COMPLEX*16)` 必须仍是 double**（F2018 16.9.163：取分量 kind）。
  第一次的"一刀切 cast"在这里把 1/3 收窄到 0.33333334326744080 —— 实测发现、
  未提交。现在由 `conversion_cast_width` 的 COMPLEX 分支处理。

**验证（进程内补丁，未改树）**：5 个用例全部与 gfortran 一致 ——
R14 夹具(130.0000)、标量收窄(1.5000)、COMPLEX 分量 kind(两个值都保精度)、
`REAL(dp)` 赋给 dp(41.2500)、嵌套 `SQRT(REAL(dp 数组))`(10.0000)。

**为什么这一次没有重演"能编译但算错"**：上一次只把名字加进了集合，
把**宽度**留给了运行时那个 kind-unaware 的重载；这一次宽度在 lowering 里被显式写出。


## R12 — 已定位（第四次尝试之后终于有最小复现）

**最小复现**：`cblat1.f` 与 `sblat1.f` 同时转换 —— 两文件的 `SUBROUTINE CHECK1`
同名，`sblat1.f` 声明 `REAL SA(10)`（数组），`cblat1.f` 声明 `REAL SA`（标量）。
批量转换时 `cblat1.cpp:356` 发 `sa.data()`，而它自己的声明是 `static f2c_r4 sa`。
单独转换 `cblat1.f` 时 **0 条** —— 缺陷需要**同批的另一个文件**才出现。

**根因（把 v1–v4 的失败一次性解释清楚）**：

| 阶段 | 数据来源 | 是否正确 |
|---|---|---|
| 声明侧 | `HirDeclaration.variables[i]` —— **单元自己的符号对象** | ✅ 每文件正确（实测 `cblat1.cpp` 是 `f2c_r4 sa`，`sblat1.cpp` 是 `f2c::arr<f2c_r4> sa`） |
| 参数侧 | `ctx.global_symbols.get(name)` —— **按名字合并**的符号表 | ❌ 同名单元互相顶替 |

`enter_scope`（`symbol_table.py:79`）**故意**为同名单元复用同一个 dict
（MYSTRAN 三处同名 CONTAINS 的宿主局部变量依赖它），所以这个合并不该动 ——
**这正是 v1–v4 全部失败的共同点：它们都在改符号表/作用域键，于是下游
（USE 导入、假定大小数组、声明可见性）各断一条**。

**修法（让参数侧读声明侧的数据源，不碰符号表）**：
`LowerContext.current_hu` 携带"正在降低的单元"，参数分类器先查该单元
**自己的** `HirDeclaration`；只有当本单元**确实声明了**这个名字时才以此为准
（否则保持既有符号表判定 —— 因此 USE 导入/模块数组/宿主关联的路径
**根本走不到新分支**）。

**验证（进程内补丁，未改树）**：
- `cblat1.f` + `sblat1.f` 同批：**恰好 4 处**改写（`sa` → `&sa`），
  同名标量 `size`/`icheck` 仍是 `.data()`；两个单元 `g++ -fsyntax-only` **全清**（基线 4 条错）。
- **三次尝试都打坏的 3 个夹具**（`gap_proc_name_shadows_module_array`、
  `_variant`、`gap_common_member_module_array_abi`）：10 个 `.cpp`
  **逐字节相同**（带修 vs 不带修）。


## R12 + R14/R18 合并后的收敛测量（进程内补丁，未改树）

在 `benchmarks/lapack/BLAS/TESTING` **全集**（13 个 .cpp，即 `?blat1/?blat2/?blat3`
与 xblat 变体）上：

| 状态 | g++ -fsyntax-only 错误行 |
| --- | --- |
| 基线（当前树 `42910b8f`） | **10**（cblat1 4 + zblat1 4 条 `.data()`；dblat1 2 条 `real(f2c::arr<double,1>&)`） |
| 只上 R12 | **2**（R12 的 8 条全清，**零新增**） |
| R12 + R14/R18 一起 | **0**（`g++ rc=0`） |

语料全量（6794 文件）里同一批站点因 `_64` 变体而翻倍，
所以两处修完，`build_lapack/f2c_log/baseline.log` 里那 **20 行应全部消失** ——
这正是本轮 goal 的收敛目标。当然**以门禁 + 下一次 edd 为准**，
进程内补丁只用来在改树之前确定方向。

**"只上 R12 时零新增"是这次和 v1–v4 的关键差别**：前四次每一次都在
别的夹具上新增错误（USE 导入 2 DIFF / 507 条 / 300 条），因为它们在动
全局名字解析；这次新分支只在本单元**确实声明过**该名字时触发，
所以碰不到那些路径。


---

## 门禁记录：R14/R18 与 R12 之后（提交 `8dfeb248`、`9d6c8f50`）

| TEST | 内容 | `8dfeb248`（R14/R18） | `9d6c8f50`（R12） |
| --- | --- | --- | --- |
| 1 | 最小复现案例回归 | ✔ PASS | ✔ PASS |
| 2 | 效率复现案例现状 | ✔ PASS | ✔ PASS |
| 3 | NASTRAN95 all-C++（1846 文件） | ✔ PASS | ✔ PASS |
| 4 | MYSTRAN 流程 all-C++（1964 文件） | ✔ PASS | ✔ PASS |

两次都是 **ALL TESTS PASSED (4 passed, 0 failed, 0 status-only)**。

**这两次通过的分量不一样**：

- R14/R18 的 TEST 3/4 是"转换内建函数改动"在**大语料**上的检验 ——
  改的是每个文件都会走到的内建函数路径，所以要靠 NASTRAN/MYSTRAN 才压得住。
- R12 的 TEST 3/4 是**针对性**的：第二次尝试在 NASTRAN 上炸出 **507 条**、
  第三次 **300 条**；而 TEST 4 的 MYSTRAN 正是"同名 CONTAINS 单元"
  （`GET_MAX_MIN_ABS` 三处）所在，也就是**当初不得不合并作用域的原因**。
  两处都过，说明"不动符号表、只让参数侧改读声明侧"这个方向确实躲开了所有下游。

单元测试同步：`1361 passed, 4 xfailed` → `1362 passed, 3 xfailed`（R12 那条转正）。

**累计**：R8 · R9 · R11 · R15 · R16 · R17 · R14 · R18 · R12 全部已修且过门禁。


---

## R19 — 已定位并修复：CONTAINS 子程序之后的 `#endif` 被丢掉

**症状**（第 5 轮 edd 之后**新的唯一根因**，2 条）：

```
la_xisnan.cpp:57: error: unterminated #else
la_xisnan.cpp:31: error: unterminated #else
```

**语料定位**：`benchmarks/lapack/SRC/la_xisnan.F90` —— 这是**整个 LAPACK 语料里
唯一**带预处理指令的文件（`grep -rlE '^#' --include='*.F90' .` 只命中它）。

**源码形状**（把整段 body 包在条件编译里，并让 `#else` 分支引出内部函数）：

```fortran
logical function SISNAN( x )
#ifdef USE_IEEE_INTRINSIC
   sisnan = ieee_is_nan(x)
#elif USE_ISNAN
   sisnan = isnan(x)
#else
   sisnan = SLAISNAN(x,x)

   contains
   logical function SLAISNAN( x, y )     ! CONTAINS 子程序
   ...
   end function SLAISNAN
#endif                                   ! ← 宿主单元的最后一条语句
   end function SISNAN
```

**机制（精确到行）**：`_parse_contains_section`（`parser.py:1132`）里那个
"只解析子程序、其余跳过"的分支：

```python
if self.peek().kind != TokenKind.KEYWORD:
    self.skip_to_eol()      # ← 宿主的 #endif 在这里被丢掉
    self.skip_eol()
    continue
```

`#endif` 不是 KEYWORD，于是被当成噪声跳过 —— **子程序体内部**的指令因为
`_parse_one_contained` 走的是语句解析路径，所以能保住（每个子程序各留下
`#ifdef/#elif/#endif` 三条），唯独**子程序之后、仍属于宿主**的那一条丢了。
实测：源码 14 条指令，AST 里只剩 **12** 条。

**为什么会"unterminated"**：缺了 `#endif`，`unit_trailing_return` 补的
`return _ret_sisnan_;` 和函数的收尾 `}` 就都落在 `#else` 分支里面，
于是 `#else` 没有 `#endif`（报错），花括号也不平衡（把下一个函数一起吞掉）。

**修法**：把该分支拆成两半 —— `CPP_DIRECTIVE` 追加进宿主 body（它是宿主的语句），
其余非关键字仍然跳过。指令总数 12 → **14**，与实际相符。

**验证**：`la_xisnan.cpp` 现在 `#endif` 齐全、`return` 与 `}` 在条件之外，
`g++ -fsyntax-only` **0 错**。红测试 `tests/unit/test_endif_after_contains.py`
用同样的形状（`#else` 分支里带 CONTAINS 子程序、`#endif` 在子程序之后），
同时断言"`#endif` 不少于 `#ifdef`"（结构性）与"打印值等于 gfortran"（行为性）。

**意义**：这是本轮 goal 的**最后一个**根因 —— 20 条 → 2 条 → 0 条。

### 门禁记录：R19 之后（提交 `83554866`）

| TEST | 内容 | 状态 |
| --- | --- | --- |
| 1 | 最小复现案例回归 | ✔ PASS |
| 2 | 效率复现案例现状 | ✔ PASS |
| 3 | NASTRAN95 all-C++（1846 文件） | ✔ PASS |
| 4 | MYSTRAN 流程 all-C++（1964 文件） | ✔ PASS |

**ALL TESTS PASSED (4 passed, 0 failed, 0 status-only)**

R19 改的是 **parser**（每个文件都要过的路径），所以 TEST 3/4 这两个大语料
是它真正的检验 —— 两处都过。

**本批四个根因的收敛轨迹**：`20 条 → 2 条 → 0 条`

| 根因 | 症状 | 提交 |
| --- | --- | --- |
| R17 | `implied_do` 无 `data()`，元素化展开传给被调方的是生成器对象 | `42910b8f` |
| R14 + R18 | 转换内建函数不带默认 kind 宽度（`real(f2c::arr<double,1>&)`；标量路径静默错值 0.0000） | `8dfeb248` |
| R12 | 同名单元跨文件顶替（`sa.data()`，实为标量） | `9d6c8f50` |
| R19 | CONTAINS 子程序之后的 `#endif` 被丢弃 → `unterminated #else` | `83554866` |

**方法论**：每个根因都是**上一个修完之后**才露出来的 —— 20 条砍到 2 条时
才第一次看到 `unterminated #else`，因为在那之前 `la_xisnan.F90` 排在
别的失败文件后面，根本没轮到它编译。**"错误计数下降"不是收敛的同义词，
计数会把还没轮到的根因藏起来**。


---

## R20 + R21 — R19 修完之后才露出来的两个根因

修好 R19（`la_xisnan.cpp` 不再失败）之后，baseline 错误从 2 条变成 **8 条**、
两个新类别 —— 它们一直都在，只是此前 `la_xisnan.cpp` 先失败，编译没轮到它们。

### R20：函数指针槽位名没有转义（4 条，`sgees` / `sgeesx`）

```
sgees.cpp:188: error: ‘_p_select’ was not declared in this scope;
               did you mean ‘_p_select_’?
```

`sgees.f` 的哑元名叫 `SELECT`，而 `select` 在 `CLIB_GLOBAL_FUNCTION_NAMES` 里
（C 标准库全局函数名，`src/abi/target.py:335`），所以 `safe_ident` 把它转义成
`select_`：

| 侧 | 代码 | 结果 |
| --- | --- | --- |
| 声明 | `unit_hir.py:71` `safe_ident(hp.name.lower())` → `param_void_ptr_name` | `_p_select_` ✅ |
| 使用 | `_lower_func_ptr_call` 用**原始 Fortran 名**建 `_p_{name}` | `_p_select` ❌ |

修法：`_lower_func_ptr_call` 也走 `safe_ident`，与签名侧同一个转义。

### R21：显式 `EXTERNAL` 应当压过 `module_proc_map`（4 条，`sgebal` 一族）

```
sgebal.cpp:161: error: ‘__la_xisnan_MOD_sisnan’ was not declared in this scope
```

`module_proc_map` **按过程名**建键、且是全局的（`module_use_pass.
_build_module_proc_map`），所以 `la_xisnan` 的模块过程 `SISNAN` 把这个名字**全局认领**了；
而 `sgebal.f` 写的是 `EXTERNAL SISNAN`，指的是**独立的 `SRC/sisnan.f`**
（同一份语料里两者并存：`la_xisnan` 是 `LA_ISNAN` 的接口实现，`sisnan.f` 是老的顶层例程）。
于是调用被 mangle 成模块符号 —— 那个模块**根本不导出**这个名字。

**这不是"少个声明"那么简单**：如果模块恰好也导出这个名字，调用就会**静默走到另一个例程**。

**最小复现**：`sgebal.f` **单独**转换时 `module_proc_owner` 返回 `''`（正确！）；
把 `la_xisnan.F90` 一起放进去才变成 `la_xisnan` —— 单文件探针因此永远测不到它。

**修法**：`module_proc_owner` 里，**调用方自己声明了 EXTERNAL 就返回 `''`**
（调用方自己的声明是权威 —— 与 R12 同一个手法：读"记录"而不是读"全局派生视图"）。

**独立佐证（这次最有力的证据）**：仓库里**别人为别的目的写的**红测试
`tests/unit/test_lapack_shapes_red.py::test_bare_external_colliding_with_a_module_procedure_resolves`
一直以 `xfail(strict)` 挂着，reason 里写着 **"288 error lines, the largest single class"**。
本次改动让它 **XPASS** —— 即该缺陷正是它当年要钉的那个。xfail 已摘除，转正通过。

**验证**：`sgees.cpp`/`sgeesx.cpp`/`sgebal.cpp` 全部 0 错；
反向用例（`USE` 导入的模块过程 `LA_ISNAN`→`SISNAN`）**仍然是 mangle 后的模块符号**，
即没有把正常路径一起改坏；新红测试 `tests/unit/test_external_beats_module_proc.py`
经"去掉修复→失败、加回修复→通过"双向验证。

### 门禁记录：R20 + R21 之后（提交 `c1aaef97`）

| TEST | 内容 | 状态 |
| --- | --- | --- |
| 1 | 最小复现案例回归 | ✔ PASS |
| 2 | 效率复现案例现状 | ✔ PASS |
| 3 | NASTRAN95 all-C++（1846 文件） | ✔ PASS |
| 4 | MYSTRAN 流程 all-C++（1964 文件） | ✔ PASS |

**ALL TESTS PASSED (4 passed, 0 failed, 0 status-only)**

R21 动的是**名字解析**，TEST 3/4 正是它的检验（NASTRAN/MYSTRAN 的跨文件过程极多），
两处都过。单元测试 `1363 → 1366 passed`，xfail `3 → 2`
（仓库自带的 R21 形状测试从 xfail 转正）。


---

## R22 — 已修：`EXTERNAL` 的**属性写法**被丢掉（`REAL, EXTERNAL :: X`）

第 6 轮 baseline 从 8 条降到 **5 条**，其中 1 条是 R21 的**第二种写法**：

```
slaqz1.cpp:56: error: '__la_xisnan_MOD_sisnan' was not declared in this scope
```

`slaqz1.f:141-142` 用的是**属性写法**（逗号在类型之后）：

```fortran
      REAL, EXTERNAL :: SLAMCH
      LOGICAL, EXTERNAL :: SISNAN
```

而 `sgebal.f` 用的是**语句写法**（`EXTERNAL SISNAN`）。R21 的规则读的是符号上的
`is_external`，而该标志只由 `_collect_external_flags` 从**语句写法**设置 ——
属性写法在这里被**整个丢掉**了（实测 `slaqz1.f` 的声明解析出来是
`var_type='LOGICAL'`，`attributes=[]`）。

**根因**：`_capture_declaration_attributes` 白名单只收
`ALLOCATABLE/PARAMETER/INTENT/POINTER/TARGET/SAVE/PRIVATE/PUBLIC/VALUE`，
其余属性**静默丢弃** —— `EXTERNAL` 不在名单里。

**修法（两端）**：
1. `parser.py` 的 `_capture_declaration_attributes` 增加 `EXTERNAL` 分支；
2. `symbol_collector.py` 的 `_apply_decl_attributes` 增加 `EXTERNAL` → `is_external = True`
   （R21 的 `module_proc_owner` 规则随即生效，无需再改）。

**顺带修掉一个潜在崩溃**：改完之后 `forward_decls._extern_fwd_decls` 抛
`KeyError: 'slamch'` —— 它用 `gs[name]`（**取值**，会抛），而 `_resolve_ret`
本就接受 `Optional[HirSymbol]`。此前不崩只是因为 `is_external` 从来没被置上、
这条路径压根没被走到。改成 `gs.get(name.lower())`：**缺依赖不应该中止整次转换**。

**验证**：`slaqz1.cpp` 现在 3 处 `F2C_ABI_PROC(sisnan)`、0 处模块符号、
`g++ -fsyntax-only` 0 错。红测试 `tests/unit/test_external_attribute_form.py`
（两个断言：属性写法不得走模块符号、属性写法不得丢掉 REAL 返回类型）
经"去掉修复→失败、加回修复→通过"验证。

**这一条最能说明"计数会骗人"**：R21 修好之后错误从 8 条变成 5 条，
但其中 1 条**并不是新伤**，而是同一个根因的另一种写法 —— 只按"错误数下降"
判断会以为修完了。同源教训见 `symptom-count-hides-root-cause-count`。

---

## R26 + R28 + R34 — 已修：把"一个名字定义在哪"压成一个答案是**不必要的扁平化**

**症状**（A 步之后 `ninja -k 0` 的真实清单，780 条）：

| 条数 | 症状 | 调用方 |
|---|---|---|
| 280 | `'disnan_' was not declared in this scope` | `SRC/dgebal.cpp` 等 |
| 44 | `'ilaenv2stage_' was not declared in this scope` | `SRC/ssytrd_2stage.cpp` 等 |
| 13 | `'iparmq_' was not declared in this scope` | `TESTING/{LIN,EIG}/ilaenv.cpp` |
| 2 | `'__la_xisnan_MOD_sisnan' was not declared`（反向） | `SRC/sgebal.cpp` |

**根因（一处，不是四处）**：`func_def_file` 是 `{名字: file_id}` —— **一个**答案，
后写覆盖先写。它自己的注释就写着"cannot express 'two files define it'"。四个
消费方全都被这个压缩绑住了手脚，谁也没得选。**语料的事实是名字可以有多份定义**：

* `SRC/disnan.f` 是**顶层外部** `DISNAN`；`SRC/la_xisnan.F90` 的
  `MODULE LA_XISNAN` 里另有一个**模块子程序** `DISNAN`。`dgebal.f` 只写
  `EXTERNAL DISNAN`（**没有** `USE`）→ 它要的是 `disnan_`，而 include 解析到了
  `la_xisnan.h`（只声明 `__la_xisnan_MOD_disnan`）。**调用的符号与声明的符号是
  两个名字** —— 280 条正是这个。
* 三份**内容不同**的 `ilaenv.f`：库的在 `SRC/`，两个测试树各一份在
  `TESTING/LIN/`、`TESTING/EIG/`。

**修法（改类，不改实例）**：值改成**定义点集合** `{名字: {DefSite(file_id,
module_child)}}`，让每个消费方按**自己的判据**选：

* `cross_file.py` 的 include 决策：本文件也定义 → 不算跨文件（原规则保留）；
  否则**优先非模块子程序的定义**（`EXTERNAL` 要的正是那个），全无则退回模块子程序。
* `forward_decls.py` 的两处、`lower_to_cppir.py` 的一处只问**存在性**，集合语义
  天然兼容。

**顺带发现并修掉真正的扁平化**：overlay 里 `TESTING/LIN/ilaenv.cpp` 的第一行
写着它生成自 `SRC/ilaenv.f`。凶手在 `.github/skills/lapack-build/scripts/
build_lapack.py::_find_cpp_in_candidates` —— 它把状态键（`TESTING/LIN/ilaenv.f`）
压成 basename（`Path(stem).stem`）再取 `rglob` 的第一个同名命中。同一个文件里
`_find_cpp_destination`（overlay 一侧）的注释已经把规则写清楚了（"状态键自带
目录，就是答案"），**候选树这一侧没照同一条规则写**。修成"先按相对路径取，
裸名回退只在同名唯一时"。

**"顶层优先"为什么不够**：它对 R26 有效（顶层 vs 模块子程序，有天然优先序），
对 R28 **无效** —— 两个候选都是顶层。所以表示必须能容纳多份定义。

**验证（都跑了红→绿）**：
* `tests/unit/test_name_may_have_several_definers.py` —— 真实语料转换 `dgebal`
  并 g++ 编译（修前实际 include `SRC/la_xisnan.h`）；加上表示本身（保全集合并
  区分 `module_child`）。
* `tests/unit/test_candidate_cpp_keeps_its_directory.py` —— 三份同名
  `ilaenv.cpp` 的候选树上，`TESTING/LIN/ilaenv.f` 必须拿到自己目录那份；旧
  实现实测返回 `SRC/ilaenv.cpp`。

**还没修、但已定位（下一轮）**：`_f2c_len_subnam_safe`（144 条）**不是**名字解析
问题 —— 10 份 `alaerh_64.cpp` 候选**全都**用了这个变量而没有声明它，即
**转换产物自身**缺声明，属于 lowering 的一类。

---

## R35 — 已修：同名单元只有第一个被标注（"按名字回查到第一个就 break"）

**症状**：144 条
```
cpp_candidates/TESTING/LIN/xlintsts_64_sources/alaerh_64.cpp:73: error:
  '_f2c_len_subnam_safe' was not declared in this scope
  F2C_ABI_PROC(lsamen_64)(..., _f2c_len_subnam_safe, 5)
```
分布在 `TESTING/LIN/` 下 **9 个** `xlintst*_64_sources/alaerh_64.cpp`。

**为什么是 9 个**（这个数字就是根因的形状）：LAPACK 的 `_64` 镜像把
`TESTING/LIN/alaerh.f` **复制**到 10 个 `xlintst*_64_sources/` 目录，10 份
`SUBROUTINE ALAERH_64` **同名同体**（源文件 md5 只有一个值）。而 `CharLenPass`
虽然**逐个单元**扫出了"哪些哑元是 `CHARACTER*(*)`"，却把这个信息丢进一张按
**裸名字**索引的表：

```python
result: Dict[str, List[int]] = {}      # {名字: [参数下标]}
...
for func_name, param_indexes in result.items():
    for hu in h_units:
        if _mark_unit(hu, func_name, param_indexes):
            break                       # ← 第一个同名单元中标，其余永远不标
```

于是只有第一份（`xlintstc_64_sources`）的 `SUBNAM`/`OPTS` 被标成 assumed-char，
另外 9 份退化成定长 `f2c::fstring<0>`：签名里给它们的隐藏长度槽名字退回占位名
（`_f2c_len__extra_14`），而**函数体**仍然引用 `_f2c_len_subnam_safe`。
**10 份里坏 9 份**，正是 `break` 的形状。

**根因与 R26/R28 同类**：把"每个单元各自的答案"压成"按名字查的一个答案"。
这一族在本轮共出现 **5 次**（`func_def_file`、overlay 的
`_find_cpp_in_candidates`、`assumed_char_params` 的写回、以及下节 R29 的
`param_values`）；反过来 `lower_to_cppir` 的 EQUIVALENCE 用的是
`(file_id, unit)` 复合键，是**规范**写法 —— 说明这个项目里正确形状早已存在。

**修法（改类，不改实例）**：标注**落在此刻正在扫的那个单元上**，不经任何按名字
的回查。`_scan_unit`/`_scan_entries` 在写 `result` 的同一处调用
`_mark_params(hu.params, assumed, gs)`；`assumed` 的下标本来就来自
**它自己的** `param_index` 和 body，所以落点唯一且不会串味。
`result` 仍照原样产出（它是 `produces` 字段，消费方读的是别的信息）。

**验证**：
* 红测试 `tests/unit/test_char_len_marks_each_unit.py` —— 4 个同名单元，
  修前实测只有第一个被标注（`['xlintstd_64','xlintsts_64','xlintstz_64']` 未标注），
  修后全部标注。
* 语料实测：三份同名单元现在都拿到 `f2c_i4 _f2c_len_subnam`（修前是
  `f2c_i4 _f2c_len__extra_14`）。
* 全量单测 1375 passed / 0 failed。

---

## R36 — 已修：A 步引入的回归 —— const 副本的数组实参绑不上 `void*`

**症状**（门禁 TEST 4 MYSTRAN 失败，唯一一条）：
```
MYSTRAN/Source/Modules/BANDIT/BANDIT_MODULE.cpp:3455: error:
  invalid conversion from 'const void*' to 'void*' [-fpermissive]
  ... f2c::ido(1, nn, [=](f2c_i4 i){ return std::make_tuple(
        int_[(i-1)], i, F2C_ABI_MODULE(bandit_module, intern)(
          f2c_arg(int_[(i-1)]), inv.data(), ...)); });
```

**这是 A 步（`97c0d79e`）引入的回归，而 A 步当时只跑了错误普查、没跑门禁** ——
只看"错误数下降"会把新引入的错误掩盖在总数里。实测对比（同一份
`BANDIT_MODULE.f`，同一套语料）：

| | 假定大小哑元的调用点 | 编译 |
|---|---|---|
| `97c0d79e~1`（pre-A） | 6 处 `.data()` | **0 错误** |
| HEAD | 17 处 `.data()` | **1 错误** |

**根因**：`[=]` 按值捕获 → lambda 体内的数组是 **const 副本** →
`arr::data()` 命中 `const T* data() const` → `const f2c_i4*` 绑不上 `void*`。
pre-A 不出错是因为 `IGNOR` 里那些 `INT(*)`/`LIST(*)`/`ILD(*)`/`INV(...)`
在假定大小哑元还是裸指针时走的是 `f2c_arg(arr)`（它自己 `const_cast`），
`97c0d79e` 把假定大小也统一成 `f2c::arr` 之后，这些调用点**第一次开始
走 `.data()`**，于是 const 被引入了。

**修法**：取数据指针交给 void* ABI 的地方一律走 **`f2c_arg`** —— 它存在的
理由就是剥 cv 限定（`f2c_has_data_ptr` 重载内部就 `const_cast`），CHARACTER
的 `is_const_lvalue` 分支早就这么做了。这个假设在 A 步里被改了**四份拷贝**，
本次把剩下两份（`call_lowering.wrap_call_arg` 的 array 分支、
`expr_hir._collect_call_arg_exprs` 的数组分支）补齐。

**我自己在修的过程中犯了一个错，被测试当场抓住**：第一版写成
`f2c_arg(p.data())`。`p.data()` 是 `f2c_i4*`，**没有 `.data()` 成员**，于是
命中 `f2c_arg` 的**标量**重载 → 返回**指针临时量的地址**，而不是数据地址。
两个与 gfortran 逐值比对的测试立刻报"值不一致"。改成 `f2c_arg(p)` 即正确。
**教训**：只做"能不能编译"的断言会放过这个 —— 编译完全通过，值是错的。

**验证**：
* 红测试 `tests/unit/test_const_captured_array_actual.py` —— 真实语料
  （整份 `BANDIT_MODULE.f` 转换 + `g++ -fsyntax-only`），修前红、修后绿；
  外加一条表示测试（const 的 `f2c::arr` 走 `f2c_arg` 必须能过）。
* 两个原本报"值不一致"的数值测试（`test_assumed_size_binds_as_arr`、
  `test_local_array_no_heap`）在改成 `f2c_arg(p)` 后转绿 —— 它们正是抓住
  第一版错误修法的那道网。
* 全量单测 1377 passed / 0 failed。

---

## R37 —— 哑元名的定义者，是本单元自己的声明（commit `d720ab2f`）

**症状**（eddE 的 baseline，abort 在 `[707/7045]`，2 条错误）：

```
BLAS/TESTING/dblat2.h:24:23: error: default argument given for
  parameter 3 of 'void xerbla_(void*, void*, f2c_i4)'
BLAS/SRC/xerbla.h:9:23: note: previous specification here
```

`stgsyl.cpp` 同时 include 了 `BLAS/SRC/xerbla.h` 和 `BLAS/TESTING/dblat2.h`，
两个头各声明一次 `xerbla_`、都带同一个尾部默认实参，C++ 只允许出现一次。
`censusA.log`（B 步之前）没有这条错误 → 是 B 步引入的回归。

**定位过程（第一个假设是错的）**：先怀疑 `LDE` —— `stgsyl.f` 声明
`INTEGER LDE` 哑元，而 `dblat2.f:3155` 有 `LOGICAL FUNCTION LDE`。但把
STGSYL 单元里所有 `HirFunctionCall`/`HirCall` 的名字打出来，`LDE` **不在里面**，
假设被证伪。改成在 `_check_call_target` 上挂钩子，把**每一个到达的名字**打出来：

```
Counter({'sscal': 16, 'slacpy': 8, 'sgemm': 8, 'slaset': 6, 'lde': 5, ...})
```

`lde` 到达 5 次（走 `_scan_call_stmt` 里"EXTERNAL 实参"那条支路，
如 `E(JS,JE+1), LDE` 这样的传参位置）。再挂 `_pick_definer` 的钩子：

```
picked f172 BLAS/TESTING/dblat2.f
   from [f172 dblat2.f, f173 dblat3.f]      ← 两次，正是 LDE
picked f129 ...
```

`LDE` 的定义者恰好是 `{f172, f173}`，所以那两次 pick 就是它 ——
**dblat2.h 是 `LDE` 引来的**，而它顺带声明的 `xerbla_` 撞车。假设复活，
且这次有直接观测支撑。

**根因**：`_check_call_target` 本来就有"哑元不是跨文件调用"的判据，
但它把这个判断**外包给了被扁平化的全局符号表**：

```python
if cname_lower in sc.unit_param_names:
    _csym = self._gs.lookup(cname_lower)          # 全程序只有一个 lde
    if not (_csym.is_external or ...):
        return
```

全局表按**名字**存，`lde` 只有一个位置，`dblat2.f` 那个函数赢了
（`is_external=True, is_procedure=True`），于是判据放行。实测：

```
global  lde: is_external=True,  is_procedure=True    ← dblat2 的函数
in_unit lde: is_external=False, is_dummy=True, cpp_type=f2c_i4  ← 本单元的哑元
```

**修法**：单元作用域本来就有权威来源（`enter_scope(unit_name)` 分单元，
`lookup_in_unit` 只查一个单元的作用域、**不做全局回退**，其注释写明就是给
这类消费方用的）。判据改问它。本单元作用域没有的哑元也**不是**跨文件调用
—— 保守答案，且保住调用点按声明来的 ABI。

扫描上下文新增 `unit_name`（`_scan_hir_unit` 每个单元设一次），让这个问题
能问到对的单元。

**影响面实测（不是"改一个实例"）**：对语料里**全部 82592 个哑元位点**同时
问新旧两个判据，**80 处翻转**，三个名字：

| 名字 | 处数 | 方向 | 结论 |
|---|---|---|---|
| `lde` | 40 | 旧包含 → 新不包含 | 正是本次修复 |
| `select` | 16 | 旧此处跳过 → 新放行 | `func_def_file` 里**无定义者**，不产生 include |
| `selctg` | 24 | 同上 | 同上 |

`select`/`selctg` 无定义者 ⇒ 那条分支根本不会进入，新旧结论只是"在守卫处
返回"与"在后面的 `local_var_names` 处返回"的区别，include 结果不变。
（这些声明是现代写法 `INTERFACE ... PROCEDURE(SELECT_PROC_TYPE) :: SELECT`，
**没有** `EXTERNAL`，所以单元作用域里 `is_external=False`。）方向单侧，安全。

**验证**：
* 红测试 `tests/unit/test_dummy_name_is_not_a_procedure.py` —— 真实语料
  （`stgsyl.f` 转换后不得 include `dblat2.h`、必须仍 include `xerbla.h`、
  `g++ -fsyntax-only` 通过），修前红、修后绿；外加一条表示测试
  （单元作用域必须把同名哑元与别处的同名过程分开）。
* 相关单测 41 passed。
* 门禁 E 跑在 `d720ab2f`（结果见下）。

---

## 末维统一：被忽略的末维只能是有界占位，且不允许命名"无末维"（本批）

**前提（用户给定）**：deepf2c 接收到的 Fortran 源码**不存在不符合合法性的写法**。

**实测前提本身**（gfortran -std=f2018，开放式末维 `a(lda,*)`）：

```
a = 0.0        -> Error: The upper bound in the last dimension must appear
b = a          -> 同上（两侧都报）
a(:, :) = 0.0  -> Error: Rightmost upper bound of assumed size array
                  section not specified
a(1:lda, :)    -> 同上
──────────────────────────────────────────────
a(1:lda, 1:n)  -> OK        ← 唯一合法的整段写法
a(1, 2)        -> OK
```

**末维 extent 的读者审计**（唯一被末维影响的索引量是 `capacity() = ∏dims`）：

| 读者 | 触发的写法 | gfortran |
|---|---|---|
| `operator()(i...)` 的 `_stride *= _dims[d]` | — | 读，**丢弃**（乘完出循环） |
| `slice` 的 `stride_src[d]=acc; acc*=_dims[d]` | — | 先取后乘，**丢弃** |
| `_slice_contiguous` 的 `stride *= dims[k]` | — | 先取后乘，**丢弃** |
| `_range_end`（末维开放式 `:`） | `a(1:lda,:)` | 拒绝 |
| `row_proxy`（整行） | `a.row(i)` | 拒绝 |
| `capacity()`（整数组赋值/深拷贝） | `a = 0.0` / `a = b` | 拒绝 |

**注意区分**：死的是末维的 **extent**；末维的 **lower bound** 是活的
（`operator()` 与 `.col()` 都读 `_lb[N-1]`）—— 这就是 `_lb.fill(1)` 有意义
而 `_dims[N-1]` 只是占位的原因。实测语料 `.col(` 20 处（如
`claqz2.cpp:194`），读的都是 `_dims[0]` + `_lb[1]`。

**"有界"为什么是必需的**（不是洁癖）：视图的整数组赋值
`if (_is_view()) for (i < capacity()) _view_ptr[i] = val;` 会按 `capacity()`
写。占位取 1 时 `capacity()` 退化成 ∏(已知维)，恰好是**第一个 slab** 的大小，
而调用方声明 `A(LDA,N)` 时存储 `LDA*N ≥ LDA` —— 即使写了非法源码也不越界。
任意占位则越界（改正则跑过，ASan 实测）：

```
占位=1     : capacity=5      survived
占位=99999 : AddressSanitizer: global-buffer-overflow  WRITE of size 8
```

**own 模式不需要任何检查**：`*` 只可能出现在哑元上。实测全作用域
**31692 个 `is_assumed_size` 符号，全部是哑元，非哑元 0 个**。

**本次改动（纯收敛，行为不变）**：`arr_type_name` 删掉 `assumed_size`
参数（它唯一的作用就是产出 `f2c::arr<T, 0>` —— "末维不存在"）。秩永远等于
Fortran 秩；末维永远由 ABI binder 写成有界占位。三个调用点随之统一
（`calling.py` ×2、`abi/types.py`、`lower_to_cppir.py`）。

关于那个 escape 的**更正**：我先前说它"无活调用者"是错的。
`decl_resolution.py:291` 确实会把数组类型传进 `type_to_string`，分支会被执行，
只是结果随即被 296 行用元素类型覆盖丢弃 —— 所以它在 5153 个已生成文件里
出现 **0** 次（eddF 于 15:23 生成的 6795 文件语料同样为 0）。**输出必被丢弃**，
但路径是通的，删掉它才让"末维有界"没有例外。

**验证**：
* 红测试 `tests/unit/test_assumed_size_last_dim_is_bounded.py`：修前 1 failed
  （`arr_type_name` 仍暴露 `assumed_size`）/ 2 passed；修后 3 passed。
* 机理测试用 ASan 钉住"占位=1 不越界"。
* 语料中性：改动前后 `arr<T,0>` 均为 0 次。

### 流程失误（同一批，已 amend 进 634e263b）

删 `arr_type_name` 的 `assumed_size` 参数前，我**只 grep 了 `src/` 的调用点，
没查 `tests/`**，提交前**也没跑全量单测**。门禁 F 的 TEST 1 当场抓出来：

```
FAILED tests/unit/test_type_mapping.py::TestTypeNameHelpers::test_arr_assumed_size
TypeError: arr_type_name() got an unexpected keyword argument 'assumed_size'
```

这跟 R12 那次"同构样本只证明一条代码路径"是同一类错误：**我把"改了调用方"
当成了"改了契约"**。两处契约都要改，而且**不能删**（删掉就抹掉了"这里曾经
是一条契约、为什么改"的记录）：

| 契约 | 原断言 | 改为 |
|---|---|---|
| `test_type_mapping.py::test_arr_assumed_size` | `arr<T,0>` 是假定大小 | 钉住"秩永远等于 Fortran 秩"，并断言签名里不再有 `assumed_size` |
| `test_abi_types.py::test_assumed_size_keeps_rank` | `extents=[]` + `is_assumed_size` → `arr<T,0>` | 用**实测形状**（`extents=['4']` + `is_assumed_size=True`）钉住秩不塌 |

**第二处同时纠正了一条会撒谎的契约**：`CppArrayType` 的 docstring 写着
"Empty extents means assumed-size"，而实测假定大小携带的是
`['lda','0']` + `is_assumed_size=True`，**不是空表**。仪器化 `type_to_string`
跑全量转换（6794 文件）：

```
(type_to_string 收到的数组类型, 共 10750 次)
  (1,False,False,False,False) 7894   (2,False,False,False,False) 1490
  (2,False,True, ...)          752   (1,False,True, ...)          324
  (1,False,False,False,True)   202   (3,False,False,False,False)   80
  (1,False,False,True,False)     8
RANK-0 (empty extents) calls: 0      is_assumed_size calls: 0
```

→ `arr<T,0>` 这条路径**实测不可达**，且空 extents 无产出者。契约按实测改写，
`arr_type_name` 的 `assumed_size` 参数成为**多余**（无消费者需要它）。

---

## R29 —— 跨文件模块 PARAMETER 含 MODEL 查询时未内联（本批）

**症状**（eddF/eddH 两次 baseline 完全相同，abort）：

```
SRC/slartg.cpp:28: error: 'ssafmin' was not declared in this scope
SRC/slartg.cpp:29: error: 'ssafmax' was not declared in this scope
```

源：`slartg.f90` 的 `use LA_CONSTANTS, only: ..., safmin=>ssafmin, safmax=>ssafmax`。
PARAMETER 没有链接符号，跨文件必须内联成字面量。

**两次推翻自己的假设**（都靠实测）：
1. "没传 `param_values`" —— 挂 `_hir_param_init_to_cpp` 钩子跑全量，
   所有失败调用点 **`pv=True`**，假设不成立。
2. "消费者侧拿不到类型" —— `la_constants.f90` **单独转换是对的**
   （`constexpr f2c_r4 ssafmin = 1.1754943508222875e-38;`），
   断点不在类型本身。

**真根因**：`_model_inquiry_value` 靠 `inner.cpp_type.name` 判模型，而这条
入口（`module_use_pass` 构造导出集）跑在**表达式类型解析之前**，
`0._sp` 的 `cpp_type` 是 None → 模型判不出 → 整个 `**` 折叠失败 →
该 PARAMETER 既不进 `external_module_use`、也不进 include 判据，**无声消失**。

实测失败形状（`_hir_param_init_to_cpp` 返回 None 的真实 HIR）：
```
[42] (Call(real[Call(radix[Lit('0._sp',REAL,ct=None)]),HirVariable]) ** HirUnaryOp)
[21] (Call(real[Call(radix[Lit('0._dp',...)]),...) ** Call(max[(minexponent[...])-1,...]))
```

**修法**：`resolve_hir_param_expr` **本来就接受 `target_cpp_type`** ——
`ParamCollectPass` 传了、`module_use_pass` 没传。把**声明的类型**贯通到值通道：
`_value_of` / `_binary_value` / `_call_value` / `_resolve_binary` /
`_resolve_unary` 各加 `target_cpp_type`，`_model_inquiry_value` 在
`inner.cpp_type is None` **且实参是字面量**时用它兜底（字面量的 kind 就是声明的
kind）。`module_use_pass` 的**三处**调用点补传 `cpp_type`
（554 / 1553 / **1732 —— 就在 `_build_converted_module_exports` 里面**，
那才是消费者真正读的那张表）。

**约束**（既有测试钉着，修法必须满足）：类型判不出时**不许猜** ——
`DIGITS` 对 REAL 是 24、对 INTEGER 是 31，猜错是**静默的错值**，比不折叠更糟。
所以兜底只在"实参是字面量"时启用：非字面量的实参类型未知 ⇒ 继续返回 None。

**过程中我自己犯的两个错**：
* `_resolve_binary` 里漏传一次 `target_cpp_type`（改了签名没改这一处调用），
  症状是"值通道好了、渲染通道仍失败"。
* 验证时**搜了名字**（`grep ssbig`）而常数已被内联成**值**，于是得出
  "一处都不引用"的假结论。改看发射出的代码才对：
  `if (ax > 4503599627370496.0) { ... ax * 1.3234889800848443e-23 ... }`
  —— 四个常数全部正确内联（tbig/sbig/tsml/ssml）。

**既有 xfail 转正**：`tests/unit/test_module_param_model_inquiry.py` 里有一条
`xfail(strict=True)`，reason 直接写着这个缺陷（含 `ssafmin`/`ssafmax`）。
修好后它 XPASS(strict) 被算作失败 —— 按惯例**摘掉标记**，让它从"记录 bug"
变成"守护行为"。它是合成 fixture + **与 gfortran 逐值比对**，比新增的语料
测试更强。

**验证**：
* 新红测试 `tests/unit/test_module_param_model_inquiry_inlined.py`：修前
  2 failed / 1 passed（真实语料 `slassq.cpp` 发裸名字 + 导入集合缺常数），
  修后 3 passed。
* 既有 xfail 转正后 1 passed；**全量单测 1389 passed / 1 xfailed / 0 failed**。
* 端到端实测：`slassq.cpp` 四个常数全部内联成字面量，`g++` 通过。

---

## R38 —— `use LA_XISNAN` 的调用方（两个独立缺陷，同批）

**症状**（eddI baseline，R29 修好之后才露出来；`SRC/slassq.cpp`，共 3 条）：

```
SRC/slassq.cpp:30:9: error: 'la_isnan' was not declared in this scope
SRC/slassq.cpp:88:27: error: '__la_xisnan_MOD_sisnan' was not declared in this scope
SRC/slassq.cpp:94:27: 同上
```

**同一份源码里两个独立缺陷**，且 baseline 在第一个错误就 abort，所以报出的
条数掩盖了根因数。

### A —— include 选了错的定义者（模块过程 vs 顶层同名）

`SISNAN` 有两个同名定义，**连接名不同**：
* `SRC/sisnan.f` 顶层 `LOGICAL FUNCTION SISNAN` → `sisnan_`
* `SRC/la_xisnan.F90` 的 `MODULE LA_XISNAN` 模块过程 → `__la_xisnan_MOD_sisnan`

`slassq` 写 `use LA_XISNAN`（**没有** `EXTERNAL SISNAN`），要的是**后者**，
而 include 决策的判据是"非模块子程序优先"（R26 的修法）→ 选了 `sisnan.h`。

**R26 与本条是镜像**：R26 里 `dgebal` 写 `EXTERNAL DISNAN` ⇒ 要顶层
`disnan_`，顶层优先是对的；这里调用方 `USE` 了模块 ⇒ 要模块 mangled 名。
判据缺的那一条是"**调用方是否 USE 了该模块**"。

**修法**：`DefSite` 加 `owner_module`（`_scan_contains` 递归时带**模块名**，
不是直接父单元名）；`_ScanContext` 加 `used_modules`（从本单元 body 的
`HirUseStmt.module_name` 收集）；`_check_call_target` 里"所属模块在调用方
USE 列表里"的候选最优先，其次才是原来的顶层优先。

### B —— 泛型接口名漏进生成代码（扁平类型表的又一个受害者）

`_get_arg_types` 读 `type_cache`，而它是 `gs.items()` 建成的**按名字扁平**表：

```
# 全语料实测
CALL la_isnan scale ['f2c_r8']   ← 取到了 dlassq 的 DOUBLE scale
NOMATCH ['sisnan','disnan'] ['f2c_r8'] {'sisnan':[('X','f2c_r4')], ...}
CALL la_isnan amed  ['f2c_r4']   ← 局部变量，类型正确 → 解析成功
```
`scale`/`sumsq` 是极常见的哑元名，被大量双精度例程共用；扁平表里"最后写者胜"
→ 单精度 `LA_ISNAN(scale)` 拿到 `f2c_r8` → 与 `SISNAN` 的 `f2c_r4` 形参不匹配
→ **泛型调用留在原地**，裸名字进生成代码。小树（只有 slassq）里是 `f2c_r4`，
所以小树看不见 —— 这也是"同构样本只证明一条代码路径"的又一例。

**修法**：与本轮 R37 同一条规则 —— **哑元的类型由它自己的单元回答**。
`_get_arg_types` 先问 `lookup_in_unit(unit_name, name)`，扁平表只作兜底；
`unit_name` 从 `run()` 逐层穿到 `_walk_expr_calls` 的闭包。

### 过程中我自己引入并经守卫抓出的两个问题

1. 用 `getattr(_gs, 'lookup_in_unit', None)` 做能力探测 —— 被
   `test_hir_body_attr_authority` 判为"HIR walker 探测不存在的字段"（死代码
   守卫）。改成 `isinstance(_gs, ScopedSymbolTable)`，语义也更明确。
2. 第一版删掉 `@staticmethod` 后忘了 `_get_arg_types` 需要 `self`，
   且单元测试会直接传**普通 dict** 当符号表 —— 6 个测试报
   `'dict' object has no attribute 'lookup_in_unit'`。加类型判断后消失。

**验证**：
* 新红测试 `tests/unit/test_generic_interface_name_resolves.py`：修前 2 failed
  （裸泛型名 + include 错头），修后 2 passed。
* 全量单测 **1391 passed / 1 xfailed / 0 failed**。

---

## R39 —— 复数数组表达式：一条语句里叠了三层（本批）

**症状**（eddJ baseline，越过 R38 后才露出来）：

```
SRC/claqz2.cpp:185: error: no matching function for call to
  'conjg(f2c::arr<f2c_c8, 1>)'
```

源码（`claqz2.f`）：

```fortran
A( KWTOP:KWBOT, KWTOP-1 ) = A( KWTOP, KWTOP-1 ) *CONJG( QC( 1, 1:JW-ND ) )
```

**一条表达式里三层**，每层单独都要修，且**后一层被前一层掩盖**（只编译到
第一层就停）：① `f2c::conjg` 只有标量重载；② `operator*(S, arr)` 的
`enable_if` 是 `std::is_arithmetic_v<S>`，挡掉 **COMPLEX 标量**；
③ `operator*(arr, S)` 同一个约束，在②放行后才露出来。

**修法**：这三件事在 Fortran 的数组表达式语义里都是普通写法
（F2018 10.2：标量与数组运算逐元素进行），缺的是**运行期能力**。
* `array_intrinsics_v2.h` 加 `arr` 版 `conjg`（`dconjg` 共用）——
  **照抄 `abs` 的先例**：`expr_hir` 的 SQRT/ABS 分发注释写明"ABS 不在
  `ELEMENTAL_ARRAY_IMPLIED_DO` 里，因为它有直接的 `f2c::abs` 数组重载，
  所以裸 `ABS(d)` 保持直接数组调用"。`CONJG` 是同一处境。
* `array_v2.h` 的四个"arr OP 标量"守卫从 `std::is_arithmetic_v<S>` 放宽到
  `(std::is_arithmetic_v<S> || std::is_same_v<S, T>)` —— 同类型标量
  （`f2c_c8`/`f2c_c16`）放行，无关类型仍然拒绝。

**验证**：真实语料 `claqz2.f` 转换后 `g++ -fsyntax-only` **通过**。

### 试过并回退的一条路（记录以免再走）

把数组**区段**也判成数组表达式，让 `SQRT(ABS(x(1:n)))` 走 `f2c::ido` 标量化。
**回退原因**：`_elementalize_expr` 与 `_elemental_loop_size` 都只认**裸数组
变量**，于是发出

```cpp
f2c::ido(1, 0, [&](int _i) -> auto{ return std::sqrt(f2c::abs(x.slice({1,n}))); });
```

—— **循环长度 0，且整区段被当标量传参**，是**静默错答**而非报错，比不生效更
危险。实测语料里**没有**"elemental 内建作用于区段"的站点（仅有的 4 处
`CONJG(section)` 由本条新增的数组重载承担；另有 8 处
`f2c::abs(f2c::maxval(s.slice(...)))` 是**标量归约**的结果，合法）。所以正确
做法是回退，而不是补齐一条无人使用、且需连带改两处展开逻辑的路径。

**顺带纠正的两处我自己的错误**：
* 一次普查里我只看 `most_common(10)` 就断言"区段下标不是 list 对"——
  `('HirLiteral','list')` 恰好只出现 1 次没进前十，**我把"没进前十"当成了
  "不存在"**。改用 `claqz2` 定点探测后立刻看到它。
* 又一次我 `grep` 了发射结果就宣布"SQRT 那条其实是好的"——**没有编译**。
  实际编译才暴露 `no matching function for call to 'sqrt(arr)'`。

**验证数据**：全量单测 **1391 passed / 1 xfailed / 0 failed**。

---

## R40 — 标量与 COMPLEX 比较缺「标量在左」的镜像（eddK baseline）

**现场**（`build_lapack/f2c_log/baseline.log`，`SRC/clahqr.cpp:145`）：

```
error: ambiguous overload for 'operator==' (operand types are 'f2c_r4' {aka 'float'} and 'f2c_c8')
  145 |             if (tst == zero) {
```

**源码是合法的**（`SRC/clahqr.f`）：`ZERO` 是 `COMPLEX`（行 210），`TST` 是
`REAL`（行 224），第 345 行就是 `IF( TST.EQ.ZERO )`。Fortran 规定
`REAL == COMPLEX` 合法 —— 标量提升为虚部为零的 COMPLEX 再比
（F2018 10.1.5.2.2 的数值类型表）。所以**缺的是运行期能力**。

**根因是不对称**：`common.h` 的**算术**运算符有「标量在左」的镜像
（`operator+(f2c_r4 s, f2c_c8 a)` 等，行 277-280 / 368 起），**比较**运算符没有
—— 全部是「复在左」。于是 `float == c8` 在
`operator==(float,float)`（内建）与 `operator==(c8,c8)`（float 转 c8）之间
**两个候选都不占优** → 歧义。

**不是回归**：`git log -- src/runtime/common.h` 显示本轮提交
（`e2e7f5ce`/`57f4a196`/`9b292dbc`/`d620307b`/`25919da1`）**一个都没碰
common.h**。baseline 构建**没有 `-k`**，停在**第一个**失败 —— 每轮 edd 修掉
一个，就露出队列里的下一个。这是下一个根因，不是新引入的。

**缺失集用有序矩阵探测精确刻画**（不是只补救火那一个）：遍历
`{f2c_r4, f2c_r8, f2c_i4} × {f2c_c8, f2c_c16}` 两个方向共 12 个 `==`/`!=`
组合，结果**恰好**是「标量在左 × 复在右」六个对**全部**失败、其余全部通过。
所以补的是**整个叉积**（12 个重载），每个都是「复在左」对应重载的**实参对调
孪生体**（保留同样的窄化）。

**试过并回退的一条路**：我先把 `double`/`int` 当成**独立类型**又写了一遍
（依据是 `using f2c_r8 = double;` 之类），结果 `redefinition of operator==`。
**教训**：typedef 就是**同一类型**的别名 —— 我自己的矩阵探测把
`f2c_r8` 与 `double` 当成两行，等于**同一个重载探了两次**，把我误导成
"字面量类型需要单独声明"。`f2c_i4`/`f2c_r4`/`f2c_r8` 各写一次即覆盖全族。

**顺带核对**：数组算子族是**对称**的（`operator*(arr,S)` 与 `operator*(S,arr)`
都在，`slice_proxy` 同理）；复数的序关系（`<`/`>`/`<=`/`>=`）按 Fortran 规定
本就禁止比较，**不应**存在。所以需要补的只有复数比较这一族。

**验证**：
* 红测试 `tests/unit/test_scalar_vs_complex_comparison.py`（机理：完整有序矩阵；
  语料：真实 `clahqr.f`）。修前 2 failed，修后 2 passed。
* 完整有序矩阵 **0 error**；真实语料 `chkout/clahqr.cpp` **0 error**。

---

## R41 — 嵌套的 INTEGER MAX/MIN 退化成浮点内建（eddK census）

**普查方法改了**：baseline 构建没有 `-k`（`build_lapack.py:782` 是
`['cmake','--build',...,'-j',jobs]`），所以它**停在第一个失败** —— 过去每轮
edd 只暴露一个错误。这次对已配置的 `build_lapack/curr` 直接跑
`ninja -k 0` 做**完整错误普查**（跑完 7005/7045），一次拿到全部 3 类：

| 处数 | 错误 |
|---|---|
| 12 | `call of overloaded 'max_int(f2c_iN&, f2c_rN)' is ambiguous` |
| 4 | `'wp' was not declared in this scope` |
| 2 | `'zzero' was not declared in this scope` |

**R41 是第一条**（`SRC/cgedmd.cpp:182`，源码 `cgedmd.f90:680-683`）：

```fortran
MWRSDD = 2*MIN(M,N)*MIN(M,N)+2*MIN(M,N)+MAX(M,N)   ! 675 裸变量实参
MLRWRK = MAX( MLRWRK,  N +                          ! 680 MAX 是 MAX 的实参
         MAX( 5*MIN(M,N)*MIN(M,N)+7*MIN(M,N), &     ! 681
              2*MAX(M,N)*MIN(M,N) + 2*MIN(M,N)*MIN(M,N) + MIN(M,N) ) )
```

同一文件里两种内建名并存：675 发射 `f2c::max_int`（对），680 的内层发射
`f2c::max_double`（错）→ 外层 `max_int(i4, r8)` 歧义。

**根因是权威缺席**：`ExprTypeResolutionPass._call_type` 对
`expr.is_intrinsic` **直接返回 None**（注释写明 result type "lives in the
runtime/intrinsic domain, resolved during lowering"），而 lowering 的
`_type_directed_name` 恰恰要按实参 `cpp_type` 选 `max_int`/`max_double`：

* `MAX(M,N)` 的实参是**裸变量** → `_symbol_type` 填过类型 → 选对；
* `MAX(expr,expr,expr)` 的实参是**表达式**，而内建调用没有 `cpp_type`
  → `_keys` 空 → 回落扁平表的 `max_double`。

**递归正好在嵌套处断掉**。修在**权威**上：`_call_type` 为泛型归约
（MAX/MIN）给出结果类型 —— Fortran 的规则本就是"结果类型即实参中最大者"
（F2018 16.9.116），即 `_promote` 在实参表上的折叠，**复用现成的提升权威**，
不另造。新常量 `REDUCTION_TYPE_INTRINSICS` 由 `TYPE_DIRECTED_INTRINSICS`
**导出**而非重写，两处不会漂移（有单测钉住）。

**验证**：
* 新增 `tests/unit/test_nested_integer_reduction_keeps_kind.py` —— 三种形状
  （扁平 / 经算术嵌套 / 直接嵌套）+ 一条**反向红线**（REAL 不得被拖成整数）
  + 一条集合同源断言。
* **红测试属性已验证**：把 `src/` 的改动 `git diff` 存成 patch 再
  `git checkout` 回退，测试 **3 failed**（两种嵌套形状 + 集合同源），
  恢复 patch 后 **5 passed**。

---

## R42 / R43 — PARAMETER 常量在两处表达式位置未内联（eddK census，**已修**）

普查剩两类错误，各 4/2 处，**同一族**：PARAMETER 常量在表达式里被当成变量发射，
而 PARAMETER **没有存储**（Fortran 不为其发链接符号），于是未声明。

### R42 — `wp`：内建的关键字选择子实参被当作位置值

`SRC/cgedmd.cpp:494`（源码 `cgedmd.f90:1012`）：

```fortran
INTEGER, PARAMETER :: WP = real32          ! 511，本单元自己的 PARAMETER
W(i,j) = CMPLX(RWORK(N+i),ZERO,KIND=WP)*W(i,j)   ! 1012
```

发射 `f2c::cmplx_float(rwork[...], zero, wp)` —— **`wp` 从未声明**。

**根因**：`_intrinsic_kind_arg` 是 kind 选择子的权威，但它**只有一个调用点**
（expr_hir.py:3211），服务于 `_CAST_INTRINSICS = (INT, IFIX, IDINT, FLOAT, REAL)`。
`CMPLX` 不在其中，于是 `KIND=WP` 走**通用实参组装**，被当成第三个位置值。
实测 `intrinsic_module_kind('real32') = 4`、`eval_kind_constant` 也能算
`wp = 4`（它注释里就写明支持 ISO_FORTRAN_ENV kind 名）——**权威数据都是对的，
只是没有人问它**。

**修法**：`KIND=` 关键字实参在**任何**内建调用里都不是值实参（Fortran 规定它是
类型选择子）。应在通用实参组装处识别并剔除，而不是给 CMPLX 加特例。
先确认影响面：`grep -rn "KIND *=" benchmarks/lapack/SRC/*.f90` 数一遍。

**最小复现**（已确认）：

```fortran
use, intrinsic :: iso_fortran_env, only: real32
integer, parameter :: wp = real32
w(1) = CMPLX(rw(n+1), 0.0_wp, KIND=wp) * w(1)
```
→ `f2c::cmplx_float(rw[...], 0.0f, wp)`，`error: 'wp' was not declared`。

### R43 — `zzero`：USE-rename 的本地别名解析到了模块里的同名符号

`SRC/zlartg.cpp:38`（源码 `zlartg.f90:148`）：

```fortran
use LA_CONSTANTS, &
only: wp=>dp, zero=>dzero, one=>done, two=>dtwo, czero=>zzero, &   ! 117
...
if( g == czero ) then                                              ! 148
```

发射裸标识符 `zzero`（模块原名），既无声明也不可见。

**触发条件是 `only:` 子句**（受控差分实测）：

| 变体 | 发射 |
|---|---|
| `use LA_CONSTANTS, only: czero=>zzero` | **`zzero`**（裸名）← bug |
| `use LA_CONSTANTS`（无 only） | `f2c_c16{0.0, 0.0}`（正确内联） |

**根因链**（逐层实测确认，非推断）：

1. `la_constants.f90` **同时**定义 `czero = complex(sp)`（`f2c_c8`）与
   `zzero = complex(dp)`（`f2c_c16`）——同名不同 kind。
2. `external_module_use` 表**是正确的**：实测
   `('f002','zt') -> {'czero': {name:'zzero', is_parameter:True,
   init_value:'f2c_c16{0.0, 0.0}'}}`，键用本地名 `czero`（`_record_external_module_imports`
   自己做 rename 映射）。
3. 但 `_external_module_var_info_shadowed`（expr_hir.py:696）的遮蔽规则
   `symbols.lookup('czero')` 解析出**模块自己的 `czero`（sp, f2c_c8）**
   ——它**不在 ONLY 列表里、不该被导入**——该符号 `is_parameter=True`，
   于是第 3 关判定"被本地实体遮蔽"→ 返回 None → 退化裸名。
4. 两条身份检查（case a）本该认出"这个符号就是该导入"，但它们查
   `lookup_in_unit(info['module'], info['name'])` = `lookup_in_unit('lc','zzero')`
   → **None**（模块名大小写/唯一性不符），`lookup_global('zzero')` 也
   命中的是**另一个对象**，于是没能否决第 3 关。

**这是 R12 家族**（名字解析到了别处的同名物），但触发它的是**本单元自己的
`lookup_current` 里存在一个同名的、未被导入的模块常量**。

**修法方向**：遮蔽规则要能区分"这个符号是 USE 导入本身"与"是同名的本地/模块
声明"。`external_module_use` 的记录里有 `module`+`name`（原名）足以判定，
但 case a 的两次身份比对都要**按导入的原名（`zzero`）与实际声明对象**比，
而不是按本地名去模块作用域找。

---

## R45 — 固定格式源的 cpp 条件指令被当 Fortran 语句（eddL 链接失败）

**现场**（eddL baseline，24 个链接目标失败，全部 `ld returned 1 exit status`）：

```
ld: lib/liblapack.a(iparam2stage.cpp.o): undefined reference to `omp_get_num_threads_'
ld: lib/liblapack.a(ieeeck.cpp.o):        undefined reference to `ieee_support_inf_'
```

**编译阶段全过（7031/7045），失败全在链接** —— 这是**新阶段**的错误。

**根因是词法层的格式分裂**。`iparam2stage.F`（**固定格式**）：

```fortran
      NTHREADS = 1
#if defined(_OPENMP)
!$OMP PARALLEL
      NTHREADS = OMP_GET_NUM_THREADS()
!$OMP END PARALLEL
#endif
```

发射结果**自相矛盾**：守卫没了，两个赋值都在 ——

```cpp
nthreads = 1;
nthreads = F2C_ABI_PROC(omp_get_num_threads)();   // 本应整块消失
```

**参考构建里两者都不存在**（实测
`nm -u build_lapack/_origin_release_tmp/lib/liblapack.a | grep -i omp` 为空；
转换后的库引用 2 次）。未开 OpenMP 时 gfortran 整块丢弃。

`#` 指令的识别**只加在自由格式分支**（`lexer._tokenize_free_format`）；固定格式
分支走到 `stmt_text = line[6:]`，前六列被当标签区丢弃 →
`#if defined(_OPENMP)` 变成 `fined(_OPENMP)`，被解析成名为 `fined` 的**数组引用**
（实测 parse.json：`{"name": "fined", "col": 7, "indices": [{"name": "_OPENMP"}]}`）。

这正是 `step2_preproc._is_cpp_directive` docstring 描述的同一个 bug
（"the first six columns were dropped and ``fined(_OPENMP)`` was appended"）——
那里的修复、以及词法层的对应物，**都只覆盖了自由格式**。

**两处改动**：

1. `lexer._tokenize_fixed_format`：按同一条规则识别 `#` 在**第 1 列**的指令，
   产出 ``CPP_DIRECTIVE`` token（整行逐字携带）。仓库既有链路接收它
   （``ast_to_hir`` → ``HirCppDirective`` → ``CppPreprocDirective`` → emitter）。
2. `step2_preproc._evaluate_cpp_conditionals`：**可判定**的条件在此求值 ——
   宏集是空的（生成代码不用参考构建的预处理宏），所以 `#if defined(_OPENMP)`
   为假、整组丢弃，与参考 gfortran 构建一致。

第 2 条不是可选项，理由是实测出来的：单靠透传守卫**会产出 `unterminated #if`**。
`iparam2stage.F:153-155` 的 `#if / use omp_lib / #endif` 里，`use` 被吸收进
单元头而 `#endif` 没有，于是 `#if` 变成孤儿、吞掉整个函数体。

**已知限制（如实记录，未修）**：不可判定条件的组若**以 `#endif` 结尾**，
解析器会丢掉那个 `#endif`（自由格式**同样如此**，实测 —— 是本轮之前就有的
缺陷，不是本次引入）。语料里可判定，不受影响。已用 `xfail(strict=True)`
单测钉住。

**验证**：
* 新增 `tests/unit/test_cpp_conditionals_are_evaluated.py`（6 条：假组整组丢弃 /
  真组保留 / else 分支 / 指令不进解析器 / USE 不造成孤儿 / 真实语料编译）。
* **红测试属性已验证**：回退两处 `src/` 改动后 **2 failed**（另 1 条 xfail 独立）。
* 真实语料 `iparam2stage.F` 转换后**不再引用** `omp_get_num_threads`，编译通过。

### R45 补 — `defined(X) && <比较>` 也要能求值（eddM 复现）

上一轮我把 `#if defined(_OPENMP) && _OPENMP >= 201307` 当"不可判定"记成
**已知限制**，并断言"语料里的条件都可判定"。**eddM 证明我错了**：
`ssytrd_sb2st.F` 正是这个形式，于是它被逐字保留，而它的 `#endif` 位于单元
末尾、被解析器丢掉 → `g++: error: unterminated #if`（旧日志停在 794/7045）。

**修法**：给求值器加 `&&` / `||` 的**短路求值**（C 预处理器语义）。宏集为空 →
`defined(_OPENMP)` 为假 → `&&` 短路为假 → 整组丢弃，与参考构建一致。
按最低优先级先拆 `||` 再拆 `&&`，括号只在**整串**包住时才剥（部分剥离会把
`(A) && (B)` 拆错）。

8 个用例单测通过；真实语料 `ssytrd_sb2st.F` 编译通过、指令全消。

**同时删掉那条理由已不成立的 `xfail`**（它测 `defined(A) && defined(B)`，
现在可判定），换成**真不可判定**的 `#if SOME_MACRO > 1` 继续钉住"不可猜"这条
红线。

**教训**：我先前用"实测语料里没有这个形状"支撑一个假设，但**没查全**
——`grep "#if.*defined"` 我只看了一种拼写。这正是
`measure-the-input-you-think-you-are-measuring` 的同型错误。

---

## R46 — `EXPONENT` 与 `IEEE_SUPPORT_*` 被当外部过程（eddM2 链接失败）

**进展**：eddM2 编译 **7031/7045 全过** —— `omp_*` 与 `unterminated #if`
都消失了（R45 生效）。**只剩 2 类未定义符号**：

```
24 `ieee_support_nan_'   24 `ieee_support_inf_'   10+2 `exponent_'
```

**共同根因：Fortran 标准内建没被识别为内建，于是走用户过程调用。**

### R46a — `EXPONENT`

`EXPONENT` 只在 `INTEGER_RETURNING_INTRINSICS`（**"返回什么类型"**的表），
**不在 `FORTRAN_INTRINSIC_TO_C` / `INTRINSIC_NAMES`**（**"这是不是内建"**的
判据）→ `is_intrinsic=False` → 发 `F2C_ABI_PROC(exponent)(...)`。

**`INTRINSIC` 属性声明不是原因** —— 受控实测：**去掉声明同样错**。

**修法**：加运行期 `f2c::exponent`（`frexp` 的指数）+ 登记
`"EXPONENT": "f2c::exponent<f2c_i{w}>"`。Fortran 规定 `EXPONENT(X)` 返回 e 使
`X = f * 2**e` 且 `0.5 <= |f| < 1`（F2018 16.9.75），正是 `frexp` 的指数 ——
**逐例对照 gfortran 验证**（含负号与量级）：

```
(1.0)=1 (0.5)=0 (2.0)=2 (0.75)=0 (8.0)=4 (0.125)=-2 (-3.0)=2 (0.0)=0
```

### R46b — `IEEE_SUPPORT_INF/NAN`

经 `USE, INTRINSIC :: IEEE_ARITHMETIC` 引入，gfortran 给**模块 mangled 名**
（`__ieee_arithmetic_MOD_ieee_support_inf_4`），deepf2c 发射的裸
`ieee_support_inf_` **不存在于任何地方**。

它们是 **INQUIRY 过程**：问处理器是否支持该类值，标准允许答案为编译期常量
（F2018 16.11.11）。所有目标都支持，所以**恒为 `.TRUE.`** ——
**gfortran 自己也折成常量**（`-O0` 实测，不是优化产物）。

**修法**：加运行期 `f2c::ieee_support_{inf,nan}`（`f2c_l4(-1)`）+ 登记到
`FORTRAN_INTRINSIC_TO_C` 里 IEEE_ARITHMETIC 过程那一段（`IEEE_VALUE` /
`IEEE_IS_NAN` 已有先例）。

**途中我犯的一个错误**：编辑 `intrinsics.py` 时把 `IDNINT` 那一行**连带删掉了**
（我的 old_string 含它），`git diff --stat` 显示 `-1` 时发现并立即恢复。
教训：改表时 `old_string` 只应含要改的那一行。

**验证**：
* `tests/unit/test_exponent_intrinsic_is_inlined.py`（5 条）：语义红线
  （逐例对照 gfortran）、两处真实语料、**反向红线**
  （用户 `EXTERNAL :: exponent` 过程不被劫持）。
* **红测试属性已验证**：回退 `src/` 后 2 failed（反向红线仍通过）。
* 真实语料 `strsyl3.f` 与 `ieeeck.f` 均编译通过。

---

## R46 — benchmark 挂起：列表读取认不出 Fortran 的 `D` 指数

**现象**（eddN）：**首次构建成功**（7045/7045 目标，704.9s），随后 benchmark
在 `bench.py` 的 1800s 进程护栏上被 SIGKILL：`benchmark FAIL — 1800.102s
(DIFF (unknown))`。

**定位**（不是"总时长久"，是**真挂起**）：`Testing/Temporary/CTestCheckpoint.txt`
的 mtime 停在基准开始的第一秒，215 个测试只完成 94 个（#2–95）后**零进展**。
把 #96–215 单独重跑（per-test 超时收到 120s）：

```
Test  #96..#103  LAPACK-xeigtstd[_64]_{dbal,dbak,dgbal,dgbak}  ***Timeout 120.18 sec
Test  #104..#215 其余 200+ 个测试                                Passed 0.01 sec
```

**决定性对照**：同一份 `dbal.in`，gfortran 参考构建 **0.00 秒**跑完 13 个算例；
deepf2c 构建烧 95s+ CPU 未完。

**根因**：`TESTING/EIG/dchkbl.f:104-154` 的驱动循环靠**读到 0** 退出

```fortran
   10 CONTINUE
      READ( NIN, FMT = * )N
      IF( N.EQ.0 ) GO TO 70
      ...
      GO TO 10
```

而 `dbal.in` 里是 Fortran 的 **D 指数**（`0.1000D+01 0.0000D+00 …`），列表读取
分支用的却是裸 `fscanf(fp, "%lf", &val)`。`%lf` **不认 `D`**：读到 `0.1000` 就
停在 `D`，而 **`fscanf` 转换失败时一个字符都不消费** → 流永久卡在同一个 `D` 上
→ `N` 一直是上一次的 5 → `IF (N.EQ.0)` 永不成立。

gdb 断在 `dgebal_` 上数调用次数：

```
DGEBAL called: N=5      ← 141,495 次，N 恒为 5
```

（不是内存/swap —— 挂起的进程 RSS 仅 8.5MB、`RN` 状态纯烧 CPU。）

**修法**：列表读取不再用 `fscanf`，改为**先取一个 token 再自己解析**。
新增 `f2c::fortran_number_to_c` / `read_list_token` / `parse_fortran_number`
（`io.h`），覆盖 C 没有而 Fortran 有的三种拼写：

* `D`/`d` 指数字母（语料里每个 `.in` 文件都这么写 DOUBLE）；
* **省略指数字母**（`2.5+1` == 2.5e1，F2018 13.7.2.3.2）；
* 前导/后继空白由 `read_list_token` 跳过。

**关键的第二个性质**：失败时**一定要消费**。原来的 `fscanf` 失败即空转，这正是
挂起的机制；新实现把坏 token 吃掉再报错，所以任何"读直到哨兵"的循环都会前进。

**验证**：
* `tests/unit/test_list_directed_d_exponent.py`（3 条）：**逐例对照 gfortran**
  的 11 种拼写（D/d、省略字母、E、小数、次正规）；**循环形状测试**
  （`READ N; IF (N.EQ.0) GOTO 70`，超时即 fail 并打印挂起解释）；
  **反向红线**：坏 token 必须被消费。
* **红测试属性已验证**：回退 `src/runtime/io.h` 后 2 failed（第 3 条仍通过 ——
  它钉的是"前进"这个性质，坏 token 路径原本就会前进）。
* 既有 I/O 单测 58 条全过。

**顺带发现、暂未处理的两个独立 bug**（都不影响本次挂起，列此备查）：

* **R47** `READ(*,*)` 被降级成单元 **6**（stdout）而不是 5（stdin）。
  `tests/unit/test_list_directed_d_exponent.py` 的夹具因此改用与语料一致的
  显式单元 `READ(5,*)`。语料里 `{c,z,d,s}chkdmd.f90` **4 个文件**用了
  `READ(*,*)`，仍是活的。
* **R48** 写侧 `Ew.dEe` 的指数字数 `e` 被忽略：`ES16.8E3` 打印
  `  5.00000000E+00`（gfortran：` 5.00000000E+000` —— 宽度 16，右对齐）。
  比 `***` 更早的偏差。

### R46 续 —— 门禁抓到的两个回归（同一处改动的两个副作用）

R46 提交后门禁 **TEST 1 FAILED**：1666 用例中 3 个 DIFF —— `read_err`、
`open_replace`、`gap_unf_cpp_write_clobbers_fortran_variant`。

**归因方法**（逐个回退 `src/runtime/io.h` 到 `50c60dad^` 对照）：

| fixture | `50c60dad^` | HEAD / 我的版本 |
|---|---|---|
| `read_err` | PASS | **DIFF** |
| `open_replace` | PASS | **DIFF** |
| `gap_unf_cpp_write_clobbers_fortran_variant` | （受 CPU 争用影响，见下） | PASS |

所以前两个是 R46 **真实引入的回归**（第三个是争用假象，见"并发"一节）。

#### (a) `read_err` —— 记录末尾的坏 token 被判成"成功"

`tests/e2e_single/read_err.f`：`read(str, *, err=10) val1, val2`，
`str = '20. *'`，第二个字段不是数字，**期望走 `err=`**。

列表分支的错误判定原来依赖 `feof`：

```cpp
else if (n == 0 && !feof(fp)) read_error = true;
```

旧 `fscanf` 失败时**不消费**字符，所以从来到不了 EOF，`!feof` 恒成立。
我把"取一个 token"接上去之后，读 `*` 会一路消费到缓冲区末尾 → `feof` 为真
→ `!feof` **把它挡掉了** → 判定成功。

**修法**：区分"根本没取到 token"（仍是 `!feof`）与"取到了但解析失败"
（直接 `read_error = true`，与新 token 读取是否撞到 EOF 无关）。

#### (b) `open_replace` —— 逐条记录的读没有跨换行

`tests/e2e_single/open_replace.f`：写三条记录（304/305/306）再
`READ(10,*) r1` / `r2` / `r3` 逐条读回。

list-directed WRITE 每条记录**padding 到固定宽度**，所以第一条读完时流停在
该记录末尾的空白处；下一条 READ 必须**跨过换行**去下一条记录取值。
旧 `fscanf("%lf")` 自带这个行为（它会跳过包括换行在内的前导空白），而我的
`read_list_token` 前导跳过只认空格/制表符 → 把 `"\n"` 当成下一个 token →
解析失败 → `r2=0`、`r3=305`。

**修法**：前导空白跳过**包含换行**（`' '`/`\t`/`\n`/`\r`）—— 这就是
"当前记录读完就取下一记录"的 list-directed 语义。

**测试**（`tests/unit/test_list_directed_d_exponent.py`，现 5 条）：

* `..._bad_token_at_the_end_of_the_record_is_still_an_error` —— **(a) 的守卫，
  在 HEAD 上真红**（HEAD 打印 `OK`，应为 `ERR`）；
* `..._successive_reads_cross_record_boundaries` —— **(b) 的护栏。注意它
  在 HEAD 上是绿的**（HEAD 的 `fscanf` 本就跨记录），它拦的是"取 token 再
  解析"这一实现丢掉了该行为 —— 我那个中间版本上它是红的。两条性质不同，
  不应混称"红测试"。
* 3 个 stem × 4 配置现 **12/12 PASS**；两个修复都在我未提交的版本里。

#### 并发教训（第三次同类）

门禁跑到 30 分钟仍停在 TEST 1，查明是**我自己留下的孤儿进程**：先前那次
`sleep`/`ctest -I 96,215` 被 `pkill` 时只杀掉了 `ctest` 与 `xeigtstd`，
**复数精度的 `xeigtstc/xeigtstz`（cbal/cgbal/zbal）成了孤儿**（PPID=1），
8 个进程各烧了 45 分钟 CPU，与门禁抢核（load 一度 59–74）。
`gap_unf_cpp_write_clobbers_fortran_variant` 的 DIFF 即由此而来（清掉后
4/4 PASS）。**教训**：杀一批测试要用 `killpg`/按二进制名杀全，不能只杀
父进程；判结果前先确认没有残留进程。

### R49 — `sec` 驱动器写出失控（`read_list_token` 多消费了一个分隔符）

eddO 里 `ctest` 卡在 checkpoint 145 不再前进，`TESTING/sec.out`、`sec_64.out`、
`dec.out` 在**无界写出**（约 4GB/分钟，共涨到 ~22GB，我及时杀掉止损并清理）。
栈是

```
MAIN → schkee_ → schkec_ → sget40_ → stgexc_ → xerbla_
```

即 `sget40.f` 的读取循环（`READ(NIN,*) N,IFST,ILST; IF (N.EQ.0) RETURN`）
永远读不到哨兵，反复打印 XERBLA 消息。

**这与 R46 是同一类根因**（读取错位导致读-直到-哨兵 的循环不终止），
但 `sec` 在 **eddN 里是通过的**（eddN 第一秒就完成了 #38）—— 所以是
`50c60dad` 引入的回归。

**根因**：`fscanf` 成功时**不消费**结束该字段的分隔符（它停在分隔符**之前**，
把分隔符留在流里）；我的 `read_list_token` 把分隔符**吃掉了**。而
`~read_builder()` 的"记录边界修正"正是按**读取结束的位置**去探测/回退一个
字符的（`_record_ended_with_nl` + `fgetc`/`fseeko(-1)`），多消费一个字符就
使后续每次读取整体移位一字节，足以改变下一次读取看到的是哪个 token。

**修法**：读完 token 后把那个分隔符 `ungetc` 还回去，使成功路径的流位置
与 `fscanf` 完全一致。

**验证**（诚实记录方法与限度）：
* 单测 5 条 + 之前 3 个 e2e stem × 4 配置 **12/12 PASS** —— 未破坏已修的两处。
* **我一度用一个简化夹具（`bs3`）做对照，得出"R46 前后都错"的结论 —— 那是
  无效夹具**：`schkec` 会先调用 `SGET36/37/38/39`（各自从 `NIN` 读），
  挂起依赖那个上下文，从文件开头起读的简化夹具必然对不上。**结论未采信**。
* 真正的判据只有真实二进制：`sec` 在 eddN 通过、在 eddO 挂起。以此为准。

### R51 — `sec` 死循环：D 指数修复**暴露**出的真 bug（非回归）

**重要认知转折。** 我先前把 `sec` 的挂起归因为自己的改动（R49/R50：先猜"分隔符被消费"、
再用 `ungetc` "修"了一次）——**这个归因是错的**。逐层证据：

1. **token 流完全相同**：用真实 `f2c::read(5)`（经单元管理器）对 R46 前/后的 `io.h`
   各跑一遍 `sec.in`，`(N,IFST,ILST)` 序列与 `ftell` 位置**逐字节一致**；
2. **两版二进制对照**：我用 R46 前的 `io.h` 重编 `xeigtsts` 的 104 个对象并链接
   （`/tmp/xeigtsts_old`），对同一份 `sec.in`：**旧版 0.10 秒正常结束**
   （`All tests for SEC routines passed the threshold ( 501042 tests run)`），
   新版进入 XERBLA 刷屏；
3. **逐 token 解析对照**（`sec.in` 全部 5611 个 token）：

```
VALUE DIFF: -9.0D-01   fscanf=-9    new=-0.9
VALUE DIFF: -2.0D-01   fscanf=-2    new=-0.2
VALUE DIFF: -5.0D-01   fscanf=-5    new=-0.5
```

**所以**：旧版 `fscanf("%lf")` 把 `-9.0D-01` 读成 **-9**（在 `D` 处停下）；
新版按 Fortran 语义得到 **-0.9**（已逐例对照 gfortran）。eddN 里 `sec` 之所以
"通过"，是**带着错误数值**通过的 —— 我的修复是**正确的**，它把一个被掩盖的
死循环翻了出来（`sget40 → stgexc → strsen`，`STRSEN` 收到非法参数后反复
走 XERBLA 分支）。

**这意味着**：benchmark 的难点从"我的回归"变成了"**一长串被错误数值掩盖的
真 bug**"。每修好一处解析，就会有一段此前不可达的代码开始执行并暴露新问题。
这属于好消息（解析层已趋于正确），但要按新类别排查。

**顺带纠正两处我自己的错误**：
* R49/R50 两次提交（`3db1cd32` 的 `ungetc`）基于**未经验证的推断**，真实二进制
  证明无效 —— 教训：`fix_log` 里那些"简化夹具"多次给出与真实路径相反的结论，
  **判据只能是真实二进制**。
* 更早我把 checkpoint `145` 单次读数报成"推进很快"，实际是**冻结**（这些测试
  永不完成，checkpoint 自然不动）。

### R51 续 —— 根因找到并修好：列表读取**没有丢弃当前记录的剩余部分**

**真正的根因（一项基础 Fortran 语义）**：`READ(u,*)` 的输入列表被满足后，
**当前记录的剩余部分被丢弃**，下一条 READ 从**下一条记录**开始
（F2018 12.6.4.2）。这也正是驱动里 `READ(u,*) N` 不会把同行剩下的
`,IFST,ILST` 留给下一条语句的原因。

受控实测（三条 `READ(5,*) x`，输入三条记录 `1 2 3`/`4 5 6`/`7 8 9`）：

```
gfortran: R 1 4 7     ← 每条 READ 消费一整条记录
deepf2c:  R 1 2 3     ← 修复前：只取下一个 token，剩余留在流里
```

**为什么现在才爆**：`sec.in` 的记录形状正是"一条记录里有 3 个数、
`sget36/sget37` 的列表只要 1~3 个"（`READ(NIN,*) N,IFST,ILST` /
`READ(NIN,*) N`）。残留字段让后续每一次读取都错位，`sget40` 于是**跳过两个
哨兵**、把整个文件当数据吃光，然后在 EOF 处空转（gdb 实测 190 万次迭代、
N 恒为 3、ftell 冻结在 64543=文件末尾）。

**修法**：列表分支（`fmt == nullptr`）在析构里补上"丢弃当前记录剩余部分"
（`fgetc` 到 `'\n'` 或 EOF）。此前**只有格式化分支有记录边界处理**，
列表分支完全没有。

**验证**：
* 受控对照与 gfortran 一致（上面那个夹具）；
* **真实语料**：`sec` 现在 **0.10 秒正常结束**，且
  `All tests for SEC routines passed the threshold ( 501251 tests run)` ——
  **与参考 gfortran 构建的 501251 完全一致**（旧版是 501042：数值错时少跑
  209 个测试）。
* `tests/unit/test_list_directed_discards_the_record.py`（3 条）：
  受控对照、**反向红线**（读满整条记录的 READ 不得多跳一条）、
  真实语料 `sget36/sget40` 编译与循环形状。
  **红测试属性已验证**：禁用该 discard 块后第 1 条转红，恢复后 3 passed。

**这一轮我犯的错（记录备查）**：
1. R49/R50 把 `sec` 挂起误归因为"分隔符被消费"（`ungetc`），提交了两次
   —— 真实二进制证明无效。此前多次"简化夹具"给出与真实路径相反的结论。
2. 一度以为"旧版 `fscanf` 才是对的、我的修复破坏了它" —— 其实是旧版把
   `-9.0D-01` 读成 `-9`（错），修复把掩盖的死循环翻了出来。
3. 把 checkpoint `145` 单次读数当成"推进很快"，实为冻结。
4. 又一次**并发**跑 e2e 与单测（`never-run-two-gates-concurrently`）。

**守卫补充（我自己的回归）**：该 discard 块最初写在析构的 `else` 里 ——
但 **unformatted 读取的 `fmt` 也是 `nullptr`**，于是它在**二进制记录**上做
`fgetc`，吃掉了数据字节。门禁的 `gap_unf_cpp_write_clobbers_fortran_variant`
4/4 DIFF（禁用该块即 4/4 PASS，确认是我引入）。修法：条件收紧为
`else if (!is_unformatted)`。收紧后：unformatted 夹具 **4/4 PASS**、
8 条列表读取单测全过、12/12 e2e stem、`sec` 仍 **501251** 与参考一致。

### R52 — `ced`（复数 Schur 驱动）挂起：`clahqr` 不终止

eddQ 里 checkpoint 停在 **131**，`ced.out`/`csep.out` 增长到 3.3MB/674KB
（参考构建只有 3.5KB/1.6KB）。**先纠正一个我自己的误判**：我最初把"输出比
参考大"直接当成"写出失控"，但 `ced` 的 120KB 是**真实测试日志**，与 `sec`
那次"同一行为重复 4GB"性质不同。判据应当是**是否终止**。

**实测**：`ced` 不终止（30s→4053 行、60s→6720 行，持续增长），
参考构建 **0.13 秒 / 125 行**结束。所以这是**又一个挂起**，不是"跑得慢"。

**gdb 栈**：

```
#0 clahqr_    ← 卡在这里
#1 claqr3_
#2 claqr0_
#3 chseqr_
#4 cgeesx_
#5 cget24_
#6 cdrvsx_
#7 MAIN__
```

即复数 Schur 分解的 QR 迭代（`clahqr`，Francis 双重位移）不收敛 —— 而
`CGET24`/`cdrvsx` 报的 `CGEESX1 returned INFO=3`、`test=0.839E+07` 正是
"迭代次数超限 / 结果全错"的表现。

**已排除**：
* 不是 `n` 传参错误 —— 插桩 `cgees` 入口实测 `n` 取值 `0/1/2/3/5/10/20`
  全在预期集合内（唯一一次 `n=-1` 是 `cget24` 的**错误出口测试**故意传的，
  与 LAPACK 一致）；
* 不是 `gdb` 寄存器读数（我先前读到的 `N=-1`/`LDA=1065353216` 是取错寄存器
  的垃圾，已作废）；
* 不是 `cdrves` 的 `n` 被别名改写（`clacpy` 只读 `m`/`n`）。

**下一步**：定位 `clahqr` 为何不收敛 —— 那属于数值内核（复数 QR 迭代）
层面，与此前"读取/解析"类缺陷不同。

**教训（我第五次判断失误）**：用"输出大于参考"作为失控判据过宽；
`sec.out`（同一行重复到 4GB）与 `ced.out`（120KB 真实日志 + 不终止）
是两类问题，必须分别确认。

### R52 —— `SQRT`(泛型) 对复数实参发射了 `std::sqrt`，不是 `f2c::csqrt`

`ced`/`csep` 挂起的根因，一路收窄到最小可复现：

**最小对照**（同一个 2×2 复数矩阵，直接调 `chseqr`）：

```
参考:     chseqr info=0  W=(1.56916,1.1486) (3.43084,-3.1486)
deepf2c:  chseqr info=2  W=(nan,nan) (nan,nan)
```

`info=2` = `clahqr` 迭代次数超限。插桩 `clahqr` 的位移计算，第一次就出现：

```
SHIFT s=2.5 x=(-1.5,1) u=(-nan,0) ...
```

`u = SQRT(H(I-1,I))*SQRT(H(I,I-1))`（`clahqr.f:408`）—— **`u` 一开始就是 NaN**。

**根因**：`intrinsics.py:96` 把 `SQRT` **无条件**映射到 `std::sqrt`。而 `f2c_c8` 是
`struct { f2c_r4 r, i; }`（**不是 `std::complex`**），`std::sqrt(复数)` 于是匹配到
算术重载、逐分量开方：

```
std::sqrt(-1,1) = (nan, 1.0)        应为 (0.4550899, 1.0986841)
std::sqrt( 2,3) = (1.4142136, 1.7320508)  应为 (1.6741492, 0.8959775)
```

（注意：`std::sqrt(2,3)` 给出的是 **每个分量各自的平方根** —— `(sqrt2, sqrt3)`，
这正是"匹配到算术重载"的指纹；它不报错，只是静默地算错。）

运行期**已有**正确的复数实现 `f2c::csqrt`（`intrinsics.h:520`），且 `CSQRT` 已正确
映射到它 —— 但语料用的是**泛型 `SQRT`**，没有类型定向。

**修法方向**：让 `SQRT` 像 `MAX`/`MIN` 一样类型定向 —— 实参为 `f2c_c8`/`f2c_c16`
时发 `f2c::csqrt`，否则 `std::sqrt`。

**已排除**（都实测过）：`cladiv`/`sladiv` 数值正确、`f2c::pow` 对复数正确、
`n` 传参正确、`cgees` 的 `-4` 出自测试自身的错误出口用例。

**修法**（`intrinsics.py` + `expr_hir.py`）：
* `SQRT` 加入 `TYPE_DIRECTED_INTRINSICS`：实数 → `std::sqrt`，
  复数（`f2c_c8`/`f2c_c16`/`f2c_c32`）→ **`f2c::csqrt`**；
* `type_key_of_cpp_type` 现在也接受**复数**类型名（此前复数键被刻意排除，
  是为 MAX/MIN 设计的 —— 运行期没有复数 MAX/MIN，gfortran 也拒绝）；
* `_type_directed_name` 的优先级链加入复数键（在实数之前，复数最宽），
  否则复数实参永远轮不到查表；
* **`REDUCTION_TYPE_INTRINSICS` 不再由 `TYPE_DIRECTED_INTRINSICS` 整体派生**
  —— `SQRT` 是**逐元素**泛型（结果 kind 等于其唯一实参的 kind），
  与 MAX/MIN 的**归约**规则（对实参列表做 kind 提升）不是同一条规则。
  改回显式 `frozenset({"MAX","MIN"})`，并加断言测试保证两表在公共成员上一致。

**验证**：
* 受控对照：`sqrt((-1,1))` → deepf2c `0.4550899 1.0986841`，与 gfortran 的
  `0.4550898 1.0986842` **同在 float 精度内**（修复前因分量级开方得到
  `(nan, 1.0)`）；`sqrt(4.0)` 仍走 `std::sqrt`（**反向红线**）；
* 真实语料：`clahqr.cpp:181` 现发射 `f2c::csqrt(...) * f2c::csqrt(...)`
  （修复前是 `std::sqrt` 两次），`y` 那行的 `std::sqrt` 是实数、保持正确；
* `ced`/`csep` 的端到端确认需全量重建（约 12 分钟）后跑 edd。

> **订正一（精度措辞）**：我先前写"与 gfortran 逐位一致"是**错的**，那是在
> 6 位打印下比较得出的印象。实测末位差 1 ULP，因为 `f2c::csqrt` 走
> `std::sqrt(std::complex<float>)`（libstdc++ 内部经 `hypot`/double 再舍回
> float），gfortran 全程 float。两者都对，且此处 deepf2c 更接近精确值
> `0.45508986…`。**逐位相等从来不是目标**，缺陷（NaN / 分量级开方）在容差下
> 依然会被抓住 —— 分量级开方给出的实部是 `sqrt(2)=1.414`，与 `0.455` 差得远。

---

### R52 补记：排名是**类型**的事实，不是名字的字典序

第一版修法在 `_type_directed_name` 里写了一个**按名字排序**的优先链：

```python
for _k in ("f2c_c32", "f2c_c16", "f2c_c8",
           "f2c_r16", "f2c_r8", "f2c_r4", "int"):
```

它**碰巧排对了**，但把"哪个操作数支配"写成了运行期类型名的字典序 ——
而这两件事并不一致：字典序下 `'f2c_c8' < 'f2c_r8'`，于是 `(COMPLEX*4, REAL*8)`
会选出**实数**键，SQRT 又会退回 `std::sqrt`。也就是说：这个"修复"在
`MAX(A, B)` 的实数/复数混用上会**静默地把 R52 重新引入**，而现有测试一个都
不会响（坏例子的形状和红测试的样本不同 ——
见记忆 `gate-samples-must-cross-the-code-path`）。

它同时违反了**铁律 1**（不要在调用处比较类型名/自己排序），且被 `test_arch_guards`
的"禁止裸 `f2c_` 类型名字符串"守卫抓到 —— 旧的那一行只因为 `for ... in (`
里的 `in (` 而侥幸豁免，我把它换行后 exemption 就不再命中。

**第二版（提交 `1b0dd1e6`）**：把排名移到 `intrinsics.dominant_type_key()`，
**紧挨它所服务的表**，并且**写在类型上**而不是名字上：

```python
_NUMERIC_CLASS_RANK = {"int": 1, "real": 2, "complex": 3}
# 先比数值类（复数 > 实数 > 整数），同类再比 size
```

调用处 `_type_directed_name` 缩成一次 `dominant_type_key(...)` +
`type_directed_runtime_name(...)`，不再有名字列表、不再比较类型名。

**测试**钉住**权威函数**而不是某次发射结果：
`test_the_dominant_key_rank_is_by_type_not_by_name` 直接用
`(c8, r8)` 这一对 —— 正是字典序会答错的组合 —— 断言答案是 `f2c_c8`；
另加操作数顺序无关、同类取更宽、LOGICAL 不贡献键、数组按元素类型定键。

**顺带**：`test_the_reduction_set_is_derived_not_restated` 原先断言
`REDUCTION_TYPE_INTRINSICS == frozenset(TYPE_DIRECTED_INTRINSICS)`。R52 让两者
**合法地**分开（分派表含逐元素 SQRT），那条等式的真正诉求是**包含**：
归约必须都在分派表里，否则类型解析会去查一个不存在的名字。改为断言
⊆ + 非空 + 反向红线（`SQRT` 不得混进归约集）。

**验证**：全量单测 `1432 passed, 2 xfailed`（2:45）。

---

## R47 — `READ(*,*)` 发射单元 6（`*` 在**输入**位置是 INPUT_UNIT=5）

**语料事实**：`TESTING/EIG/{c,z,d,s}chkdmd.f90`（4 个文件）用

```fortran
      WRITE(*,*) 'M = '
      READ(*,*) M
```

这是真的从 stdin 要输入的驱动（gfortran 下会等你敲 M、N）。

**实测**（同一程序，stdin 给 `1 2 3`）：

```
源                     gfortran                deepf2c
READ(*,*) A    →   A=1（读 stdin）      A=0（读了 stdout，什么都没读到）
READ(5,*) B    →   B=2（读 stdin）      B=2（正确）
READ(*,*) C    →   C=3（读 stdin）      C=0（同 A）
WRITE(*,*) A,B,C →  1 2 3               0 2 0
```

**根因**（解析树已确认，非推断）：

| 源 | 解析出的 `unit` | `fmt` | 发射 |
|---|---|---|---|
| `READ(*,*) A` | `'*'` | `'*'` | `f2c::read(6)` ← 错 |
| `READ(5,*) B` | `5` | `'*'` | `f2c::read(5)` ✓ |
| `WRITE(*,*) …` | `'*'` | `'*'` | `f2c::write(6)` ✓ |

`io_hir._unit_str` 对 `"*"` **不分 io_type 一律返回 `"6"`**（`io_hir.py:210`），
而单元位置的 `*` 对输入语句表示 `INPUT_UNIT`、对输出语句表示 `OUTPUT_UNIT`
（F2018 12.5.6.2）。

**权威早就在**：运行时 `io.h:41` 有 `input_unit = 5` / `output_unit = 6`，
`ISO_FORTRAN_ENV` 的 `INPUT_UNIT`/`OUTPUT_UNIT` 已映射到它们
（`intrinsics.py` 的 `INTRINSIC_MODULE_CONSTANTS`），且单元 5 在
`unit_manager.get_fp` 里预连接 stdin（NASTRAN 混编路径正依赖 `READ(5,…)` 即
stdin）。**只是单元位置的 `*` 没去问这个权威。**

**修法**（一行，`_unit_str` 增加 io_type 判别）：READ → `f2c::input_unit`，
WRITE/PRINT → `f2c::output_unit`。文件里 `io_type` 已是既有的判别惯用法。

**为何一直没被门禁抓到**：`tests/` 里**没有任何**用例跨过这条路径
（`grep -rl "READ(\*, \*)" tests/` 为空）—— 正是记忆
`gate-samples-must-cross-the-code-path` 说的那种缺口。

**红测试已备**（在作业 tmp，未落库）：
`tests/unit/test_read_star_unit_is_input_unit.py` —— 发射红线（READ→5、
WRITE→6 反向）+ 运行红线（与 gfortran 逐值对照，stdin `1 2 3`）。

---

## R53 — `READ *, B`（省略单元）整条被解析丢空

**同一次探针发现，独立缺陷**：`READ` 不带括号时（`READ fmt [, io-list]`，
F2018 R1214 的第二种形式），解析树给出

```
{'io_type': 'READ', 'unit': None, 'fmt': '', 'io_list': []}
```

`fmt` 空 → `io_hir.py:731` 的 `no_format = True` → 发射
`f2c::read(6).unformatted()`，**并且 `b` 完全不在输出里**
（`READ *, B` 那行生成代码里没有 `b`）。

**语料影响：0** ——
`find benchmarks/lapack -name '*.f' -o … | xargs grep -nE '^\s*([0-9]+\s+)?READ\s+[^(]'`
计数为 0（命中的 16 行全是 `TESTING/*.in` **数据文件**里的英文说明，
不是 Fortran）。所以这是一个**潜在**缺口，不阻塞语料，暂不修。

**gfortran 语义**（实测）：`READ *, B` 从 stdin 读，即省略的单元 = 5，
且 `*` 仍是 list-directed。修的时候这两点都要对。

---

## R54 — 格式解析遇到未识别的 `R`/`B` 原地自旋（`ctest`/`dtest`/`stest` 挂死）

**现象**：门禁 TEST 5 里 `{c,d,s}test{,_64}` 共 6 个进程 `RN`（100% CPU）永不结束，
`.out` 停在第 27 行（矩阵类型清单末尾），`ctest.out` 里有一行乱码 `y^AS12.6,0`。

**机制**（perf 采样 + 探针实测）：`fortran_format_to_printf` 的 `parse_group`
循环条件是 `*p && *p != ')'`，**任何不推进 `p` 的一轮都会永远重读同一个字符**。
能造成这种情况的是 `case 'B'` 与 `case 'R'`：它们只识别部分拼写
（`BN`/`BZ`、`RN`/`RU`/`RD`/`RZ`），其余情形从一个裸 `break` 掉出去 ——
而注释写着 "leave it to default:"，`break` **到不了** `default:`。

**触发路径是畸形格式**：`alahd.f:154` 的 `WRITE(IOUNIT, FMT='( '' Matrix types:'' )')`
经 R55（下）变成 `"( '' Matrix types:'' )"`，其中 "ratios" 的裸 `r` 落进 `case 'R'`。

**探针边界**（逐字母扫描）：只有 `(B) (b) (R) (r)` 自旋，其余 28 个描述符正常；
`(RN,F8.3) (BN,I5) (BZ,I5) (SP,I5,SS,I5)` 全部正常。

**修法**：不在两个 case 上打补丁，而是**保证循环不变量** —— switch 之后若本轮未
消费任何字符，就按 `default:` 的行为输出该字符并 `p++`。这样每个 case（含将来
新增的）都满足让终止性显然成立的性质：未处理的拼写退化为"打印该字符"，而不是
"100% CPU 自旋"。**畸形格式必须保持可诊断（输出错），不能变成不可诊断（挂死）。**

**验证**：`(B)(b)(R)(r)` 返回 `B/b/R/r`；修饰符形态仍解析为 `%5d` / `%+5d%5d`。
红测试先行：修复前 3 个用例以 20s 看门狗超时全红（63.78s），修复后 3 passed（3.32s）。

---

## R55 — `FMT=` 的字符字面量不还原 Fortran 双写引号 `''`

**现象**：`WRITE(IOUNIT, FMT='( '' Matrix types:'' )')` 到达运行期时是
`"( '' Matrix types:'' )"` —— `''` 从未折成 `'`。格式解析器于是把 `''` 读成
"空字符串字面量"，把后面的 ` Matrix types:` 当**描述符**逐字符解析
（`T`=TR、`E`+`S`=ES…），产出乱码标记 → 进而触发 R54 的自旋。

**根因**：解码逻辑**一直都在** —— `io_hir._resolve_fmt` 会剥外层引号并折 `''`，
但前提是值**仍带外层引号**（`clean.startswith("'")`）。parser 的 `FMT=` 分支
先把引号剥掉了，前提永不成立。

**判据（缺陷边界的铁证）**：**同一个 WRITE 写成位置形式就是对的** ——
位置形式走 `parser.py:5523`（`io.fmt = self.advance().value`，保留原值）。

**修法**：哪些 specifier 保留引号由**消费方的契约**决定，而契约确实不同：
`FILE`/`NAME` 保留（区分字面量与变量引用）；`FMT` 保留（消费方要解码）；
`STATUS`/`ACCESS`/`FORM`/`BLANK`/`POSITION`/`ACTION`/`DELIM`/`PAD`/`ADVANCE`
是下游无解码器的裸关键字，引号仍须剥掉。

> **一次过宽的尝试**：我最初把所有字面量都保留引号，结果 5 个测试红
> （INQUIRE 系列 + list-directed 读）—— 边界就是这么画出来的，不是猜的。

顺带修掉 `strip("'\"")` 的第二重问题：它按**字符集**剥掉所有首尾引号字符，
而不是恰好一对外层引号；现在只剥一对。

**语义用 gfortran 钉死**：`'( '' It''''s here'' )'` 合法、打印 ` It's here`
（`''''` 折成两个引号）；`'( '' It''s here'' )'` 被 gfortran **拒绝**
（未闭合字面量）。所以测试断言"两种拼写产出一致"，而不是硬编码字面量。

---

## R52 续 — 复数与实数运算的结果是**复数**，不是实数的类型

**现象**：R52 前半修好了 `SQRT(复数变量)`，但 `ced` 仍 `INFO=2`。生成代码里
`clahqr.f:414` 的 `Y = S*SQRT((X/S)**2+(U/S)**2)` 依然是 `std::sqrt`。

**最小复现**：`SQRT((X/S)**2 + (U/S)**2)` → deepf2c `(NaN, 0.0)`，
gfortran `(0.0, 1.29099452)`。

**根因（不是"嵌套表达式没类型"）**：`_promote` —— "算术组合的类型"的权威 ——
对 complex+real **返回了实数操作数的类型**。这把 **KIND 与 TYPE 混为一谈**：

```
KIND(c4/r4)=4  KIND(c4/r8)=8  KIND(c8/r4)=8  KIND(c8/r8)=8
KIND(c4+r8)=8      ← 实数操作数贡献的是 KIND（分量宽度），结果仍是复数
```

于是 `(X/S)` 被定型为 `f2c_r4`，之后所有"这是不是复数"的判断都答否，
外层的泛型 `SQRT` 就选了 `std::sqrt`。

**修法**：返回"分量宽度提升后的复数"。宽度→类型用 `intrinsics.complex_type_name`
（`_COMPLEX_COMPONENT_WIDTH` 的逆，定义在它旁边防漂移；
`complex_ctor_name` 只能拼 c8/c16，表达不了 c32）。

**原单测就是在断言这个 bug**：它的注释写 "the complex result inherits the REAL
operand's **kind**"，然后断言的却是**返回类型是实数**。已改为：断言 KIND
（分量宽度，按 gfortran 打印的那个数）而类型保持复数，并加反向红线
（结果绝不等于那个裸实数类型）。

**验证**：`SQRT((X/S)**2+(U/S)**2)` 现在发 `f2c::csqrt`，与 gfortran **逐位一致**；
`SQRT(X)`/`SQRT(X*X)`/`SQRT(-X)` 不变。全量单测 1438 passed。

### R52c — `SQRT(CONJG(X))` 仍未修（0 处语料使用）

单独诊断：`CONJG` 到达类型解析 pass 时是**普通函数调用**（`is_intrinsic=False`），
查 `callee_signatures` 查不到 → `_call_type` 返回 None → 泛型 SQRT 退回扁平表的
`std::sqrt`。实测 `SQRT(CONJG(X))` = `(1.0, 0.0)`，gfortran = `(1.0987, -0.4551)`。

**语料命中 0 处**，故不阻塞门禁；修它属于"给泛型内建调用补类型"这类改动，
按"改类不改实例"另开。

---

## R56 — EDD 把"进程上限"当成"单测上限"下发（门禁被挂死测试拖半小时）

**现象**：`PER_TEST_TIMEOUT = 60` 设好了却不生效 —— ctest 命令行实收
`--timeout 1800`。

**机制**：EDD 的 `timeout=1800`（`edd_mods.py:223,255`）本来只是
**基准进程的上限**（必须比所有单测超时之和更宽），但 `bench_argv` 又把它
当作 ctest 的**单测**上限转发了出去。两个界限被同一个数顶替。

**修法**：LAPACK 的 `bench_argv` **不再转发** `env.timeout`，让 benchmark 脚本
自己的 `PER_TEST_TIMEOUT`（由参考端实测推出：整套 14.7s、最慢单测 `cnep` 11.0s
→ 60s ≈ 5.5×）生效。每个界限由知道自己在量什么的那一层拥有。

**效果**：同一棵有 2 个挂住驱动的树，benchmark 从 **~30 分钟**降到 **277s**。
自报也补上了 `ctest jobs: 8   per-test timeout: 60s`，让落盘的基线记录测量宽度。

---

## R47 已修 —— 并暴露出被它掩盖的 R57

`_unit_str` 现在按 `io_type` 决定 `*` 的单元（READ → `f2c::input_unit` 5，
WRITE/PRINT → `f2c::output_unit` 6），并问运行期已有的权威而不是写死数字。
`dchkdmd.cpp` 现在发 `f2c::read(5)`，与参考端一致。

### 门禁对照（gate4 → gate5）

| | gate4 | gate5 |
|---|---|---|
| ctest | 158 passed / 57 failed | **154 passed / 61 failed** |
| LAPACK other error | 3725348 | 3719183 |

**154 比 158 少了 4 个 —— 这不是回归，是修复该有的效果。** 差的正是
`xdmdeigtstd_ddmd` / `xdmdeigtstz_zdmd`（两精度 × 默认/`_64`）：

* 修复前：`READ(*,*)` 读 stdout → 拿不到 → M=0 → `Bad dimensions` →
  `STOP`（**返回 0**）→ ctest 判 **Passed**。测试**根本没跑**。
* 修复后：读到 `ddmd.in` 的 M=10/N=5 → 真的跑 → 崩溃。

也就是说：这 4 个之前是**假通过**，现在是**诚实的失败**。总失败数上升而
正确性判定变准，这是好事 —— 正是把"通过返回码"换成"看输出"的意义。

### R57 — `*dmd` 驱动 `free(): invalid pointer`（被 R47 掩盖的堆损坏）

`ddmd.out` 现在读出正确的 M/N：

```
 L Loop Index =            1
 M =           10
 N =            5
```

然后停止，`ddmd.out.err` 只有一行：**`free(): invalid pointer`**。
参考端同一个 `ddmd.in` 跑到 `Test completed.`（2.71s）。

这是**堆损坏/重复释放**，不是数值问题 —— 它在转译后的 `dchkdmd`（或它调用的
例程）里。修复前因为驱动在 `Bad dimensions` 就 `STOP` 了，这段代码从未被执行，
所以缺陷被**掩盖**。

**待查**：`free(): invalid pointer` 是 glibc 在 `free()` 时的判定，通常来自
越界写破坏了堆元数据，或对非 malloc 指针调用 `free`。下一步用 ASAN 或
`MALLOC_CHECK_` 定位第一次越界写，而不是直接猜是哪个 free。

---

## 门禁 TEST 5 剩余失败清单（gate5，61 个）

按根因聚类（**多数尚未定位**，此处只记录已确认的对照事实）：

| 组 | 数量 | 已知 |
|---|---|---|
| `*SVX` 家族（`GESVX`/`GTSVX`/`PPSVX`/`SYSVX`/`POSVX`…） | 40 测试 | LIN 测试器报 `test(4)` 失败；**参考端 0 行失败 vs C++ 端 4211 行**。链路 `*SVX → *GERFS → *LACON`。`test(4)=norm(X-XACT)/(norm(XACT)·FERR)`，实测值 `0.16777E+08` 与 `1/eps≈2^24` 吻合 —— 这提示 `FERR` 塌陷，但**该机制尚未验证**（探针链接参考库时 SIGSEGV，未取到 FERR 实测值）。 |
| BLAS `xblat2/3` | 8 | **R59**（见下）—— R58 修好文件名后暴露的 `YY` 零长数组段错误 |
| `glm` / `lse` | 8 | **R59**（见下）—— `X(5*NMAX)` 塌成 `x(0)`，`sckglm` 段错误 |
| EIG 复数簇（`ced`/`cgd`/`cgbal`/`cgbak`/`zed`/`zgd`/`zsb`/`zbb`） | ~24 | 复数系偏多；`ced` 已由 R52 两半修掉挂死，但仍有数值失败；尚未逐个定位 |
| `svd` / `se2` | 6 | 实/复皆有；尚未定位 |
| `*dmd` | 4 | **R57**（本轮新暴露） |

---

## R59 — 同名程序单元共存时，表达式维度塌成 0（`glm`/`lse` + BLAS 共 16 个测试）

### 症状

* `TESTING/EIG/schkee.cpp:131`：`f2c::arr<f2c_r4> x(0);` —— 源码是
  `X( 5*NMAX )`（`NMAX` = `PARAMETER (NMAX=132)`）。**同一语句**里的
  `TAUA(NMAX)`/`TAUB(NMAX)` 都正确渲染成 132。
  → `sckglm`/`scklse` 拿它当实参后写 `x[0]`，**SIGSEGV**（gdb:
  `smvch_` 风格的越界写，首次迭代 i=1 → x[0]）。8 个测试。
* `BLAS/TESTING/sblat2.cpp`：`aa(0)`、`xx(0)`、`yy(0)`（源
  `AA(NMAX*NMAX)`、`XX(NMAX*INCMAX)`、`YY(NMAX*INCMAX)`）。
  → `YY` 指针为 NULL（gdb 实测 `_p = 0x0`），`smvch_` 解引用 **SIGSEGV**。
  8 个 BLAS 测试器。

**规律**：纯标识符维度（`NMAX`）与二维（`D(NMAX,12)`）全对；
**任何含 `*` 的维度表达式都塌成字面量 `0`**。

### 根因 —— 占位符的"补写"打在了错的对象上（三处叠加）

1. **`src/passes/ast_to_hir.py:1746`** —— 表达式维度界
   （`d.upper_expr`，如 `5*NMAX`）在类型映射层无法表示，于是**有意**写入
   占位符 `"0"`，注释声明"权威值由 DeclResolutionPass 从 HIR 表达式重算"。

2. **`src/symbol_table.py:76-79`**（`enter_scope`）—— per-unit scope dict
   只按**单元名**做键（这个设计本身是对的：MYSTRAN 有三个同名 CONTAINS
   `GET_MAX_MIN_ABS` 必须共用一个 scope）。但两个**文件**声明同名单元时
   也命中这条复用规则，于是第二个文件的 `x` 覆盖第一个文件的 `x`（同一 key）。

3. **`src/passes/decl_resolution.py:143`** 的重算只遍历
   `gs.items_each_scope()` —— 第一个文件的 `HirSymbol` 已被挤出该 dict，
   成了**孤儿**，`items_each_scope` 再也看不到它，占位符 `"0"` 存活下来。
   而 lowering 读的正是这个孤儿（`stmt_hir._decl_emit_var`）。

**与批处理规模无关**：两个 7 行文件就能复现。LAPACK 里 32 位版先注册，
所以 `schkee.cpp`/`sblat2.cpp` 坏，`schkee_64.cpp`/`sblat2_64.cpp` 正确
（`sblat2.f` 与 `xblat2s_64_sources/sblat2_64.f` 都是 `PROGRAM SBLAT2`）。

这也解释了为什么**单文件转译永远是对的**、为什么"两个不同名的文件一起
转译"是个**假对照** —— 单元名不同就不冲突。

### 修复

`src/passes/decl_resolution.py` 新增 `_recompute_expr_extents(ctx)`：
按 **HIR 树**遍历每个 `HirDeclaration` 的 `HirSymbol`（递归 `contains`，
跳过 `is_meta`），对带表达式界的数组就地重算 extents。HIR 树按构造覆盖
每一个声明，因此不会有符号因为"按名字做键的表丢了它"而被漏掉。

放在 `_wrap_array_types` 之后：那时 `array_layout` 已经能从符号表查到
PARAMETER（如 `NMAX` → `nmax`），所以得到的字符串与既有正常路径一致。

### 验证

| | 修复前 | 修复后 |
|---|---|---|
| `schkee.cpp` + `schkee_64.cpp` | `x(0)` / `x(5 * nmax)` | **`x(5 * nmax)` / `x(5 * nmax)`** |
| `sblat2.cpp` + `sblat2_64.cpp` | `aa(0) xx(0) yy(0)` / 正确 | **两侧全部 `aa(nmax*nmax)` `xx/yy(nmax*incmax)` `z(2*nmax)`** |
| 两个同名 `PROGRAM DUP`，`REAL A(2*N)` | `a(0)` / `a(2 * n)` | **`a(2 * n)` / `a(2 * n)`** |

红测试：`tests/unit/test_same_unit_name_keeps_expr_extents.py`
（3 个用例：最小复现、真实语料、异名反向红线）。修复前 2 failed，
修复后 3 passed。

### 排除的可疑点（有实测依据）

* **不是"求值失败静默回退 0"**：`dim_bound_to_str` 在 `5*NMAX` 上**一次都没
  被调用** —— 真值全程都在 HIR 里（`HirBinaryOp(5, *)`），没有任何求值发生。
* `lower_to_cppir.py` 的 `_fold_param_type_extents` / `_fold_param_refs` /
  `_fold_imported_array_extents`：`schkee` 是 PROGRAM 不是 USE 导入数组，
  且这些只处理**已经正确**的 extent 文本。
* `mangle_external_module_extents`：只重写标识符 token，`['0']` 里没有
  标识符可匹配。
* `type_decl_pass._fold_int` / `_wrap_decl_dims`：那里确实存在**第二个**同形
  `"0"` 生产者（`d.dim_expr if d.dim_expr else "0"`，`upper_expr` 维度的
  `dim_expr` 是 `""`），但它写进 pass 局部的 `declared` dict，从不回写
  `global_symbols`，因此不是 emitter 读的那个对象。**原理上有同一个洞**
  （同样不问 `upper_expr`），若该 dict 将来变成权威会复现同一症状 —— 留作
  待观察，当前不是活因。

### 同源缺口的两处排查结论（**不改代码**，依据见下）

"孤儿符号"（被同名单元覆盖后挤出 scope dict 的那些）会同时漏掉
`items_each_scope()` 做的**另外两件事**。两处都查了，**都不修**，理由是不同
的：

**（a）`_set_cpp_names`(97) —— 缺口结构上不存在。**
所有取名字的地方（`stmt_hir._decl_safe_name` / `_decl_resolve_cpp_type`、
`expr_hir` 的引用点）都走 `gs.get(vname)`，拿到的是**幸存者**那份（已加 `_`
后缀）；而"能成为孤儿的名字"恰恰是那个 key 仍在 dict 里的名字。转义判定
`if vname.upper() in FORTRAN_INTRINSIC_TO_C` 又是**按名字**做的，所以孤儿
文件里对同一名字的每一处引用都通过 gs 得到同一个 `_` 后缀。孤儿对象里那份
陈旧的 `cpp_name` 从头到尾无人读取。

*实测*：327 个孤儿文件（由 manifest 算出；同名单元 248 个），其中 28 个声明
了转义 intrinsic 名 —— 逐个检查"声明了 `X_` 却仍出现裸 `X`"，**裸用 0 处**。
含 `sblat2.cpp`（真孤儿）的 `idim_` 正确。全语料再扫：582 文件 / 590 对
→ 裸用 0 处。

**（b）`_fix_array_extent_names`(125) —— 缺口是真的，但 LAPACK 触发不到。**
孤儿自己的 `cpp_type` 已是 `CppArrayType`，于是 `stmt_hir._decl_resolve_cpp_type`
直接用孤儿自己那份 extents、绕过 gs 幸存者，extent 里的**裸 Fortran 名**就不会
被换成 `cpp_name`。

*最小反例（7 行，两个文件同为 `SUBROUTINE DUP`，`DIM` 是哑元因此 extent 保持
符号字符串）*：

```fortran
      SUBROUTINE DUP(DIM)
      INTEGER DIM
      REAL A(DIM)
      A(1) = 1.0
      END
```

```
孤儿 l1.cpp:17    f2c::arr<f2c_r4> a(dim);     ← 裸 dim
幸存 l2.cpp:17    f2c::arr<f2c_r4> a(dim_);
l1.cpp:17:24: error: 'dim' was not declared in this scope; did you mean 'dim_'?
```

*但语料里这个形状不存在* —— 三重扫描均为 0：① 全语料 6795 个 .cpp 里**没有
任何数组 extent 引用 intrinsic 同名标识符**（转义形式 0 次、裸形式 0 次）；
② 枚举 extent 里所有未声明标识符，只剩 `static_cast` 里的类型名、
`std::array<int,…>` 的 `int/std/array`、浮点字面量碎片、COMMON 基址
`::sslct_`/`::claenv_`、runtime 调用 `f2c::max_int`、`_p_*` 形参 —— 无真实
泄漏；③ 语料里转义过的 intrinsic 名共 17 个，全部出现在数值/参数维度或普通
变量上，无一被用作数组 extent。

**结论**：(a) 不存在；(b) 是**潜在缺陷（latent）**，需要两个文件同名单元 +
哑元/变量作数组 extent 同时成立才会触发，LAPACK 不满足。不修 —— 没有语料
证据的修复无法被门禁验证，只是把风险从"已知"换成"未知"。若将来有语料踩到，
`_recompute_expr_extents` 的形状（按 HIR 树遍历）就是可复用的模板。

### R59 的门禁实测效果（gate6，提交 9eee6404）

| | gate5（修复前） | gate6（修复后） |
|---|---|---|
| ctest | 154 passed / **61 failed** | **174 passed / 41 failed** |
| LAPACK other error | 3719183 | 3605049（−114134） |
| LAPACK numerical error | 166010 | 166311 |
| BLAS numerical error | 5042 | 5042 |

**修掉 20 个**，与预测完全吻合：BLAS `xblat2/3` 8 个 + `glm`/`lse` 8 个 +
`*test_rfp`（s/d/c/z）4 个。TEST 1–4 全绿（NASTRAN95 3.511s、
MYSTRAN 45.393s 的 CPU 总计时）。

**剩余 41 个失败**（R59 之后）：

| 组 | 数量 | 备注 |
|---|---|---|
| EIG 复数簇 | 19 | `ced`/`cgd`/`cgbal`/`cgbak`/`zed`/`zgd`/`zsb`/`zgbal`/`zgbak`/`zbb`（32 与 `_64` 成对，`cgd` 只有 `_64`） |
| LIN 测试器 | 12 | `stest`/`dtest`/`ctest`/`ztest`/`dstest`/`zctest`（32 与 `_64` 成对） |
| `svd` / `se2` | 6 | 实/复皆有 |
| `*dmd` | 4 | **R57**（`free(): invalid pointer`，ALLOCATABLE 零长数组是合法的，已排除与 R59 同源） |

注：fix_log 更早那份"剩余失败清单"里的 `*SVX` 家族（40 个）**并不在 gate5
的 61 个里** —— 那是从更早的 gate 抄下来的陈旧记录，已由实测清单取代。

---

## R60 — 列表制导的 COMPLEX 读取与 END= （`ced` 等 EIG 复数簇 19 个测试）

### 症状

`xeigtstc < ced.in` **死循环**（60s 超时被杀）。`build_lapack/curr/TESTING/ced.out`
有 **3,223,930 行**，尾部 5 行一周期无限重复：

```
 N=    7, input example =***,  test( 3)=  654.
 N=    7, input example =***,  test( 9)=  654.
```

`***` 是 `I3` 被 `jtype >= 1000` 撑爆。参考实现只有 125 行、0.13s、无此输出。

### 两个缺陷，缺一不可

**(A) 列表制导读 COMPLEX 只吃一个 token。**
`src/runtime/io.h` 的 `read_builder::operator,(T&)` 类型分派链
（`is_fstring` → `f2c_i4` → `f2c_i8` → `f2c_r4/r8`）落到**裸 `else`**
`fscanf(fp, "%s", ...)`。整个 `io.h` 里 `f2c_c8` **一次都没出现**（`write.h`
有，读侧没有）。于是一个 COMPLEX 元素 = 一个空白分隔 token，token 的字节
被 `%s` 写进复数对象。

`ced.in` 的 CSX 段每条记录恰好放一个复数值，写成 **3 个 token**：

```
   5  3  0                    <- N NSLCT ISRT
 ( 0.0000E+00, 0.0000E+00)    <- 一个复数 = 1 条记录 = 3 个 token
```

Fortran（F2018 12.11.5）：`READ(u,*)(A(I,J),J=1,N)` 取 N 个**复数值**，一条
记录一个值 → N 条记录。运行时一个元素取 1 个 token → 约 N/3 条记录。
**每读一行少消费约 2N/3 条记录，流位置单向落后**，此后再也对不上，连终止
记录 `   0  0  0` 都读不出来。物证：`a(1,1)` 读成 `5.60519e-44` = 浮点
`0x00000028`，正是 token `(` 的首字节。

**(B) 列表制导读在 EOF 不置 `end_of_file`。**
列表制导分支（旧 2129-2218 行）**没有一处**给成员 `end_of_file` 赋值。EOF 时
`read_list_token` 返回 false → `got_token=false`、`feof(fp)=true`，于是
`else if (got_token || !feof(fp)) read_error = true;` **两边都不成立** —— 既不
置 `read_error` 也不置 `end_of_file`。而 `was_eof()` 读的正是成员，恒为 false，
生成代码里 `if (var.was_eof()) goto label_200;`（`END = 200`）**永不成立**。
到 EOF 后变量保持陈旧值 → `IF (N.EQ.0)` 永不成立 → `jtype` 无限自增。

### 修复

* 新增 `read_complex_pair(fp, re, im)`：**token 状态机**，识别
  `( 1.0, 2.0)` / `(1.0,2.0)` / `1.0,2.0` / `( 1.0 , 2.0 )` 四种写法都是
  **一个**复数值。逐 token 走：跳过 `(`、解析实部、按需取下一个 token 当虚部、
  吃掉独立的 `)`（不是 `)` 就回退，留给下一个值）。
  返回 1=读到值 / 0=什么都没读到（流不动）/ -1=token 坏了但已消费。
* `operator,(T&)` 加 `f2c_c8` / `f2c_c16` 分支。
* 列表制导分支在 `n == 0 && !got_token` 时按 `feof(fp)` 置 `end_of_file` 并
  `iostat_ptr.assign(-1)`，`ferror` 则置 `read_error`。**放在既有那条
  `else if (got_token || !feof(fp)) read_error = true;` 之后**，不动它原来的语义。

### 验证

红测试 `tests/unit/test_list_directed_complex_and_eof.py`（3 例：复数元素+记录
边界、EOF/was_eof 双向红线、语料记录形状前提）。修复前 2 failed → 修复后 3 passed。

端到端（重编 `cdrvsx.cpp` 后重链，**必须重编** —— 旧 .o 里内联的是旧头文件）：

| | 修复前 | 修复后 |
|---|---|---|
| 退出码 | 124（60s 超时） | **0** |
| 输出行数 | 3,223,930 | **2,136** |
| 结尾 | 5 行一周期无限重复 | **`End of tests`**（9.76s） |
| `CSX` 段 | 从未到达 | `544 / 2917` 数值失败（**与挂起无关的既有数值问题**） |

**踩过的坑（记录以免重犯）**：第一次验证时我只重链了 `xeigtstc`，用的仍是
09:35 编译的 `cdrvsx.cpp.o`，其中内联的是**旧 io.h** —— 于是"修复后仍死循环"。
必须重编引用该头的**每一个** .o。

---

## R61 — DATA 命名隐含 DO 丢掉了 body 的下标表（LIN 12 个 + svd/se2 6 个 = 18 个测试）

### 症状

* **LIN 测试器 12 个**（`stest`/`dtest`/`ctest`/`ztest`/`dstest`/`zctest`
  × 32 位与 `_64`）全部 **60s 超时挂起**，输出停在
  ` SLS routines passed the tests of the error exits`（参考实现继续到
  `SLS drivers 114660 tests` → `STS` → `SHH` → `End of tests`）。
* **EIG 的 `svd`/`se2` 6 个**秒级失败：`SBDSVDX` 返回 `INFO=N*2+1`、
  `test(1)=0.8389E+07`（= `1/eps`）、矩阵变 NaN、`se2` 还 SIGABRT。

两者是**同一个根因**。两个独立的子代理分别从"挂起"和"数值失败"两个方向
出发，各自走到同一行代码。

### 根因

`src/passes/ast_to_hir.py` 的两条**命名 DATA 隐含 DO** 路径只取 body 的
`name`，**丢掉 ArrayRef 自带的下标表**，用隐含 DO 计数器当唯一下标：

```python
arr_name = t.get("body", {}).get("name", "").lower()   # 只留名字
idx = int(start_val) + j * int(step_val)               # 计数器当唯一索引
pairs.append(HirDataPair(target=f"{arr_name}({idx})", value=ve))
```

`benchmarks/lapack/SRC/slaruv.f`（`dlaruv.f` 同）用 128 行这样的 DATA 建
乘同余发生器的乘子表：

```fortran
      DATA               ( MM( 1, J ), J = 1, 4 ) / 494, 322, 2508, 2549 /
      ...
      DATA               ( MM( 128, J ), J = 1, 4 ) / 545, 2366, 3801, 1537 /
```

正确展开是 `MM(1,1..4)`、`MM(2,1..4)`、…；实际生成的是 **128 组重复的
`mm(1) mm(2) mm(3) mm(4)`，每组都从 1 重新开始**。

**为什么无声**：`mm` 是 `f2c::arr<f2c_i4,2>`，单下标 `mm(1)` 落到
`arr::operator()(int)` = **0 基平坦访问**，正好命中 `MM(1,1)` —— 是真实元素，
所以既编译得过也跑得动。128 行全写进 `_p[0..3]`，**最后一行胜出**，
`MM(5..128, ·)` 与 `MM(1..4, 2..4)` 全为 0。

**后果链条**：`SLARUV` 读到 0 → `ISEED` 被写成 `(0,0,0,0)` → 这是 LCG 的
**吸收态**，`SLARND` 从此恒返回 `0.0` → `SQRT15` 的拒绝采样
（`IF (TEMP > SVMIN)`，`SVMIN = 0.1`）永不退出 → `stest` 挂起。
`svd` 一侧同理：`SLATMS` 产出 NaN 的 A → `SBDT0x` 报 `1/eps` →
`SBDSQR` 不收敛 → `SBDSVDX` 算出范数为 0 的奇异向量 → `INFO = N*2+1`。

**这个 bug 能活这么久**：只有当 body 的唯一一个下标**恰好就是循环变量**时
（`(A(I), I=1,N)`）才碰巧正确，而语料里绝大多数 DATA 隐含 DO 都是一维的。

### 修复

* `_expand_implied_do_target` 增加 `ArrayRef` body 分支：把 bound 变量代回
  **body 自己的下标表**（`mm(1, J)` → `mm(1, 1) mm(1, 2) …`）。
* `_pair_implied_do_array` 与 `_pair_data_named_implied` 都改为调用
  `_expand_implied_do_target` —— 原本是同一份错逻辑的**两份副本**。
* 顺带修掉一个潜伏缺陷：`new_vars[var] = val` 存的是**未规范化的** `"J"`，
  而 `_implied_do_call_arg_str` 用小写查找 —— 一直没暴露是因为此前
  `FunctionCall` body 的实参恰好都是数字字面量（查不到就原样返回，
  数字本来就该原样）。改成 `.lower()`。

### 验证

红测试 `tests/unit/test_data_implied_do_subscripts.py`（4 例：二维下标、
多行不互相覆盖、一维反向红线、语料前提）。修复前 2 failed → 修复后 4 passed。

| | 修复前 | 修复后 |
|---|---|---|
| 小样例 `MM(1,2) MM(2,3) MM(3,1)` | `[0, 0, 33, 8]` | **`[12, 23, 31, 8]`**（= gfortran） |
| `slaruv.cpp` 的 MM 表 | 128 组重复 `mm(1)…mm(4)` | **`mm(1,1)=494 … mm(128,4)=1537`**，512 项各不相同 |
| `stest` | 60s 超时（退出码 124），停在 `SLS … error exits` | **退出码 0，491 行，`End of tests`，3.06s**（参考 3.19s） |

全量单测 1453 passed, 2 xfailed。

### 验证方法上的教训（与 R60 同一个坑，第二次踩）

第一次验证失败是因为我重编了 `build_lapack/cpp_candidates/SRC/slaruv.cpp`
—— 那是 **09:35 用旧翻译器生成的**文件，里面还是 `mm(1) mm(2)` 平铺形式。
**改了翻译器就必须重新生成 .cpp**，不能只重编已有的 .cpp。R60 那次是
"改了头文件只重链不重编"，这次是"改了翻译器只重编不重生成"——同一类错误。

### 未修（已确认为独立缺陷）

* `maxval`/`minval` 对**零长数组**解引用 nullptr
  （`src/runtime/array_intrinsics_v2.h:87/92`）。Fortran 语义应返回
  `-huge`/`+huge`。真实触发点 `sbdsvdx.f:606`：`NSL=0` 时 `S(2:1)` 是合法
  空切片。这是 `se2` 段错误的直接原因。
* `SGEJSV` 的 test(19)/test(21)（`svd` 组 252/14820）在 R61 修好后从
  "被崩溃掩盖"变成可见，属**第三个独立缺陷**。

---

## R62 — `MAXVAL`/`MINVAL` 对零长数组解引用 nullptr（`se2` 组段错误）

### 根因

`src/runtime/array_intrinsics_v2.h` 的 `maxval`/`minval` 第一条语句就是
`T m = a.data()[0];` —— `capacity() == 0` 时 `data()` 是 `nullptr`，直接段错误。

Fortran 对零长数组有**定义好的**结果（gfortran 实测确认）：

```
 MAXVAL empty =  -3.40282347E+38   = -HUGE
 MINVAL empty =   3.40282347E+38   =  HUGE
```

真实触发点 `benchmarks/lapack/SRC/sbdsvdx.f:606`（生成 `sbdsvdx.cpp:326`）：

```fortran
                  EMIN = ABS( MAXVAL( S( ISBEG:ISBEG+NSL-1 ) ) )
```

`SSTEVX` 在区间内没有特征值时**合法**返回 `NSL = 0`，此时 `S(2:1)` 是空切片。

### 修复

`capacity() <= 0` 时分别返回 `-numeric_limits<T>::max()` / `+max()`。
补 `<limits>`。非空路径一字未改。

### 验证

红测试 `tests/unit/test_maxval_minval_empty.py`（2 例：零长返回 ±huge、
非空反向红线）。修复前段错误（退出码 -11）→ 修复后 2 passed。

---

## R63 — 生成前导的 ABI 宏重定义警告（`baseline.log` 里 6980×3 条）

### 症状

`build_lapack/f2c_log/baseline.log`（gate6，09:52）里每个生成 TU 打三条：

```
warning: "F2C_COMPILER_GFORTRAN" redefined     (6980 次)
warning: "F2C_ABI_GFORTRAN" redefined          (6980 次)
warning: "F2C_FC_GFORTRAN" redefined           (6980 次)
```

`6980` == 该次转换的 TU 数 —— 是个常数级噪音，淹没真正有用的告警。

### 根因

`src/abi/mangle.py` 生成的前导**无条件** `#define` 这三个宏，而构建又通过
命令行 `-DF2C_COMPILER_GFORTRAN -DF2C_ABI_GFORTRAN -DF2C_FC_GFORTRAN`
各定义一次（见 `build_lapack/compile_commands.json` 的编译命令）。两处都定义
→ gcc 报 redefinition。

**全语料只有这三个宏**，核对过：生成文件里的 `#define` 只有
`F2C_FC_GFORTRAN` / `F2C_COMPILER_GFORTRAN` / `F2C_ABI_GFORTRAN` 各 6794 次，
其余 `#define FOO_H` 是 include guard，不冲突。

### 修复

给生成侧加 `#ifndef` 守卫：

```python
def _d(name):
    return [f'#ifndef {name}', f'#define {name}', '#endif']
```

**为什么选"守卫生成侧"而不是"移除命令行 `-D`"**：后者要改 CMake 的
`target_compile_options`（构建系统），且会让生成文件在脱离构建系统时
**失去 ABI 自描述能力**。守卫让两条路径共存，生成文件保持自足。

### 验证（两种模式都要过 —— 只验"没警告"是不够的）

| 模式 | 宏是否定义 | 警告 |
|---|---|---|
| 带 `-D`（CMake 命令行） | ✅ | **无** |
| 不带 `-D`（生成文件自足） | ✅ | 无 |

关键是**不带 `-D` 时宏仍必须 defined** —— 否则等于用"能编译"换来了"ABI 选错"，
比警告严重得多。用 `-E -dM` 直接查预处理结果确认：两种模式下
`F2C_ABI_GFORTRAN` 都在，`F2C_ABI_PROC` 展开为 `name ## _`（gfortran 分支）。

`test_abi.py` + `test_cpp_emitter.py` 70 passed（它们用 `in lines` 子串断言，
守卫不影响）。

### 未处理（另一类，不属本项）

`baseline.log` 里还有两类警告，**与宏无关**，且修它们要动构建系统/数组形状：

* `-fdefault-integer-8 is valid for Fortran but not for C++`（3489 次）——
  **ifort 配置**把 Fortran-only 标志转发给了 C++ 编译器。GNU 侧已有
  `test_compile_commands_per_file_flags.py` 在守，ifort 侧是漏网的
  构建系统问题。
* `narrowing conversion ... f2c_i8 → int`（约 4800 次）——
  `std::array<int,2>{lda, 1}` 里 `lda` 是 `f2c_i8`。CLI 未开 `-Wnarrowing`，
  不计入警告噪音；LAPACK 维度上界远小于 2^31，无实际风险。
* `writing N bytes into a region of size N`（448 次，`-Wstringop-overflow`）——
  需逐个判断是否真越界，未展开。

## R64 — 无 handler 的 READ 撞 EOF 必须终止，而不是留下陈旧值

### 症状

`edd_loop allcpp` 报 `ctest: 0 passed, 0 failed` / "no tests ran"。追下去是
`ced` 一族写出 **GB 级**输出并拖垮 ctest：

```
cec.out 2.5G   cec_64.out 2.7G   zec.out 2.4G   zec_64.out 2.5G   (共约 16G)
```

ctest 自己 `std::bad_alloc` 退出（134），拿不到汇总行。

### 根因

`benchmarks/lapack/TESTING/EIG/cget36.f:135`（`cget38` 同）：

```fortran
   10 CONTINUE
      READ( NIN, FMT = * )N, IFST, ILST       ← 没有 END=
      IF( N.EQ.0 ) RETURN
      ...
      GO TO 10
```

它的终止**不靠** `N=0` 哨兵，而靠"输入耗尽时 READ 报错并终止程序"。gfortran 实测：

```
Fortran runtime error: End of file     (退出码 2，且不带 STOP 前缀)
```

运行期在 EOF 时只 `iostat = -1` 就返回，**不终止**。于是 `N` 保持上一轮的值，
`IF (N.EQ.0) RETURN` 永不成立，驱动反复重读已耗尽的输入 —— 每次经
`CTRSEN`→`XERBLA` 打两行。

gdb 现场：`#0 _IO_feof  #1 cget36_  #2 cchkec_  #3 MAIN__`。

这条路径**只有 R60 把复数矩阵读取修对之后才走得到** —— 在此之前 `cget36`
读到的矩阵是垃圾，输入流早已错位，根本到不了耗尽那一步。

### 修复

* `src/runtime/stop.h` 新增 `f2c::runtime_error(msg)`：打印
  `Fortran runtime error: <msg>` 并 `std::exit(2)`，**与 gfortran 逐字一致**。
  刻意不复用 `f2c::stop` —— 那是 STOP 语句，退出码 0。
* `src/runtime/io.h` 的 `~read_builder()` EOF 分支里，**只有在
  `end_label == 0 && err_label == 0 && !iostat_ptr.is_bound()`** 时才终止。

### 验证

新增 `tests/unit/test_unhandled_eof_terminates.py`（3 passed），三个形态各一条，
**只有"有没有 handler"这一处差别**：

| 形态 | 期望 | 实测 |
|---|---|---|
| 无 `END=`/`ERR=`/`IOSTAT=` | 终止（非零退出），且不再继续执行 | ✅ rc=2 |
| 有 `END=` | 不终止，走 END 分支 | ✅ rc=0，`END_BRANCH` |
| 有 `IOSTAT=` | 不终止，由调用方判断 | ✅ rc=0，`iostat < 0` |

端到端：`ced` 从 2.5G/exit 124 变成 `exit=2, 73KB`，stderr 与 gfortran 同文。

**注意**：R64 之后，`tests/unit/test_list_directed_complex_and_eof.py` 里观察
`was_eof()` 的那条探针**必须带 `END=`** 才能观察到（否则进程已终止）——
这正是这条路径的真实契约，已按此更新。

## R65 — `ABS(complex)` 的中间量溢出（`ced` 的 CES 段 326/3750）

### 症状

`ced` 的 CES 段：我 326/3750 失败，参考 3822 全过。失败**高度集中在**
test 4/5/6 与 10/11/12，且 **N=1 就开始**。

### 根因

`src/runtime/intrinsics.h`：

```cpp
inline f2c_r4 abs_complex(const f2c_c8& z) { return std::sqrt(z.r*z.r + z.i*z.i); }
```

Fortran 的 `ABS(complex)` 是**真模长**（`hypot` 语义），不会中间溢出；手写
`sqrt(r²+i²)` 在分量超过 `sqrt(HUGE)` 时先把中间量算成 inf。

语料路径（`SRC/cgees.f`）：

```fortran
anrm = CLANGE( 'M', n, n, a, lda, dum )        ← 类型 7 在 N=1 时元素 = OVFL*ULP = 1.01412048E31
if( anrm > bignum ) then; scalea = .true.; cscale = bignum; end if
if( scalea ) CALL CLASCL( 'G', 0,0, anrm, cscale, ... )   ← cfrom = inf
   → cfromc = inf; cfrom1 = inf*smlnum = inf == cfromc
   → mul = ctoc/cfromc = 1.0995e12 / inf = 0
   → A *= 0                                   ← 矩阵被清空
...
if( scalea ) CALL CCOPY( n, a, lda+1, w, 1 )  ← W 由回缩后的对角线填
```

回缩 `CLASCL('U', cfrom=cscale, cto=inf)` 在 A≡0 上不发生，于是 `W(1)=0`；而
`H` 已被 `*0` 清成 0、随后 `CHSEQR` 在 0 矩阵上产生 **NaN**（`SDIM` 与 `W`
对不上也源于此）。test 4/5/6 比较 `H(i,i) != W(i)`，`NaN != NaN` 恒真 → 恒失败。

gfortran 实测：

```
ABS(CMPLX(1.01412048E31, 0.0E0)) = 1.01412048E+31     ← 不溢出
ABS(CMPLX(3.0E0, 4.0E0))         = 5.0
ABS(CMPLX(1.0E30, 1.0E30))       = 1.41421351E+30
```

### 修复

`abs_complex` / `abs_dcomplex` 改用 `std::hypot`（内部按最大分量归一化）。
同类点一并修：`pow(f2c_c8, f2c_r4)` / `pow(f2c_c16, f2c_r8)` 的极坐标模长
也手写了 `sqrt(r*r+i*i)`。

### 验证

新增 `tests/unit/test_complex_abs_does_not_overflow.py` —— 先跑**红线**
（2 failed，第三条回归项本来就绿），修后 **3 passed**。

端到端（全量重建 7045/7045，0 error 之后）：

| 段 | 修前 | 修后 | 参考 |
|---|---|---|---|
| CEV | 110 out of 1122 | **All tests passed (1092)** | 1092 ✅ |
| CES | 326 out of 3750 | 130 out of **3822** | 3822 |

CEV 的测试数 1092 与参考**完全一致**；CES 的 3822 也对上了。

### 未修（R65 暴露出的下一层）

CES 剩下的 130 个失败**全部是 test(13)**，即排序段（`ISORT=1`），校验
`SDIM == KNTEIG`：

```fortran
      DO 170 I = 1, N
         IF( CSLECT( W( I ) ) ) KNTEIG = KNTEIG + 1
         ...
      END DO
      IF( SDIM.NE.KNTEIG ) RESULT( 13 ) = ULPINV
```

`CSLECT` 与 `CLCTSX` 都持有 `COMMON /SSLCT/` 与 `COMMON /MN/`，且
`CDRVES` 里的默认 `CSLECT` 依赖 `/SSLCT/` 的 `SELOPT`/`SELDIM`/`SELVAL/...`。
两处**各失败一次（IWK=1、2 相同）**，指向共享状态而非数值精度。下一轮从这里接。

## R66（待修）— CSX 段第 12 条输入记录起读错，导致 `ced` 读穿输入

### 现象

R64/R65 之后 `ced` 仍以 `exit=2 / Fortran runtime error: End of file` 收尾，
且 **CVX 段整个没跑**。根因是 CSX 段把输入读穿了 —— 不是 R64 的问题，
R64 只是把"读穿"从 GB 级输出变成了诚实的终止。

### 已定位的边界（下一轮从这里接手）

`CDRVSX` 的读入循环（`cdrvsx.f:818-827`）每轮读：

```fortran
      READ( NIUNIT, FMT = *, END = 200 )N, NSLCT, ISRT
      IF( N.EQ.0 ) GO TO 200
      READ( NIUNIT, FMT = * )( ISLCT( I ), I = 1, NSLCT )
      DO 170 I = 1, N
         READ( NIUNIT, FMT = * )( A( I, J ), J = 1, N )
  170 CONTINUE
      READ( NIUNIT, FMT = * )RCDEIN, RCDVIN
```

`ced.in` 的 CSX 段（第 28–523 行）**恰好 20 条记录**，第 523 行是终止行
`   0   0   0`，CVX 段从第 524 行开始（`grep -n "Data for the"` 可复核）。

在 `cdrvsx.cpp:370`（`CGET24` 调用前）下断点，逐条对比"文件里的记录"与
"运行期读到的值"：

权威做法（已在本轮搭好，下一轮直接用）：把 `cdrvsx.f` **复制到
`$CLAUDE_JOB_DIR/tmp`**、插一行打印，再与参考构建的既有目标文件链接：

```sh
D=build_lapack/_origin_release_tmp/TESTING/EIG/CMakeFiles/xeigtstc.dir
objs=($D/*.o); objs=(${objs:#*cchkee*}); objs=(${objs:#*cdrvsx*})
gfortran -O0 -o probe drv.f cdrvsx_p.f "${objs[@]}" \
  -L build_lapack/_origin_release_tmp/lib -ltmglib -llapack -lblas
```

（`-lcget24_`/`-lslasum_` 在库里没有，必须借 `xeigtstc.dir` 里那些 `.o`。）
探针确认：**参考恰好读 20 条**，与文件一致，干净收尾。

### 精确边界

用探针逐条打印 `RCDEIN, RCDVIN`，与我的构建在同一位置（`cdrvsx.cpp:370`，
`CGET24` 调用前）的读数对比：

| 记录 | 文件行 | 参考 `RCDEIN, RCDVIN` | 我的构建 |
|---|---|---|---|
| 1–10 | | 逐条**完全一致** | ✅ |
| **11** | 第 248 行 `4 2 0` | `0.33333, 0.12569`（= 文件第 266 行） | **`1, 3`** |
| 12 | 第 267 行 `4 3 0` | `1.0, 0.82843` | 头读成 `4 2 0` |

**记录 10 之前逐条吻合，分叉精确落在记录 11。** 关键线索：我的构建在记录 11
读到的 `(1, 3)` 正是**该记录自己的 `ISLCT` 行**（文件第 249 行 `1 3`）——
说明该记录的矩阵读取与 `RCDEIN/RCDVIN` 读取在读**相邻/重叠的行**，即
`DO 170` 的矩阵循环没有把它那 16 行（`N*N`）吃干净。

> 注意插桩陷阱：用 `sed -e '819i\...' -e '827i\...'` 时**第二条 `i` 会因前一条
> 使行号偏移而落到 RCD 读取之前**，打印出的是上一条记录的值 —— 本轮因此一度
> 误判成"整体位移一条"。插桩点要用常量行号一次算清。

### 已排除

* **不是 R64 引入的**：R64 之前是无限循环（同一处错位导致驱动反复重读）。
* **不是"每行一个复数"的布局**：把 CSX 段矩阵改写成"整矩阵一行"后重跑，
  失败次数与终止位置**完全相同**（CES 130、CEV 全过、仍在 CSX 后终止）。
  所以缺陷与元素换行无关，是 token 级消费的差。
* **不是 `ALAREQ` 吞掉了矩阵类型行**：`ALAREQ` 只在 `NMATS < NTYPES` 时读
  那一行，而输入给的是 `CSX 21` == `NTYPES`，不进 `READ`（`alareq.f:128`）。

### 下一轮的做法（不要再手搓输入解析器）

手工模拟 `CDRVSX` 的记录长度在本轮反复出错（把"每行一个复数"误当作
"A(I,1:N) 一条记录"，因此得出了与运行期不符的边界）。**直接用真正的
`CDRVSX` 写探针**：把它与 `CLATME`/`CLATMR`/`CGET24` 等依赖一起在
`$CLAUDE_JOB_DIR/tmp` 下编译（**只读 `benchmarks/lapack` 的源文件，不写回**），
在 `cdrvsx.f:819` 加一行打印，即可拿到"文件里到底有多少条、每条是什么"的
权威答案，再与运行期逐条对比。

### 影响面

`ced` 的 CSX 段测试数我 4419 / 参考 3994（多出的正是重复消费的记录），
CVX 段 5172 个测试**完全没跑**。这是 `ced` 恢复通过的最后一道坎。

## R67 — emitter 从不把 `END=`/`ERR=` 写进 chain，R64 因此误杀所有带 handler 的 READ

### 症状

R64 提交后门禁 TEST 1 从 **0 DIFF 变成 18 DIFF**：

```
read_end  read_end_empty  read_end_err  rewind   ← × 4 配置
data_10                                          ← × ifort 两配置（既有，另见下）
```

全是"进程以 2 退出"，输出里连夹具自己的分支都没打。

### 根因

`src/cpp_ir/emitter.py` 的 `_read_chain_str` 生成

```cpp
auto _f2c_r = f2c::read(10, "(i1)");        // ← 没有 .end(10)
_f2c_r, num1, num2;
if (_f2c_r.was_eof()) goto label_10;
```

—— `END=` 只变成**读之后**的一句 `goto`，**从不告知 builder**。而 R64 的
守卫恰恰是问 builder：

```cpp
if (end_label == 0 && err_label == 0 && !iostat_ptr.is_bound())
    f2c::runtime_error("End of file");
```

运行期看到的 `end_label` 恒为 0 → 把**每一条**带 `END=` 的 READ 都当成无
handler → 在它自己的 END 分支能跑之前就 `exit(2)`。

**单元测试当时全绿**，因为既有断言只查 `goto label_10`，没有任何一条把带
`END=` 的 Fortran 真跑一遍 —— 这是漏网的原因，也是本轮补测试的重点。

### 修复

新增 `_handler_chain(stmt)`，把 handler 写进 chain：

```cpp
auto _f2c_r = f2c::read(10, "(i1)").end(10);
_f2c_r, num1, num2;
if (_f2c_r.was_eof()) goto label_10;     // 分支照旧：跳转仍由它做
```

两者**不是冗余**：`goto` 负责跳，`.end()` 只负责让运行期别先退出。
内部读（`f2c::sscanf`）返回同一个 `read_builder`，同样接上。

### 验证

* `tests/unit/test_cpp_emitter_io.py`：把两条既有断言从"只查 goto"收紧为
  "还要查 chain 里有 `.end(N)` / `.err(N)`"，并补
  `test_read_without_labels_declares_none`（反向红线：无 handler 时**不许**声明）。
  48 passed。
* **新增 `tests/unit/test_read_end_reaches_its_branch.py`** —— 本轮回溯补上的
  端到端红线：转换 → 编译 → 运行 `READ(…,END=…)` / `READ(…,IOSTAT=…)` /
  无 handler 三种形态。3 passed。
* 全量单测 **1466 passed, 2 xfailed**。
* 门禁 TEST 1：**18 DIFF → 2 DIFF**（`read_end*`、`rewind` 全部修好）。

### 未处理：`data_10`（既有，与 R64/R67 无关）

`tests/e2e_single/data_10.f` 只在 **ifort 配置**失败：

```fortran
data (num(ind), ind=1,one+one) /12,34/     ← 期望 12 34，实测 12 0
```

**它没有任何 READ**，所以 R64/R67 在逻辑上不可能影响它 —— gate7（R64 之前）
里它就在 DIFF 列表里。根因已定位：

`ast_to_hir._expand_implied_do_target` 取隐含 DO 的上界用的是

```python
end = end_raw.get("value", 1) if isinstance(end_raw, dict) else int(end_raw)
```

`end_raw` 是 `BinaryOp(one + one)`，**没有 `value` 键** → `.get("value", 1)`
取到默认值 **1** → 循环只跑一次 → `num(2)` 从未被赋值。解析器给了正确的
`BinaryOp` 节点（已核对 `parse.json`），是这里没做常量折叠。

修它需要 AST 级的常量表达式求值器（`src/param_expr.py` 只认 HIR 节点，
`lower_to_cppir` 里那个 `_const_int` 是 HIR 专用且依赖 `param_values`）。
**这是 R61（DATA 隐含 DO）的同一片区域，单独一轮处理。**

## R68 — 稠密复数 `(-6.0,-6.0)` 的虚部去读了下一个 token（`ced` CSX 段读穿输入）

### 症状

`ced` 的 CSX 段读穿输入，`Fortran runtime error: End of file` 终止，
**CVX 段整个没跑**（参考里 CVX 有 5172 个测试）。CSX 段测试数我 4419 /
参考 3994 —— 多出来的正是重复消费的记录。

### 根因

`benchmarks/lapack/TESTING/EIG/ced.in` 的 CSX 段用**两种**复数写法：

```
( 5.0000E+00, 9.0000E+00)      ← 逗号后有空格：三个 token  `(`, `5.0,`, `9.0)`
(-6.0000E+00,-6.0000E+00)      ← 逗号后紧跟负号：**一个** token
```

R60 加的 `read_complex_pair`（`src/runtime/io.h`）把「逗号之后」一律当成
**下一个 token**：

```cpp
if (*q == ',') { t.comma = true; *q = '\0'; break; }   // 后半段被丢弃
...
if (t.comma) { if (!_cx_take(fp, t)) return -1; }       // 去读下一个 token
```

稠密形式于是：实部读对（`-6`），虚部去读**下一个 token** —— 那已经是
**下一条记录的实部**（`-7`）。最小复现：

```
输入                          实测       应为
( 5.0000E+00, 9.0000E+00)    (5,9)      (5,9)      ✓ 稀疏：三个 token
(-6.0000E+00,-6.0000E+00)    (-6,-7)    (-6,-6)    ✗ 稠密：一个 token
```

**位置流对但位置错**：每条记录多吃一个 token，累积到第 11 条记录整体错位，
最终读穿输入。这与权威探针（把 `cdrvsx.f` 复制到 tmp 插桩、链接参考构建的
`xeigtstc.dir/*.o`）给出的「记录 1–10 完全一致、**记录 11 分叉**」完全吻合；
插桩显示我的构建在记录 11 读到的 `(1, 3)` 正是该记录自己的 `ISLCT` 行。

### 修复

让 `_cx_take` 把**同一个 token 内**逗号之后的部分解析出来，而不是丢弃：

```cpp
struct _cx_tok {
    ...
    bool second = false;          // 本 token 内含虚部
    double second_value = 0.0;
};
```

`read_complex_pair` 在 `t.comma` 分支之前先取它：

```cpp
if (t.second) { im = t.second_value; ... return 1; }
```

**顺序是关键**：必须在 `if (t.closed) return 1;` 之前判断 —— 稠密形式的收尾
`)` 就在同一个 token 里，`closed` 也被置位，早退会让虚部停在 0。

### 验证

* 新增 `tests/unit/test_dense_complex_pair.py`：先跑**红线 3/3 命中**
  （未修状态），修后全绿。覆盖：
  1. 稠密形式两个分量都要读对（`(-6,-6)`、`(-7,-7)`、`(-1,-2)`）；
  2. **四种合法写法**（`( 1.0, 2.0)` / `(1.0,2.0)` / `1.0,2.0` /
     `( 1.0 , 2.0 )`）必须等价 —— 这正是 `read_complex_pair` 存在的理由；
  3. 反向红线：修稠密形式时不许顺手多吃一条（第 4 条必须完好）。
* 手工核对：省略虚部 `1.5)` 仍给 `(1.5, 0)`。

## R69 — DATA 隐含 DO 的上界是常量表达式时被当成 1（`data_10`，门禁 TEST 1）

### 症状

门禁 TEST 1 在 ifort 两个配置上 DIFF：

```
data_10 [i4_ifort] output diff
data_10 [i8_ifort] output diff
      C++: 12 0        Fortran: 12 34
```

**没有 READ、与 R64/R67/R68 无关**（gate7 的 DIFF 列表里它就在），但它卡在
TEST 1，让门禁无法推进到 TEST 3/4/5。

### 根因

`tests/e2e_single/data_10.f`：

```fortran
      integer one
      parameter(one=1)
      data (num(ind), ind=1,one+one) /12,34/
```

`src/passes/ast_to_hir.py` 的 `_expand_implied_do_target` 取上界用的是

```python
end = end_raw.get("value", 1) if isinstance(end_raw, dict) else int(end_raw)
```

`end_raw` 是 `BinaryOp(one + one)`，**没有 `value` 键** → 取默认值 **1** →
循环只跑一次 → `num(2)` 从未被赋值。解析器给的 `BinaryOp` 节点是对的
（已核对 `parse.json`），缺的是**把常量表达式折成整数**这一步。

`self._param_values` 里本来就有 `one -> 1`（`_precollect_param_values` 就是
干这个的，`DataRepeatCount` 已经在用它）—— 只是没被隐含 DO 用上。

### 修复

新增 `_ast_int_value(expr, param_values)`，对 `Literal` / `Identifier` /
`UnaryOp` / `BinaryOp` 做整数常量折叠，`param_values` 由调用方传入
（`_expand_implied_do_target` 多一个参数，两个调用点传 `self._param_values`）。

**折不出来时返回 `None`，不返回 1**：把"折不出来"当成"折成 1"会把不确定
静默变成**确定但错误**的数据。上游 `is_constant_expr` 已拦下不可折的输入，
所以 `None` 这条在实际语料里不可达，留作保险。

### 验证

* `tests/unit/test_data_implied_do_subscripts.py` 新增三条：参数表达式上界
  折成 2（红线）、字面量上界回归、不可折时不当成 1。**7 passed**。
* 端到端转换 `data_10.f`：修前只有 `num(1) = 12`；修后
  `num(1) = 12; num(2) = 34;`。
* 全量单测 **1469 passed, 2 xfailed**。

## R70（待修）— 读取跨物理行时消费错误（`zbal` 等 8 个纯 Fortran 测试器被 R64 终止）

### 现象

`edd_loop allcpp` 重转后的 ctest：**201 passed / 14 failed**。14 个里
`zbal`/`zbal_64` 的 stderr 是 R64 的 `Fortran runtime error: End of file`，
即**又是过度读取**（与 R66/R68 同类）。

### 已定位

`zchkbl.f:111-124` 的读入循环（无 `END=`，靠 EOF 退出）：

```fortran
   10 CONTINUE
      READ( NIN, FMT = * )N
      IF( N.EQ.0 ) GO TO 70
      DO 20 I = 1, N
         READ( NIN, FMT = * )( A( I, J ), J = 1, N )
   20 CONTINUE
      READ( NIN, FMT = * )ILOIN, IHIIN
      ...
      READ( NIN, FMT = * )( SCALIN( I ), I = 1, N )
```

生成的 `zchkbl.cpp` 与 Fortran **逐字对应**（`f2c::read(nin), n;` /
`f2c::read(nin), f2c::ido(...)`），所以问题不在 emitter。

**关键事实**（在生成代码里插桩 `fprintf` 得到，是权威）：

```
[ZCHKBL] read n=5 / example done      ← 逐个例子跑完
... 共 12 个：n=5,5,5,4,6,5,4,4,5,6,7,5
[ZCHKBL] read n=6
Fortran runtime error: End of file     ← 第 13 个的头部读取撞 EOF
```

参考构建同一输入：**13 个例子、rc=0、`End of tests`**。

而 `zbal.in` 里每个 `A(I,1:N)` 是**跨两个物理行**写的（5 个复数拆成 3+2）：

```
(0.10000D+01,0.10000D+01) (0.00000D+00,0.00000D+00) (0.00000D+00,0.00000D+00)
(0.00000D+00,0.00000D+00) (0.00000D+00,0.00000D+00)
```

Fortran 列表制导读取**会跨记录继续**直到列表填满；需要确认运行期在
"一条记录不够填满整个 `ido` 列表"时，是否把**消费掉的记录数**算对了。

### 已排除

* **不是 R68 的稠密复数**：独立探针验证 `(1.0D+01,1.0D+01)` 稠密、`D` 指数、
  `E` 指数、一记录多值，**全部读对**。
* **不是 emitter**：生成代码与 Fortran 逐字对应。
* **不是"多读几个值"**：追加 1~40 个填充值完全无效（仍 rc=2），说明是循环
  跑飞的形态，不是差一两个 token。

### 下一轮的做法

在 `read_complex_pair` / `read_list_token` 处插桩，打印**每次 `f2c::read`
语句消耗掉的记录数**，与输入的物理行数逐条对照，找出从哪里开始多算。
`zbal.in` 只有 355 行，是很好的最小样本。

### 影响面

`zbal`/`zbb`/`zsb` 共 6 个 ctest 用例（`_64` 各一），是 R66/R68 同一族
「消费边界算错 → 读穿输入」的第三例。

## R72 — 语句函数的调用被退回隐式类型（`zsb` 挂起 + 复数族大面积数值失败）

### 症状

`edd_loop allcpp` 重转后的 ctest：**201 passed / 14 failed**，其中

* `zsb`/`zsb_64` **挂起**（参考构建 0.00 秒、810 个测试全过）；
* 复数族（`zgd`/`zed`/`zsvd`/`znep`/`zsep`/`zse2`/`zgg`）**大面积**数值失败。

### 根因

`src/passes/expr_type_resolution.py` 的 `ExprTypeResolutionPass._call_type`：

```python
t = self._symbol_type(expr.name)      # 已经拿到正确的 f2c_r8
if isinstance(t, CppNamedType): return t
if isinstance(t, CppArrayType): return t
...
return default_implicit_cpp_type(...)  # ← 标量类型被这里无条件覆盖
```

**`t` 是 `CppFundamentalType`（标量）时没有 `return t` 分支**，声明好的类型被
隐式规则顶掉。

触发者是**语句函数**。`benchmarks/lapack/SRC/zlargv.f`：

```fortran
      DOUBLE PRECISION   CABSMAX, ABSSQ
      CABSMAX( FF ) = MAX( ABS( DBLE( FF ) ), ABS( DIMAG( FF ) ) )
```

语句函数**不在** `callee_signatures` 里（该表只收 unit / entry / CONTAINS 子程序），
于是走到最后一行；`CABSMAX` 以 `C` 开头 → 隐式 REAL → **`f2c_r4`**。

### 后果链（逐步实测）

1. `SCALE = MAX( CABSMAX( F ), CABSMAX( G ) )` 两个操作数 `cpp_type` 都是 `f2c_r4`；
2. `src/lowering/expr_hir.py` 的 `_type_directed_name` 据此选 `f2c::max_real`；
3. `f2c::max_real(f2c_r4, f2c_r4)` 把两个 **double 截成 4 字节** →
   |值| < 1e-38 时 `scale` **下溢成 0**；
4. `IF( SCALE.LE.SAFMN2 )`（`SAFMN2 = 2.002e-146`，double 常量）**恒真**，
   缩放 `SCALE = SCALE * SAFMX2`（`4.99e145`）恒为 0 → `GOTO 20` 的缩放循环
   **永不终止**；
5. ZLARGV 死循环 → ZHBTRD 挂起 → **`zsb` 挂起**。

这是**接口截断**，不是精度漂移。

### 修复

在 `_is_struct_name` 之后、隐式回退之前补上：

```python
if t is not None:
    return t      # 符号表已给出的标量类型就是答案
```

### 验证

* `tests/unit/test_statement_function_keeps_its_type.py`：**先跑红线**
  （未修时 `1 failed`），修后 `1 passed`。断言 `max_real` 不出现、`max_double` 出现。
* 端到端转换 `SRC/zlargv.f`：修前 `f2c::max_real`，修后 **`f2c::max_double`**。
* 全量单测 **1472 passed, 2 xfailed**。

### 影响面

不止 `zlargv`：**任何"符号表里有类型、却没有 `callee_signatures` 条目"的调用**
都会被退回隐式类型。语句函数是最典型的一类 —— 这个缺陷把所有语句函数的返回
类型都按名字首字母猜了一遍。

## R71 — USE 重命名的 kind 别名解析不到（`dbb`/`dsb`/`svd` 等带状矩阵族全灭）

### 症状

`edd_loop allcpp` 重转后 ctest **201 passed / 14 failed**，且数值失败面巨大
（LAPACK 183,681 个数值错误）。按失败**比例**排序，最高的全是带状矩阵例程：

| 驱动 | 失败率 | 例程 |
|---|---|---|
| `dsb` | **40%** (253/625) | DSBTRD |
| `dbb` | **35%** (1046/3000) | DGBBRD |
| `zsb` | **挂起** | ZHBTRD |

失败行全是 `ULPINV` 哨兵（`0.225E+16` = 1/eps），而且**从最小的用例
（M=1 N=2 K=1）就开始**。

### 根因（两处，缺一不可）

**（1）别名不被解引用。** `benchmarks/lapack/SRC/la_constants.f90`：

```fortran
    integer, parameter :: sp = kind(1.0)
    integer, parameter :: dp = kind(1.d0)
```

`SRC/dlartg.f90`：

```fortran
   use LA_CONSTANTS, only: wp=>dp, zero=>dzero, ...
   real(wp) :: c, f, g, r, s
```

解析器把 `Declaration.kind_name` 记成**重命名后的局部名 `wp`**，而**别名从来不是
符号**（`module_use_pass.py` 的注释就是这么写的）→ `eval_kind_constant` 的
`gs.lookup_global('wp')` 返回 None → 声明停在标志默认宽度 **`f2c_r4`**。

仓库**已有**这条真源：`ctx.module_rename_map`（`ModuleUsePass` 填、
`ExprTypeResolutionPass._symbol_type` 已在读），**唯独 kind 解析这条路没接**。

**（2）`KIND()` 不折叠。** `dp` 的值是 `HirFunctionCall(name='kind')`，而
`eval_kind_constant` **完全没有 call 分支** → 即使符号找到了也求不出值。
（`args` 里是 `HirCallArg` 包装，真正的表达式在 `.expr`。）

**只修 (1) 的实测结果是 `name='dp' -> None`** —— 别名解引用了、符号也找到了，
值仍求不出，宽度照旧错。所以两处必须一起修。

### 后果：接口截断，不是精度漂移

`DLARTG` 的 5 个形参按 4 字节编译，调用方在 XMM 里传 double，**被调方只读低
32 位**。实测 `DLARTG(2.0,3.0)` 返回 `c=5.26e-315, s=0, r=0` → Q/P 没被旋转 →
`DORT01` 的 `|1-0|=1` → `RESID = 1/ULP = 0.225E+16`。

受影响文件正好 8 个（全是 `use LA_CONSTANTS, only: wp=>dp/sp`）：
`dlartg`/`zlartg`/`dlassq`/`zlassq`（**错**）、`slartg`/`clartg`/`slassq`/`classq`
（`wp=>sp`，**巧合正确**）。这四个错例程被 78 个 `SRC/*.cpp` +
`TESTING/MATGEN/` 8 个调用。

### 修复

* `kind_resolution._resolve_unit`：用 `ctx.module_rename_map[(hu.file_id, unit)]`
  把 `kind_name` 解引用成模块里的原名再求值（结构体成员与普通声明两条路都接）。
* `const_expr.eval_kind_constant`：新增 `HirFunctionCall` 分支，折叠
  `KIND(<字面量>)`；宽度取自 `type_mapping.double_precision_size()` 这个既有权威，
  不自建宽度表。

### 验证

* 端到端：原样的 `dlartg.f90` + 原样的 `la_constants.f90`
  （`dp = kind(1.d0)`）→ 形参从 `f2c_r4` 变 **`f2c_r8`**；
  `zlartg`/`dlassq`/`zlassq` 三个同样转正。
* `tests/unit/test_use_renamed_kind_alias.py`：**先跑红线**（未修时 `1 failed`），
  修后 `2 passed`。两条断言分别钉住"别名被解引用"和"值被折出来"，
  并反向断言 `wp` / `kind(` 都不许漏进生成代码。
* 全量单测 **1473 passed, 2 xfailed**。

## R73 — 单元本地的 kind PARAMETER 查不到（`ddmd`/`zdmd` 的堆越界写，即悬置已久的 R57）

### 症状

`edd_loop allcpp` 第 2 轮：**205 passed / 10 failed**，其中 `ddmd`/`ddmd_64`/
`zdmd`/`zdmd_64` 的 stderr 是

```
free(): invalid pointer        /   munmap_chunk(): invalid pointer
double free or corruption (out)
```

这正是**悬置已久的 R57**（历次会话都记为"从未诊断"）。

### 根因

`benchmarks/lapack/TESTING/EIG/dchkdmd.f90`：

```fortran
      PROGRAM DMD_TEST
      use iso_fortran_env, only: real64
      integer, parameter :: WP = real64
      REAL(KIND=WP), ALLOCATABLE, DIMENSION(:) :: DA, DL, DR
```

`eval_kind_constant` 解析 `HirVariable` 时**只查 global 作用域**：

```python
sym = gs.lookup_global(name)
```

而一个程序单元自己声明的 PARAMETER 在**当前单元**作用域里。实测：

```
lookup_global('wp')  = None
lookup_current('wp') = HirSymbol(init_value=HirVariable(name='real64'), is_parameter=True)
```

查不到 → `DA`/`DL`/`DR` 停在标志默认宽度 **`f2c_r4`**（正确是 `f2c_r8`）。

### 后果：堆越界写，不是精度问题

`DLATM1` 按 `DOUBLE PRECISION` 往 4 字节分配里写 8 字节。valgrind 实测：

```
Invalid write of size 8
   at dlatm1_ → dlatmr_ → MAIN__
Address 0 bytes after a block of size 40 alloc'd
   at f2c::arr<float,1>::resize(int)
```

损坏在之后**任意一次** `free()` 才暴露 —— gdb 显示崩在
`dtrevc3_ ← dgeev_ ← MAIN__` 的 `free()`，与分配点相隔很远。这也是它长期
难诊断的原因：**症状位置与根因位置无关**。

### 修复

`const_expr.eval_kind_constant` 按 Fortran 作用域**由内向外**查：
`lookup_current` 优先，再回退 `lookup_global`。内层遮蔽外层正是 Fortran 语义。

### 验证

* 真实 `dchkdmd.f90`：`da`/`dl`/`dr`/`z` 从 `f2c_r4` 全部转 **`f2c_r8`**。
* `tests/unit/test_local_kind_parameter_shadows.py`：**先跑红线**（未修时
  `2 failed`），修后 `2 passed`。第二条是反向红线 —— 本地 `wp = real64`
  必须**遮蔽**模块里的 `wp = real32`，防止把作用域顺序改反。
* 全量单测 **1475 passed, 2 xfailed**。

### 与 R71 的关系

两者都在 `eval_kind_constant` 上，但**是独立的洞**：R71 是"别名不被解引用 +
`KIND()` 不折叠"，R73 是"只查 global 不查当前单元"。R71 修完后 `WP=real64`
这支**仍然**是 `f2c_r4`（已实测确认），所以必须分别修、分别钉。

## R75 — 同名单元共存时 kind 取自兄弟单元（`ddmd`/`zdmd` 仍未修好的那一半）

### 症状

R73 提交后重跑 `edd_loop allcpp`（第 3 轮），ctest **仍是 205/10**，
`ddmd`/`zdmd` 照旧 `free(): invalid pointer`。

而**同一个源文件单独转换**已经是对的：

| 转换范围 | `dchkdmd.cpp` 的 `DA` |
|---|---|
| 只有 `dchkdmd.f90` | `f2c_r8` ✅ |
| 整个 `TESTING/EIG` 目录（6794 文件） | `f2c_r4` ❌ |

### 根因

`benchmarks/lapack/TESTING/EIG/` 下**有四个同名程序**：

```
dchkdmd.f90   PROGRAM DMD_TEST   integer, parameter :: WP = real64
schkdmd.f90   PROGRAM DMD_TEST   integer, parameter :: WP = real32
cchkdmd.f90   PROGRAM DMD_TEST   integer, parameter :: WP = real32
zchkdmd.f90   PROGRAM DMD_TEST   integer, parameter :: WP = real64
```

而 `KindResolutionPass.run` 用的是

```python
gs.set_current_unit(hu.name.lower())     # ← 按**单元名**索引
```

四个单元都叫 `DMD_TEST` → 作用域互相覆盖 → `dchkdmd` 的 `REAL(KIND=WP)`
拿到了兄弟单元的 `real32`。**R73 的 `lookup_current` 因此反而更危险**：它找到了
一个符号，只是那是别人的。这也解释了为什么 R73 的独立验证通过、整目录却失败。

与 **R59**（同名单元共存）同一类缺陷：**按名字键控，而不是按单元本身**。

### 修复

在 `_resolve_unit` 里先收集**该单元自己的** PARAMETER 声明成一张表，
kind 选择器优先查它：

```python
own_params = {}
for _stmt in hu.body:
    if not isinstance(_stmt, HirDeclaration):
        continue
    # 用声明的 attributes，而不是 HirSymbol.is_parameter
    _attrs = {str(a).upper() for a in (_stmt.attributes or [])}
    if "PARAMETER" not in _attrs:
        continue
    for _sym in _stmt.variables:
        own_params.setdefault(_sym.name.lower(), _sym)
```

**踩到的第二个坑**：HIR 声明的 `HirSymbol.is_parameter` 是 **False**，
尽管源码写的是 `integer, parameter`（符号表里那份才是 True，声明里那份不是）。
第一版按 `is_parameter` 过滤，`nparams=0` 一个都没收到。改用
`Declaration.attributes` 才是权威。

### 验证

* 四文件一起转换：`dchkdmd` → `f2c_r8`、`schkdmd` → `f2c_r4`、
  `zchkdmd` → `f2c_r8`、`cchkdmd` → `f2c_r4` —— **各自用自己的 `WP`** ✅
* `tests/unit/test_local_kind_parameter_shadows.py` 新增第三条
  `test_same_named_units_keep_their_own_kind`（四个同名单元放一起，
  逐个断言宽度**且**反向断言没拿到兄弟的宽度）。**3 passed**。
* 全量单测 **1477 passed, 2 xfailed**。

### 教训

"单文件转换正确"**不足以**证明修复生效 —— 缺陷只在**整目录**的符号表状态下
才出现。R73 的验证正是栽在这里：我拿单文件转换当证据，而 6794 文件的真实
转换路径从未被那条验证覆盖。

---

## R74 — L 编辑描述符没有把 LOGICAL 读进来（BLAS `xblat2` 18 个例程 `WAS NOT TESTED`）

### 现象

`build_lapack/curr/BLAS/TESTING/sblat2.out` 全文只有标题、参数表和 17 行

```
 SGEMV      WAS NOT TESTED
 SGBMV      WAS NOT TESTED
 ... (17 行，到 SSKEWSYR2)
```

参考实现（`_origin_release_tmp/BLAS/TESTING/sblat2.out`）里这 17 个例程
**每个都跑了** error-exit 与 computational 两段，`sblat2.out` 完全没有
`WAS NOT TESTED`。**整个 Level-2 BLAS 的数值测试一个都没执行**。

### 根因：LOGICAL 在读侧根本没有分支

语料（`benchmarks/lapack/BLAS/TESTING/sblat2.f:276`）：

```fortran
   50 READ( NIN, FMT = 9984, END = 80 )SNAMET, LTESTT
...
 9984 FORMAT( A10, L2 )
```

`L2` 的开关就在输入的第 11-12 列：

```
SGEMV     T PUT F FOR NO TEST. SAME COLUMNS.
```

**两处缺陷合起来**：

1. `fortran_format_to_scanf` 把 `L` 翻成 `int_fmt`（`%d`），**宽度也被丢掉**：

   ```cpp
   case 'L': case 'l':
       { p++; for (int r = 0; r < repeat; r++) result += int_fmt; }
   ```

   `(A10,L2)` → `%10c%d`。`%d` 要 scanf 去念整数，而第 11 列是字母 `T`
   —— 转换失败。

2. 消费端 `read_builder::operator,(T&)` 的格式化分派链**只有**
   `is_integral_v<T>` 与 `is_floating_point_v<T>` 两支。`f2c_l4` 是包了
   `int32_t` 的 **class**（`common.h:121`），两个 trait **都为 false** ——
   两支都不进，`LTESTT` 一个字节都没被写过，停在初值 `0` = `.FALSE.`。

第三条推论：`TSTERR` 用**同一条** 9984 读，所以 error-exit 测试也一并被跳过。

物证（探针，改动前）：

```
scanf("(A10,L2)") = %10c%d
line1: flag=0        <- 输入是 'T'，应为 -1
line2: flag=0        <- 输入是 'F'，0 是巧合
```

### 修复

1. `fortran_format_to_scanf` 的 `L` 分支带上宽度 → `%<w>lc`；
2. `common.h` 加 `is_f2c_logical<T>`（`f2c_l1`/`f2c_l2` 是裸整数，不走这条）；
3. 消费端补 LOGICAL 分支：取域内**第一个非空白、非 `.`** 的字符，
   `T/t` → `.TRUE.`(-1)，`F/f` → `.FALSE.`(0)；空白域是 `.FALSE.` 而非错误；
4. 宽度默认值 `w = 1`（`Lw` 不写宽度只能是一个字符）；
5. **同一个缺陷类**在列表制导链（`READ(u,*)`）里也存在 —— 末尾是
   `n = fscanf(fp, "%s", (char*)&val)`，token 的原始字节被当整数写进对象
   （实测 `.TRUE.` 读出 `1431458862` = `'.','T','R','U'`）。一并补分支。

### 验证

* 红线 `tests/unit/test_formatted_logical_read.py`（6 条）：**改动前 5 failed**，
  **改动后 6 passed**。其中 `test_the_name_field_is_untouched` 前后都过 ——
  它是守卫（防止 L 分支把 A 的位置读错），不是红线。
* 反向红线特意在读数**之前**把 flag 预置成 `.TRUE.`：否则 `F` 读出的 0 与
  "根本没被写过"的初值 0 无法区分，断言会变成一条空样本。
* 全量单测 **1484 passed, 2 xfailed**。
* **端到端**：用新运行时把 `sblat2.cpp` 与它引用的 19 个 BLAS 实现重新链接，
  喂 `sblat2.in`：

  ```
  参考实现 WAS NOT TESTED = 0
  修复后   WAS NOT TESTED = 0
  ```

  17 个例程的 **CALLS / RUN / FAILED 计数与 Fortran 参考逐字一致**
  （如 `SGEMV COMPUTATIONAL TESTS: 3456 RUN, 0 FAILED`、
  `SGBMV ... 13824 RUN, 0 FAILED`），error-exit 段也全部执行。

### 遗留（另记，不属本条）

修复后的输出与参考仍有 **1 个前导空格**的差异：生成代码把
`FORMAT(' ', A10, ...)`（变量 `SNAME` 是 `CHARACTER*10`）写成了 **`A11`**，
`%11s` 右对齐于是名字右移一列。这是**翻译器**侧的 A 描述符宽度问题
（Fortran 源里根本没有 `A11`），不是运行时读侧的问题，且 ctest 只判返回码
—— 单列一条待修。

---

## R70 — 逗号前有空格的复数被多吞一个 token（`zbal`/`zbb`/`zsb` 等）

### 现象

`zbal`/`zbal_64` 的 stderr 是 R64 的 `Fortran runtime error: End of file`
（`zchkbl` 的读入循环无 `END=`，靠 `N=0` 哨兵退出）。参考构建同一输入
**13 个例子、rc=0**。

### 定位（本轮完成）

写了一个只依赖运行时的探针（`/home/lurker/.claude/jobs/661d8045/tmp/r70/ex13.cpp`），
复刻 `zchkbl.f` 的读取序列并报告**每条 READ 语句的起止物理行**。第 13 个例子
（`zbal.in:324` `N=6`）的第一个 `A` 块读出：

```
  A 第1行  起于 325 停于 327 : (1,0) (1e+120,0) (0,0) (0,0) (0,0) (1e-120,0)
```

**第 6 个值来自第 327 行**，而 325-326 两行本身就够 6 个值 —— 中间**丢了一个**。

输入第 326 行：

```
(0.0000D+00,0.0000D+00)  (0.0000D+00 ,0.0000D+00) (0.0000D+00,0.0000D+00)
                              ^^^^^^^^^^^ 逗号前有空格
```

中间那个值 `(0.0000D+00 ,0.0000D+00)` 被**拆成两个 token**：

```
token2 = "(0.0000D+00"      token3 = ",0.0000D+00)"
```

### 根因（`src/runtime/io.h` 的 `read_complex_pair`）

```cpp
if (!t.comma) {
    // `( 1.5` — 逗号（和虚部）在下一个 token
    if (!_cx_take(fp, t)) return -1;      // 取到 token3：逗号、数值、')' 齐全
    if (t.empty) { if (!_cx_take(fp, t)) return -1; }
    if (t.comma) {                        // ← 缺陷：又取了 token4
        if (!_cx_take(fp, t)) return -1;
    }
}
```

token3 到手时**一个值已经完整**（实部来自 token2，虚部 = token3 的数值，
`t.comma`、`t.number`、`t.closed` 全为真）。但 `if (t.comma)` 只看逗号标志，
不看"数值是否已经拿到"，于是又 `_cx_take` 一个 —— **把下一个值吞掉**。

每出现一次「逗号前有空格」就丢一个值，于是流位置单向漂移；第 13 个例子
偏移 3 行，`A` 块读进 `AIN` 的数据，`SCALIN` 再撞 EOF。

红线探针实测（改动前）：

```
space_before = (1,2) (3,5) (0,0)     ← 第二个值的虚部读到了第三个值上，第三个值被吞
space_after  = (1,2) (3,4) (5,6)     ← 本来就是对的
dense        = (1,2) (3,4) (5,6)     ← 对的
padded       = (1,2) (3,4) (5,6)     ← 对的
```

所以**只有「逗号在 token 前面」这一种写法是坏的**。
`zbal.in` 里两处：第 326 行与第 349 行（后者是 `( 0.000...`，括号后有空格，
走 `t.empty` 分支，不受影响）。

### 修法（下一轮）

`t.comma` 表达不了这件事 —— 它在两种相反的情形里都为真：

| token | `comma` | `number` | 含义 | 该不该再取一个 |
|---|---|---|---|---|
| `,0.0000D+00)` | 真 | 真 | 逗号在数值**之前**，虚部已在手 | **不该** ← 缺陷 |
| `(3.0D+00,` | 真 | 假 | 逗号在数值**之后**，虚部在下一个 token | **该** |

所以不能简单写成 `t.comma && !t.number`（那会把第二行弄坏，而
`(3.0D+00, 4.0D+00)` 是**本来正确**的写法）。要在 `_cx_tok` 里区分
「逗号是在扫到数值之前还是之后被看到的」：

```cpp
bool comma_after_number = false;   // token 形如 `1.5,`：逗号在数值之后
```

`_cx_take` 的分割循环在遇到 ',' 时若 `p != q`（数值部分非空）即置位。
然后 `read_complex_pair` 的 `if (!t.comma)` 分支改为：

```cpp
if (t.comma && !t.comma_after_number) {  // 虚部已在手，不要再消费
    im = t.value;
    /* 处理可能的独立 ')' */
    return 1;
}
if (t.comma) {                            // `(3.0D+00,` → 虚部在下一个 token
    if (!_cx_take(fp, t)) return -1;
}
```

两行数据：

* `(1.0D+00,2.0D+00) (3.0D+00 ,4.0D+00) (5.0D+00,6.0D+00)`
  → 改动前 `(1,2) (3,**5**) (0,0)`（第三个值被吞）；改动后 `(1,2) (3,4) (5,6)`
* `(1.0D+00,2.0D+00) (3.0D+00, 4.0D+00) (5.0D+00,6.0D+00)` → 改动前后都对

与 R68 是**同一个函数的两半**：R68 修的是稠密形 `(-6.0,-6.0)`，
这条是逗号在数值之前、两侧带空白的稀疏形。

### 验证计划

* 红线：探针断言 `(0.0000D+00 ,0.0000D+00)` 与 `(0.0000D+00, 0.0000D+00)`
  都只消费**一个值**（下一个 token 不被吞）；反向断言稠密形与
  `( 1.5 , 2.5 )` 仍只算一个值。
* 端到端：探针跑完 `zbal.in` 应得 **13 个例子**且停在第 355 行的 `0` 哨兵。

---

## R76 — 同名单元共用作用域，COMMON 成员长度取自别的单元（BLAS `_64` 的 error-exit 全灭）

### 现象

R74 让 BLAS 的 error-exit 测试**第一次真正执行**（此前 `TSTERR` 也读不进来），
于是暴露出它们**全部失败** —— 只在 ILP64 变体上可见：

```
sblat2_64.out:21:  SGEMV      ERROR-EXIT TESTS:        6 RUN,        6 FAILED
                    *** XERBLA_64 was called with SRNAME = SGEMV_64  instead of SGEMV ***
```

非 64 变体 0 FAILED。参考构建两边都是 0。

### 根因

生成代码里同一个 COMMON 成员在两个单元中长度不同（`sblat2.cpp`）：

```cpp
void xerbla(...) {                                     // 3074
    f2c::common_ref<f2c::fstring<32>> srnamt = {};     // ← 错，应为 10
void MAIN__() {                                        // 3112
    f2c::common_ref<f2c::fstring<10>> srnamt = {};     // ← 对
```

Fortran 源两处都是 `CHARACTER*10 SRNAMT`（`sblat2.f:156` 与 `:3413`）。
32 是 `COMMON /SRNAMC/` 块的**总字节数**，说明这一处的成员类型来自
**块布局**而不是本单元的声明。

`src/lowering/common_hir.py:_emit_common_member_binding` 的取值顺序是
`per_unit_type = gs.lookup_current(mname)[.cpp_type]`，取不到才回退到
`m.type`（合并布局）。**单文件**转 `sblat2.f` 得到正确的 `fstring<10>`；
**整目录**转就变成 32。

区别在于：`ScopedSymbolTable._unit_scope` 是**按单元名索引**的
（`symbol_collector._scope_name_for` 只返回小写单元名）。语料里有
**14 个 `SUBROUTINE XERBLA`**，其中

```
benchmarks/lapack/TESTING/EIG/xerbla.f:90    CHARACTER*32       SRNAMT
benchmarks/lapack/BLAS/TESTING/sblat2.f:3413 CHARACTER*10       SRNAMT
```

两个 `XERBLA` 共用一个 scope，`enter_scope` **故意**合并同名单元 ——
于是转 BLAS 的 `XERBLA` 时 `lookup_current('srnamt')` 命中的是 EIG 那个
`CHARACTER*32`。`MAIN__` 不重名，所以它是对的。

### 后果链

`fstring<32>` 按 32 字符读 `/srnamc/_[10]`，其后的内存被定义成 NUL 而非空格
→ `LEN_TRIM(SRNAMT) = 32` → `SRLEN = MIN(LEN_TRIM(SRNAME), 32)`。
`SRNAME` 在 `_64` 里是 `'SGEMV_64 '`（`LEN_TRIM = 8`）→ `SRLEN = 8` →
比较 `'SGEMV_64'` vs `'SGEMV   '` → 不等 → 每个 error-exit 用例都失败。
非 64 变体 `SRNAME = 'SGEMV '`（`LEN_TRIM = 5`）→ `SRLEN = 5` → 比前 5 个
字符相等 —— **侥幸躲过**，这就是为什么只有 `_64` 变体暴露。

### 与 R59/R75 是同一个根因

* **R59**：两个同名单元 → 表达式 extent 塌成 0
* **R75**：四个同名 `PROGRAM DMD_TEST` → kind 取自兄弟单元
* **R76**：两个同名 `XERBLA` → COMMON 成员长度取自兄弟单元

三次都是 `_unit_scope` **按名字键控**。R75 的修法（在 pass 内自建本单元
参数表）只治了 kind 一条路；R76 走的是 lowering 的
`common_hir._emit_common_member_binding`，另一条路。

### 修法（已落地）

`_unit_scope` 从「按单元名」改成「按 `(file_id, unit_name)`」：

* `enter_scope(unit_name, file_id="")` —— 注册端带上 `hu.file_id`
  （`symbol_collector.py`），并维护
  `_unit_name_keys: name -> [key, ...]`（注册顺序）。
* `set_current_unit(unit_name, host_name=None, file_id="")` —— 精确键存在
  就用它；**不存在则回退到该名字已注册的第一个键**（不是新建空 dict）。
  这条回退是必须的：`enter_scope` 才是注册权威，消费方拿不到或给错文件时
  必须仍能看到已收集的声明（否则 `ArrayResultPass` 那类"测试直接
  `enter_scope("arr_fn")`"的用法会得到一个空作用域，声明全看不见）。
  名字**确实**有歧义时精确键就在表里，走的是精确分支 —— 这才是 R76 修好的。
* `lookup_current` / `lookup_in_unit(name, file_id="")` 按键查；
  `lookup_in_unit` 不带 file_id 时按注册顺序扫所有同名键（保持"任一命中"
  的旧语义，避免把唯一名字的解析弄丢）。
* 新增 `current_unit_key()` / `set_current_unit_key(key)` ——
  存/还原**键**而不是名字。`expr_hir` 原来存 `gs._current_unit` 再
  `set_current_unit(saved)`，元组化后既会崩、按名字还原也会跳到兄弟单元。

调用点：`set_current_unit` 真实单元名 50 处（其中 21 处原本就有
`file_id`，只是被丢掉了），`enter_scope` 1 处。

**踩到的坑**：第一次改完 3 个单测回归（`ArrayResultPass`、`la_isnan`、
`sisnan`）。前者的成因就是上面那条回退缺失。后两者是 `hu.file_id` 没传
到 `expr_type_resolution` / `param_resolution` / `stmt_func_detect` /
`forward_decls` / `save_param_pass` —— 我的机械替换只匹配了
`set_current_unit(X.name.lower()
...host_name=...)` 的换行形态，
`host_name=` 写在同一行的漏掉了。**逐个补齐后才真正修好**；只改"看来
相关"的那几处是不够的。

### 影响面（预估）

BLAS `_64` 的 error-exit 全族（`cblat1_64` 1723、`sblat1_64` 1965、
`zblat1_64` 604、`sblat2_64`/`dblat2_64` 96、`sblat3_64`/`dblat3_64` 229），
以及任何「同名单元 + 该单元声明了同名 COMMON 成员」的组合。

### 验证

* 红线 `tests/unit/test_same_named_units_keep_their_own_scope.py`：
  两个同名 `XERBLA` + 不同 `SRNAMT` 长度，**改动前 failed，改动后 passed**。
* **真实语料形状**：整目录同时转 `BLAS/TESTING/sblat2.f` 与
  `TESTING/EIG/xerbla.f`，`sblat2.cpp` 的 `xerbla` 两处都是
  `f2c::fstring<10>`（改动前是 32）✅
* 全量单测 **1489 passed, 2 xfailed**（含 R38-A/R38-B 两条原本被回归打红的）。

---

## R77 — 符号标注写错作用域（`schkee_64.cpp` 缺 `lse`，门禁 BUILD 阶段失败）

### 现象

`edd_loop allcpp` 连续两轮在 **BUILD 阶段**失败（不是测试失败）：

```
schkee_64.cpp:233:5: error: 'lse' was not declared in this scope
```

生成代码里 `lse` 只有使用、没有声明。全量产物比对（6794 个文件）：

```
schkee_64.F / dchkee_64.F / cchkee_64.F / zchkee_64.F    ← 只有这 4 个
差异：仅一行 `    f2c_l8 lse = {0};` 缺失
```

这 4 个单元各声明 28 个 LOGICAL，**只有 `lse` 一个丢**，其余 52 个符号与非 64 版本逐个相同。
源文件（`s/d/c/zchkee_64.F:1070`）里 `LSE` 声明得好好的；`parse.json` 里也在；
Phase 1（pass 00-07）之后仍在（`"lse"` 引用数恒为 168）。

### 触发条件

**全量文件集 + `--tree-root` 同时**。二者缺一不复现：

| 样本 | lse |
|---|---|
| 4 文件子集 + tree-root | 1 |
| 全量，无 tree-root | 1 |
| **全量 + tree-root** | **0** ← 复现 |

### 根因

`SymbolCollectorPass._annotate`（phase 2，给每个单元标注名字用法）设当前单元时
**没带 file_id**：

```python
self._symbols.set_current_unit(self._scope_name_for(hu), host_name=host_name)
```

R76 把作用域键改成了 `(file_id, unit_name)`，并让「精确键不存在时回退到该名字
第一个注册的键」。于是给 `xeigtsts_64_sources/schkee_64.F` 打标注时，解析到的是
`TESTING/EIG/schkee.F` 的作用域。

**为什么是写侧**：`_annotate_unit_usage` 会**铸造**符号
（`self._symbols.declare_current(cname, sym)`，为隐式外部调用目标建 `is_external`
符号）。R76 修的是**读**侧（同一缺陷的另一半）。

**为什么只有 `lse`**：`LSE` 这个名字被该单元**既当变量又当函数地引用**
（`LSE = LSAMEN(...)` 赋值 + `ELSE IF( LSE )` 判断），于是 `collect_func_calls`
把它收进 `call_names`，`_annotate_unit_usage` 为它 `declare_current` 一个符号 ——
而这个 write 落到了**另一个单元的作用域**。

**为什么只有 `_64`**：非 64 的 `schkee.F` 排在前（`file_id f2322` vs `f5684`），
它就是 `keys[0]`，所以非 64 单元自己是回退目标、看不出问题；`_64` 才被写偏。

### 修法

`_annotate` 带上 `file_id=hu.file_id or ""`（与 `_collect_from_hir_unit` 的
`enter_scope` 一致）。

### 验证

* 全量转换：4 个文件全部恢复 `lse=1` ✅
* 全量单测 **1489 passed, 2 xfailed**
* 门禁构建通过（见下一轮）

### 教训

R76 的「回退到 keys[0]」是一条**顺序相关的**语义：调用点少传 file_id 时，
结果由谁的声明先注册决定。我为此连续证伪了 5 个假设（R76 代码回归、同名作用域、
file_id 差异、发现顺序、CBLAS 的 `FUNCTION LSE` 撞名），因为**我先立结论再找证据**。
真正的突破口是一个我早该先做的廉价测量：**直接 diff 两份全量产物** ——
它一次性给出「只有 4 个文件、只差一行」。

## R78 — 维度界的括号被 C++ 优先级吃掉（`dstest` SIGSEGV / `zctest` double free）

### 现象

三个尚未跑完的 ctest 里的两个，`xlintstds`（`dstest`）与 `xlintstzc`（`zctest`）
—— 它们**不是**两个 bug，是同一个：

```
xlintstds  exit=139 (SIGSEGV core dumped)   ← 崩在 ddrvab_ 主循环内
xlintstzc  exit=139   stderr: double free or corruption (out)
```

参考基准（`_origin_release_tmp`，纯 Fortran）两者全过：`DSGESV 324 / DSPOSV 488`
与 `ZCGESV 324 / ZCPOSV 488`。我们的 `zctest` 反而打出 verbose 表格
（`ZCPOSV: 75/396`）—— 因为只有**出错**才 verbose，测试数 396≠488 也是同一后果。

### 定位（决定性测量：valgrind）

```
Invalid write of size 4
   at dlag2s_          ← double→real 转换，第一个写就越界
   by dsgesv_  by ddrvab_  by MAIN__
 Address 0x4e9b310 is 0 bytes after a block of size 69,760
```

`DLAG2S` 写 `SA(LDSA,*)`，而 `SA` 就是 `SWORK(PTSA)`。堆被写坏之后
`sgetrs_`/`strsm_` 读到垃圾 → SIGSEGV。`zctest` 的 `ZLAG2C` 同理。

### 根因

`dchkab.f:113` 声明：

```fortran
REAL  SWORK(NMAX*(NMAX+MAXRHS))     ! 132*(132+16) = 19536 个 REAL = 78144 B
```

生成代码只给了 **17440** 个（**69760 B —— 与 valgrind 报的块大小逐字节一致**）：

```cpp
f2c::arr<f2c_r4> swork(nmax * nmax + maxrhs);
```

`src/hir/dim_expr.py` 的 `dim_bound_to_str` 有意**不给子表达式加括号**：

```python
# No outer parens: precedence is C++-identical for the integer
# arithmetic subset, and every caller wraps the whole bound in
# parens when it participates in an extent formula.
return f"{parts[0]} {expr.op} {parts[1]}"
```

那句注释只在**两侧都是叶子**时成立。递归到 `NMAX*(NMAX+MAXRHS)` 时，右操作数
先渲染成 `"nmax + maxrhs"`（它自己也"最外层不加括号"），拼起来就成了
`"nmax * nmax + maxrhs"` —— C++ 按 `*` 优先重新结合，语义变了。

**凡是最外层运算符优先级低于任一子树最外层运算符的表达式都会中招**，
一元 `-` 同理（`-(A+B)` → `-a + b`）。

### 修法

新增 `_operand_str(child, rendered, parent_op)`：按 C++ 结合力给每个**操作数**
按需加括号。只有当子结点比父结点**更松**（或同松）时才加；同运算符时仅
`+`/`*` 可免（左结合恰好复现同样分组），`-`/`/` 一律加括号 —— 对整数而言
`a*(b/c) ≠ a*b/c`。`**` 渲染成 `pow(...)` 调用，本身就是原子的。

刻意**不**"一律加括号"：多余的括号不会算错，但会让同一条维度表达式在
**声明处**与重算处渲染成两个不同的串，而那正是 R59 的成因。

### 验证

* 红测试先失败：`N*(N+M)` → `'n * n + m'`、`SWORK` → `'nmax * nmax + maxrhs'` ✅
* 修后 3 个断言全过（含反向红线：`N*M` 仍是 `'n * m'`、`N+M*K` 仍是 `'n + m * k'`）✅
* **独立复现**：单独转译 `dchkab.f` / `zchkab.f`，两者都得到
  `nmax * (nmax + maxrhs)`；`zchkab.f:114` 的 `COMPLEX SWORK(NMAX*(NMAX+MAXRHS))`
  证实 `zctest` 同一根因 ✅
* 全量单测 **1492 passed, 2 xfailed**（零回归）✅

### 教训

`dim_bound_to_str` 的注释把一个**未验证的前提**写成了结论（"precedence is
C++-identical"）。这类"渲染成字符串"的代码没有类型系统兜底，前提一旦不成立
就是**静默的**语义改变 —— 这里表现为"数组小了 8384 字节"，直到越界写把堆
写坏、在另一个函数里崩掉，才以"信号"的形式暴露，离现场隔了三层调用栈。
`src/cpp_ir/expressions.py` 的 `CppBinaryOp._render_child` 是同类功能的**正确**
实现（右子同优先级即加括号），可以作为该子集的参照。

## R79 — 区段赋值只重绑了代理，一个元素都没搬（8 个 `dmd` 测试）

### 现象

`ddmd`（`xdmdeigtsts/d/c/z` × i4/i8）是本轮最后 2 个 ctest 失败里的那个，
`ddmd.out.err` 是 `Fortran runtime error: End of file`。

顺着输出看：循环 1、2 的 `M`/`N` 读得**完全正确**（10/5、20/10），
但 DGEDMD 每一项检查都失败 —— `FAILED! Something was wrong with the run.`
**4608 次**，每次打印的三个数里 `SINGVX(1) = 5.1302709958382887E-310`。
5.13e-310 是**非规格化数**，两个相邻堆地址被当成 double 解读的典型值：
这是**未初始化内存**，不是算错。失败分支里那句暂停用的 `READ(5,*)`
耗尽了 `ddmd.in`（文件没有多余行），于是循环 3 的 `M` 读到 EOF。

### 根因：隐式拷贝赋值压过了受约束的模板

`dchkdmd.f90:385` 的 `SINGVX(1:N) = WORK(1:N)` 生成

```cpp
singvx.slice(f2c::range{1, n}) = work.slice({1, n});
```

`slice(range)` 返回 `slice_proxy`，它有一个**本该**做逐元素拷贝的模板：

```cpp
template <typename SliceLike, std::enable_if_t<
    std::is_class_v<std::decay_t<SliceLike>> && ..., int> = 0>
slice_proxy& operator=(const SliceLike& src) { ... }
```

但 C++ 会**隐式生成**拷贝赋值运算符，而它是**非模板**。右值同为
`slice_proxy` 时，非模板的精确匹配**胜过**模板所需的那一次推导 ——
走隐式版本，逐成员把 `_start`/`_count` 拷过去：左值代理从此指向右值的
内存，数据一个字节都没动。`singvx.resize(n)` 不清零，所以留下的是
分配器里的未初始化内存。

探针实测（修复前）：`slice=slice` **0/5**、`row=row` **0/4**、
`col=col` **0/4**；而 `slice = arr` / `= {…}` / `= 标量` 三条路径
**5/5 正常** —— 正是"非模板赢了模板"的特征。

### 修法

给四个代理（`slice_proxy`/`row_proxy`/`col_proxy`/`range_proxy`）各补一个
**同类型拷贝赋值**，逐元素搬数据、长度取小、自赋值直接返回。非模板的
同类型重载参与重载决议时比隐式版本更特化，模板则退居次席。

### 影响面

语料里 `slice = slice` 共 **32 处 / 8 个文件**，全部是 `xchkdmd`
（s/d/c/z × i4/i8）—— 与仍失败的 8 个 `dmd` 测试逐一对应。
`row`/`col`/`range` 同形但语料 0 处触发，属潜伏，一并修掉。

### 验证

* 红测试先失败（5 条代理赋值全 0，3 条非代理路径全对）✅
* 修后 3 passed + 1 xfailed ✅
* 全量单测 **1495 passed, 3 xfailed**（零回归）✅

### 未修（记为 xfail）

二维区段赋值 `a(1:2,1:4) = b(1:2,1:4)` 是**另一个**根因：变参
`slice(range, range)` 返回 `arr<T,N>` —— 一个**实体化副本**
（`array_v2.h:1190`），不是代理，所以赋给的是临时对象。语料里二维
`slice` 全是右值用法（16 处，0 处作左值），按"不做 Fortran 编译器不需要
的事"本轮不动，留成 `xfail` 让缺口可见。

### 教训

这是"**隐式成员函数参与重载决议**"这一类缺陷。写了一个受约束的模板
`operator=`，读起来"覆盖了所有 class 类型"，但**同类型的隐式拷贝赋值
总在**，且因为不需要推导而永远优先。**任何"靠模板兜底"的赋值/构造函数
都必须问一句：同类型的隐式版本会不会赢？** 单元测试要测的正是
"两个同类型对象之间赋值"这条最不起眼的路径 —— 语料里它恰恰是最常见的
`A(1:N) = B(1:N)`。

## R80 — 命名 KIND 后缀解析不出值，机器参数按单精度算（SVD 类 driver 早退，占缺口 79%）

### 现象

`dsvd`（DDRVBD）只跑了参考基准的 41%、`zsvd` 22%、`zec` 一个检查都没跑。
逐 driver 对拍 `curr/TESTING/*.out` 与 `_origin_release_tmp/TESTING/*.out`
的检查计数，缺口 **367,933**，其中 **SVD 两类占 79%**（dsvd 148,200、
zsvd 143,400），且与汇总表按 API 分解后的 DOUBLE −87,551 / COMPLEX16
−95,349 逐位吻合。

`dsvd.out` 里印着原因：

```
DDRVBD: DGESVDQ returned INFO=     2.
```

`ddrvbd.f:829` 是 `IF( IINFO.NE.0 ) ... INFO = ABS(IINFO); RETURN` ——
INFO=2 直接终止整个 driver。而在此之前 `test(16/20/24)` 已经炸成
`0.8432E+15`（`|I - U**T U|`，U 的正交性），报 `test(21)= Infinity`。

### 定位（决定性测量：与参考库对拍）

`_origin_release_tmp/lib/liblapack.a` 是纯 Fortran 参考构建，可直接链接：

```bash
gfortran t.f90 -o t_ref  -L.../_origin_release_tmp/lib -llapack -lblas
g++      t.f90 -x f95-cpp-input -o t_ours -L.../curr/lib -llapack -lblas -lstdc++ -lgfortran
```

同一个 `DGESVDQ` 调用、同一份输入，两边各跑一遍，得到稳定复现：

| 输入量级 | 参考 | 我们 |
|---|---|---|
| 1e-100 | 2.236e-100 | 2.236e-100 |
| **1e-200** | **2.236e-200** | **0.000000** |
| **1e-300** | **2.236e-300** | **0.000000** |

再往下二分到 BLAS 原语，`DNRM2` 自己就复现：

```
scale= 1.0-200  DNRM2= 0.000000000000000E+00   期望 2.236067977499790-200
```

链条：`DNRM2` 算错列范数 → `DGEQP3` 的 QR 得到全零 R → 奇异值退化成输入值
→ `DGESVDQ` 返回垃圾 U/VT → `DDRVBD` INFO=2 早退。

### 根因：`dnrm2.f90` 的四个缩放阈值是**单精度**的机器参数

源码（`dnrm2.f90:90,104-111`）：

```fortran
integer, parameter :: wp = kind(1.d0)
real(wp), parameter :: tsml = real(radix(0._wp), wp)**ceiling((minexponent(0._wp)-1)*0.5_wp)
```

生成出来：

```cpp
static f2c_i4 wp = f2c::kind(1.E0);          // wp 没折叠
static f2c_r8 tsml = 1.0842021724855044e-19; // 2^-63  ← 单精度
static f2c_r8 tbig = 4503599627370496.0;     // 2^52
static f2c_r8 ssml = 3.777893186295716e+22;  // 2^75
static f2c_r8 sbig = 1.3234889800848443e-23; // 2^-76
```

`radix/minexponent/maxexponent/digits` 都是**实参类型**的性质，实参
`0._wp` 被当成默认实数（kind 4），于是四个常数全部按单精度取。后果：
`tsml` 从 1e-154 变 1e-19，1e-200 这类小量被误判为"大数"、乘单精度的
`ssml≈3.78e22` 后**平方下溢为 0**。

`src/parser/_expr_mixin.py` 的 REAL/DOUBLE 字面量分支同时有三个缺陷：

1. `parts[0].replace("D","E")` **无条件**改写：`1.D0` 的文本变成 `1.E0`，
   "这是双精度"只剩 `lit_type` 一个载体，而下游看的是**文本**；
2. 命名后缀只认硬编码的 `dp/r8/d/q/dk/rd/dble` 七个名字，`_wp`/`_sp` 这类
   **用户自定义的 kind PARAMETER** 不在其中；
3. **从不把 kind 写进 `Literal`**（对比 INTEGER 分支明确传了 `kind=kind`）。

`expr_hir._lower_literal` 的注释早已写明分工：「digit 后缀选宽度，命名后缀
由 parser 折进 `lit_type`」—— 缺的正是"用户自定义命名后缀"这一条。

### 修法

`_expr_mixin.parse_literal` 的 REAL/DOUBLE 分支：

* **digit 后缀**：解析成数值并写进 `Literal.kind`（原来完全丢弃）；
* **标准命名后缀**：保持原白名单行为；
* **其余命名后缀**：用 `self._param_values` 查它的值（parser 折叠
  `KIND()` 的既有成果），`> KIND_SINGLE_REAL(4)` 才提升为 `lit_type =
  "DOUBLE"` —— `_sp`(=4) 必须**保持单精度**，这是反向红线。

### 影响面

语料里不可折叠的 kind 参数 **44 个 / 22 个文件**（`wp`/`sp`/`dp`）。修完后
`wp` 自身仍是运行期的 `f2c::kind(1.e0)`，但已确认它**只出现在自己的声明处**，
运行期值不参与任何计算 —— 关键的是折叠，而折叠现在走的是 parser 的
`_param_values`。

### 验证

* 红测试先失败（`1.0E-200_WP` → `1.0E-200f`；`dnrm2.tsml` = 1.0842e-19）✅
* 修后 3 个断言全过（含反向红线：`_SP`=4 仍带 `f`、`_8`/`_4`/裸字面量不变）✅
* 独立复现：单独转译 `dnrm2.f90`，四个常数与双精度机器参数**逐位吻合**
  （tsml 2^-511、tbig 2^486、ssml 2^537、sbig 2^-538）✅
* 全量单测 **1498 passed, 3 xfailed**（零回归）✅

### 教训

这条 bug 的形状是「**同一个事实有两个载体，其中一个静默失真**」：
`1.D0` 的"双精度"同时存在于**文本**和 `lit_type`；lexer/parser 把文本统一
成 `1.E0`（为了让 C++ 能编译），却没保证 `lit_type` 覆盖所有消费方。
于是任何**只看文本**的路径（命名后缀解析、`param_expr` 的常量折叠）都会
退回默认宽度 —— 而默认宽度是**能算出结果**的，只是结果错，所以没人报错。

教训是：**把"信息被规范化掉"当成一次契约变更**。`replace("D","E")` 那一行
读起来只是个字符串清理，实际上它删掉了下游唯一的宽度证据。

## R81 — `CMPLX(z16)` 丢掉虚部，复数混合精度迭代精化永不收敛（`zctest`）

### 现象

`zctest` 的 `ZCPOSV: 80 out of 416 tests failed to pass the threshold`，
每条明细都是同一个数：

```
 UPLO='U', N =    1, NRHS=  1, type  8, test( 1) = 0.90072E+16
```

而 `2/EPS_double = 2/2.2204460492503131e-16 = 9.007199254740992E+15`
—— **逐位吻合**。即 `norm_1(B-A*X)/(norm_1(A)*norm_1(X)) = 2`：残差恰好是
`A*X` 的两倍，等价于把 X 当成 0。

### 定位（与参考库对拍）

同一个 `ZCPOSV` 调用、同一份 2×2 良态 Hermitian 正定输入，两边各跑一遍：

```
参考:  INFO=0  ITER=  1      X = 0.4-0.1i, -0.1+0.5i
我们:  INFO=0  ITER=-31      X = 0.4-0.1i, -0.1+0.5i   ← X 也对！
```

**解 X 是对的，但 `ITER=-31`。** `ITER = -ITERMAX-1`（`zcposv.f:437`）的
含义是"迭代 30 次仍不满足收敛判据"，于是回退到双精度 `ZPOTRF` —— 所以 X
最终对了，但 `ITERS` 已经错了。而 `zdrvab.f` 里 `IF( ITER.LT.0 )` 会走
"未算出解"的分支，残差检查因此拿到垃圾值。

再往下一步，单独调 `ZLAG2C`（`ZCPOSV` 用来把 A 降到单精度的例程）：

```
cz(2,1):  参考 = (1.0, -1.0)     我们 = (1.0, 0.0)   ← 虚部没了
cz(1,2):  参考 = (1.0,  1.0)     我们 = (1.0, 0.0)   ← 虚部没了
```

### 根因

`zlag2c.f` 末行是 `SA( I, J ) = CMPLX( A( I, J ) )`。`CMPLX` 在
`src/intrinsics.py` 里被**无条件**映射到 `f2c::cmplx_float`，而 runtime 里
它只有两个 float 分量的签名：

```cpp
inline f2c_c8 cmplx_float(f2c_r4 r, f2c_r4 i = 0) { ... }
```

`f2c::cmplx_float(<f2c_c16>)` 于是只传一个实参，**虚部走默认值 0**，被静默
丢弃。`SA` 变成实矩阵后 `CPOTRF/CPOTRS` 解的是错的系统，修正量随之错掉，
X 收敛到 0.2727 而非 0.4，收敛判据 `RNRM > XNRM*CTE` 永不满足。

**为什么只有复数16 中招**：实数侧对应的 `DLAG2S` 是纯实数的，没有虚部可丢，
所以 `dstest`（DSGESV/DSPOSV）在 R78 修掉数组尺寸后就全过了 —— 两边症状
同形（都是 `test(1)` 巨大），根因不同。

### 修法

在 `cmplx_float` 这一族里补两个**精确匹配**的重载：

```cpp
inline f2c_c8 cmplx_float(const f2c_c8& z)  { return z; }
inline f2c_c8 cmplx_float(const f2c_c16& z) { return {static_cast<f2c_r4>(z.r), static_cast<f2c_r4>(z.i)}; }
```

刻意**不**依赖"`f2c_c8` 隐式转 `f2c_c16`"之类的转换：那会让
`cmplx_float(c8)` 在新老重载间二义。红测试的第 2 组专门钉住这一点。

### 验证

* 红测试先失败（三个断言全中，含反向红线的 `CMPLX(c8)` 二义）✅
* 修后 3 个全过 ✅
* 第三个断言刻意是**端到端**的：转译 `zlag2c.f` → 编译（桩掉 `slamch`）
  → 运行 → 断言 `sa(2,1)` 的虚部是 −1。**不能只查生成文本**，因为修复
  落在运行时的重载集里，生成代码本来就写的是 `f2c::cmplx_float(a[...])`
  —— 文本不变、语义变了。这类"文本相同而语义不同"的修复，只有跑起来才验得到。
* 全量单测 **1501 passed, 3 xfailed**（零回归）✅

### 教训

这是「**同名函数族缺一个重载，而缺的那个恰好有默认参数**」——
`cmplx_float(x)` 不报错、能编译、返回值类型也对，只是少了一半数据。
C++ 的默认参数把"少传一个参数"从编译错误降级成了语义错误。

与 R79（隐式拷贝赋值压过模板）是同一族的两种表现：**重载/重写决议的
失败模式在 C++ 里往往是静默的**。凡是"一个名字 + 一组重载"的运行时接口
（`cmplx_float`、`dble`、`conjg`、`real`…），都要问一句：**语料会以哪种
实参类型调它，而我这一族覆盖全了吗？**

## R82 —— 复数除法的中间积溢出成 Inf（libblas 的 ztrsm 路径）

### 症状

`zctest` 的 ZCPOSV 段 80/416 失败，全部是 `type 8`、`ITER=-3`、
`RESULT = 9.0072E+15`（= 2/EPS，阈值比较的饱和值），
另有 9 条 `*** Error code from ZCPOSV= 2`。

### 定位过程（关键是别读源码猜，要问工具要输出）

1. **库级二分**（`bisect.sh`，探针复用参考构建的 `.f.o`，逐个换库）：

   ```
   onlyLapack    NRUN=720 NFAIL=0
   onlyTmglib    NRUN=720 NFAIL=0
   onlyBlas      NRUN=648 NFAIL=80     ← 根因在 libblas
   allOurs       NRUN=648 NFAIL=80
   allRef        NRUN=720 NFAIL=0
   ```

   R81 里我断言过"ZCPOSV 是根因"，是错的；这一轮才把范围缩到 libblas。

2. **逐目标二分**（`perobj.sh`，24 个被链入的 BLAS 目标，每次只换回参考的那一个）：
   只有 **ztrsm** 让 NFAIL 80→0、NRUN 648→720。其余 23 个换不换都一样。

3. **步进复刻**（`tstep.f90`，按 `zpotrf2.f` 的递归算法逐步执行并十六进制打印）：

   | 步骤 | 参考 | 我们 |
   |---|---|---|
   | 初始 A | A(1,1)=3.03E292, A(1,2)=8.80E291-4.68E291i | 逐位相同 |
   | ①zpotrf2(n1=1) | A(1,1)=1.7419570622370545E146 | 逐位相同 |
   | ②**ztrsm** | A(1,2)=**5.054E145 - 2.687E145i** | A(1,2)=**Inf + Infi** ← 分叉 |
   | ③zherk | A(2,2)=7.25E145 | A(2,2)= -Inf |
   | ④判定 | AJJ>0 → INFO=0 | AJJ=-Inf → INFO=1(+N1=1) |

   注意 `A(NMAX,NMAX)` 配 `lda=NMAX` —— 探针第一版用了 `lda=MAX(N,1)`，一维解释与
   二维解释不一致，读到未初始化内存，得出了假结论。

### 根因

`src/runtime/common.h` 的复数除法是朴素公式：

```cpp
inline f2c_c16 operator/(f2c_c16 a, f2c_c16 b) {
    f2c_r8 d = b.r*b.r + b.i*b.i;
    return {(a.r*b.r + a.i*b.i)/d, (a.i*b.r - a.r*b.i)/d};
}
```

语料里 `ZLATB4('ZPO',...)` 的 PO 分支给 type 9 的 `ANORM = LARGE = 1/SMALL ≈ 4.0E292`
（`zlatb4.f`），而 `ZPOTRF2` 内部的 `ZTRSM` 要算

```
A(1,2) / conjg(A(1,1))
 = (8.80E291 - 4.68E291i) / (1.742E146 - 0i)
```

分子 `a.r*b.r = 8.80E291 × 1.742E146 = 1.53E438` **超出 double 上限
1.8E308 → Inf**，而真正的商只有 5.05E145。连锁：

```
ZTRSM 写 Inf → ZHERK 得 A(2,2) = -|Inf|² = -Inf
  → ZPOTRF2 的 AJJ.LE.ZERO 成立 → ZPOTRF 返回 INFO=2
  → ZCPOSV 早已因 CPOTRF 失败置 ITER=-3，退回双精度后 INFO=2 直接 RETURN
  → 80 个检查全报 2/EPS
```

type 9 是 `zdrvac` 里唯一足够大能触发上溢的矩阵类型，所以恰好只有这一段失败。

### 修法

Smith 缩放算法 —— 分子分母同除 `t = max(|b.r|,|b.i|)`，让每个中间积都被商本身
的量级界住（这正是 gfortran 编译 `COMPLEX/COMPLEX` 的做法）：

```cpp
inline void f2c_complex_div_parts(double ar, double ai, double br, double bi,
                                  double& qr, double& qi) {
    if (std::fabs(br) >= std::fabs(bi)) {
        double t = bi / br;
        double d = br + bi * t;
        qr = (ar + ai * t) / d;
        qi = (ai - ar * t) / d;
    } else {
        double t = br / bi;
        double d = bi + br * t;
        qr = (ar * t + ai) / d;
        qi = (ai * t - ar) / d;
    }
}
```

**九个入口一起改**（c8/c16 × complex/complex，加上 `s/z`、`int/z` 这些**各自独立
复制了同一段朴素公式**的镜像路径）——只改 `c16/c16` 会漏掉一半。

这与 `ABS(complex)` 早先必须走 `hypot`（`test_complex_abs_does_not_overflow.py`）
是同一类缺陷：Fortran 的语义要求中间量不溢出。

### 验证

- 新测试 `tests/unit/test_complex_division_does_not_overflow.py`（4 条）。
  先红灯：`c16_big_finite=0`、`1/(1E200+1E200i)` 的实部是 0（分母先溢出成 inf）。
  期望值取自参考实现在同一份输入上的**逐位**输出
  （`5.053999628448695E+145 / -2.687185826925803E+145`），不是我自己算的。
- 覆盖"分母平方先溢出"和 `REAL/COMPLEX` 镜像两条独立路径。
  **注意**：这两条最初我写成断言 `isfinite`，它们**假通过**了 ——
  分母溢出成 inf 时结果是 0，0 是有限的。改成断言数值才对。
- 全量单测：1505 passed / 3 xfailed。

### 教训

- **"换掉 X 就好了"不等于"X 算错了"**。ztrsm 单独对拍只有 1 ulp 差异（全部来自
  相消），但它在特定量级上产出的 Inf 会让下游的**条件判定**翻转。先做逐位对拍排除
  算术差异，再去看条件判定，顺序反了会白读很多代码。
- 探针的内存布局必须自洽：`A(NMAX,NMAX)` 配 `lda=NMAX`。我第一次用
  `lda=MAX(N,1)`，一维/二维解释不一致，读到未初始化内存，得到完全假的结论。
- 断言 `isfinite` 往往不够 —— 溢出后的 0 是有限的。要断言**数值**。

## R83 —— 区段赋值的右端区段丢掉了自己的下界

### 症状

`ddmd`/`ddmd_64` 两个 ctest 失败（门禁中止的直接原因，`bl_apply` 要求
`ctest failed == 0`），`ddmd.out` 里 5376 处 `DGEDMD FAILED`，参考基线 0 处。

### 定位（这一步做了**反向**验证，很关键）

先按老办法做驱动级受控实验：拿**参考构建**的 `dchkdmd.f90.o`，逐个换库：

```
refLapack_refBlas   DGEDMDQ失败=0
ourLapack_ourBlas   DGEDMDQ失败=0     ← 库不是问题
refLapack_ourBlas   DGEDMDQ失败=0
ourLapack_refBlas   DGEDMDQ失败=0
```

**四个组合全 0 失败** → 根因在生成的 `dchkdmd.cpp`，不在库里。
若不做这一步，会顺着"输入耗尽"这条假线索一路查 I/O。

### 根因

`dchkdmd.f90:301`：

```fortran
X0(1:M,1:N) = F(1:M,1:N)
Y0(1:M,1:N) = F(1:M,2:N+1)      ← 右端从第 2 列开始
```

`src/lowering/stmt_hir.py` 的 `_make_range_replacer` 把区段 `[lo, hi, step]`
整体替换成循环变量，而循环变量从**左值**区段的下界起跑，右端区段自己的
下界 2 就被吞掉了：

```cpp
y0_(_lv0, _lv1) = f(_lv0, _lv1);   // ← 应为 f(_lv0, _lv1 + 1)
```

两边元素个数都是 N，形状对得上、编译不报错，只是整条复制错位一列。
已有的 `_rhs_offsets` 补偿只覆盖"右端是裸数组名"（`X(2:4,2:4) = A`）；
右端**本身就是区段**没有补偿。

连锁：Y0 错位 → DGEDMDQ 的奇异值对不上 DGEDMD 的
（第 1 个 3.0804539027407309 vs 2.0379581875304336，差 51%）
→ `TMP > M*N*EPS` 成立 → 进失败分支 → 分支里那句**源码自带**的调试
`read(*,*)`（`dchkdmd.f90:590`）每次吃掉一行输入 → LLOOP=2 时 EOF。

**输入耗尽只是下游症状**，转译那句 read 是对的。

### 修法

新增 `_lv_for_section(rhs_idx, lv, lhs_lo)`，把循环变量映射到右端区段
自己的下标 `lv - (lhs_lo - 1) + (rhs_lo - 1)`；每一项为 1 时省略，
所以零偏移的赋值生成的代码**逐字节不变**。非单位步长仍回退成裸循环变量
（循环发射器在语料全部情形下都在到达这里之前就拒绝了跨步写入）。

### 验证

- 新测试 `tests/unit/test_section_rhs_keeps_its_lower_bound.py`（5 条）：
  二维列偏移、二维行偏移（两个方向独立可失败）、一维同维（**本来就是绿的**
  —— 它走 slice 代理那条 R79 修过的路径，留作回归哨兵）、cross-dim 反向红线、
  零偏移反向红线。期望值全部取自 gfortran 直接跑同一份源码。
- **教训**：最初那两条写成断言 `isfinite`，它们**假通过**了 ——
  分母溢出成 inf 时结果是 0，0 是有限的。改成断言数值才对。
- 结果：ddmd **5376 → 8** 处失败，ctest **215 passed / 0 failed**。

## R84 —— 带标号的 END DO 没有闭合自己那一层

### 症状

8 个 svd driver（`ssvd/dsvd/csvd/zsvd` × i4/i8）各 1260 处失败
= 全部 LAPACK 数值错误的 **70%**；失败签名都是 `test(19)` / `test(21)`，
且 `test(21) = Infinity`。

### 定位

`ddrvbd.f` 里 DGEJSV 段（937-941）与 DGESVJ 段（878-882）是**结构完全相同、
只差标号**的嵌套循环：

```fortran
! 878-882（DGESVJ）—— 一直正确
DO J=1,N
   DO I=1,N
      VTSAV(J,I) = A(I,J)
   END DO
END DO

! 937-941（DGEJSV）—— 错误
DO 140 J=1,N
   DO 130 I=1,N
      VTSAV(J,I) = A(I,J)
130   END DO
140 END DO
```

"同一文件里 60 行前的相同结构是对的"这一点，直接把范围缩到**标号处理**，
不用去查库、也不用查循环发射器。再用两个完整二进制跑同一份 `svd.in`
对拍确认（参考 0 个失败汇总、我们 5 个）。

### 根因

`src/parser/parser.py` 的 `_parse_do_body`：

```python
label = 0
if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
    label = int(self.advance().value)     # ← 标号在这里就被吃掉了
...
if self._parse_do_end_marker():           # ← 于是这里永远看不到 END DO
    break
stmt = self.parse_statement()
if stmt is not None:
    ...
    if end_label and (label == end_label or stmt_label == end_label):
        break                             # ← 而这个 break 在 stmt 非 None 分支里
else:
    self.skip_to_eol()                    # ← END 经 parse_statement 返回 None，走到这里
```

`140 END DO` 的标号先被消费，`_parse_do_end_marker` 看到的是 `END` 而不是
标号；语句落到 `parse_statement()`，`END` 返回 `None`，于是走
`else: skip_to_eol()`，**后续所有语句被吞进这一层循环体**。
而真正能捕获它的"命中结束标号就 break"检查被放在 `stmt is not None`
分支内 —— None 永远到不了那里。

后果：`RESULT(19)`/`RESULT(21)` 每次迭代都被覆盖，最终只反映最后一次
迭代（`i=n`）；`DORT01('Rows', ...)` 在 `VTSAV` 只填了一行时就退出。

### 修法

在消费标号之后、`parse_statement()` 之前，用**本层**的 `end_label` 判断：

```python
if end_label and label == end_label and self._parse_do_end_marker():
    break
```

每层只消费自己的终止语句，外层继续正常解析。限定必须是真正的 `END DO`：
带标号的 `CONTINUE` 终止语句仍走 `parse_statement`（共享标号
`do 20 … do 20 … 20 continue` 的 `stmt_label` 路径不受影响）。

### 验证

新测试 `tests/unit/test_labeled_nested_do_closes.py`（3 条）：两层标号嵌套、
无标号反向红线、**三层**标号嵌套（只修两层的话这条会红）。
用 `ACC = ACC + 1.0` 放在循环后来验证执行语义 —— 语句在循环里还是在循环外，
跑出来是 9.0 还是 1.0，不是看花括号。

**教训**：三层那条探针我第一版写成自由格式的 `WRITE(*,'(A,F6.1,3F6.1)')`
却存成 `.f`（固定格式），第 16 行超列报 E010 —— 是我写错，不是工具错。

### 结果

八个 svd driver 全部清零；LAPACK 数值错误 14,349 → **4,269**。

## R85 —— 一个走错的弯路（记下来免得重犯）

BLAS 那 556 处（REAL/DOUBLE 各 278，完全对称）看起来是 `SROTM`/`DROTM`
的问题，我按老办法写了一个**直接调 `DROTM`** 的探针逐位对拍 ——
**两边输出完全一致（0 处差异）**，于是差点判定"DROTM 没问题、测试数据也
没问题"，白跑一轮。

错在哪：探针喂的是我自己手打的 `DX1`/`DY1`，**没有覆盖驱动自己的期望值
`STX`**（来自 `DT19X`/`DT19Y`）。这正是
[[gate-samples-must-cross-the-code-path]] 那条：同形样本只证明一条代码路径。
`DROTM` 走对了、喂给它的数据是错的，只测前者就永远看不见后者。

## R86 —— EQUIVALENCE 别名的偏移只读了第一个下标

### 症状

BLAS `SROTM`/`DROTM` 各 278/320 处失败（i4 与 i8 各一份）= 门禁里 BLAS 的
全部 556 处数值错误，且 REAL 与 DOUBLE PRECISION 完全对称。

### 定位

**决定性的一步**：给 `dblat1.f` 打一个打印补丁 —— 在 `CALL DROTM` 与
`CALL STEST` 之间打出 `SX`（实算输出）、`STX`（期望值）、`SSIZE`，
gfortran 与我们的转译各跑一次对拍：

```
SX 差异 0 处      ← DROTM 算对了
TX 差异 54 处     ← 期望值 STX 错了
SZ 差异 63 处     ← SSIZE 跟着错
```

于是范围立刻缩到"测试数据"，与库、与 `DROTM` 都无关。
再把 `dblat1.f` 四个 DATA 块（`DT19XA/B/C/D`，共 448 个值）与生成的初始化器
逐元素对拍：**138 处不一致，源码 158 个非零 → 生成只剩 32 个非零**。

### 根因

`dblat1.f:416-436`：

```fortran
DOUBLE PRECISION DT19X(7,4,16), DT19XA(7,4,4), DT19XB(7,4,4), ...
EQUIVALENCE (DT19X(1,1,1),DT19XA(1,1,1)),(DT19X(1,1,5),DT19XB(1,1,1)),
     A      (DT19X(1,1,9),DT19XC(1,1,1)),(DT19X(1,1,13),DT19XD(1,1,1))
```

四个别名在 `DT19X` 里的**扁平位置**是 1/113/225/337（尺寸 7×4×16），
彼此差 112。而 `src/lowering/equiv_hir.py` 的 `_apply_array_primary_data_inits`
只读每个下标的**第一个分量**：

```python
p0i = _try_int(_expr_val(primary_idx[0]))   # DT19X(1,1,5) → 1（应为 113）
m0i = _try_int(_expr_val(member_idx[0]))    # DT19XB(1,1,1) → 1
flat = (p0i - m0) + i                       # 偏移 112 塌成 0
```

四个别名的偏移全变 0 → 每个都从位置 0 开始写、**互相覆盖** → 只剩 `DT19XD`。

**关键在于声明本身是对的**：四个别名视图的字节偏移都正确
（实测生成的是 `+0 / +896 / +1792 / +2688`），错的只有 DATA 值的位置。
所以直接调 `DROTM` 的探针会全过（见 R85）。

### 修法

新增 `_flat_equiv_pos(idx, extents, lower_bounds)`，按主数组的 extents/lower
bounds 做完整列主序展开；下标含非常量、或秩超出给定 extents 时返回 `None`
**保留运行期路径，而不是静默塌成 0**（这一点是修法的要害 —— 静默的错答案比
明确的"做不到"危险得多）。

### 验证

新测试 `tests/unit/test_data_on_equivalence_alias.py`（4 条）：二维别名、
三维别名、一维基线、主名反向红线，期望值全部取自 gfortran。
全量单测 1517 passed / 3 xfailed。

**结果**：BLAS 四类全清零（315,872 项，0 失败），`SROTM`/`DROTM`
各 320 RUN / 0 FAILED；门禁汇总里 `BLAS numerical error(s)` 这一段整体消失。

---

## R87 — `PROCEDURE(接口) :: 名` 的哑元必须继承接口的返回类型

**症状**：`sed` 414 处失败（SES 210 + SSX 204）；再往前是 `ded`/`zed`/`ced`
等共 33 个 driver。全部落在 `test(13)`（"0 if sorting successful"），
值恒为 `ULPINV = 1/eps`。

### 定位过程（三步，每步都推翻了上一步的假设）

**第一步（错）**：先怀疑 `STRSEN` 自己。`bench/lapack/SRC/strsen.f:325` 写的是
`LOGICAL SELECT( * )`、**没有** `EXTERNAL`，而 `sgees.f` 是
`LOGICAL SELECT` + `EXTERNAL SELECT` 两种写法。生成代码里 `STRSEN` 把
`SELECT` 当 `arr<f2c_l4,1>` 索引，`SGEES` 当函数指针调用 —— 看起来就是
"过程哑元被当成了数组"。

→ **这个假设是错的，而且是硬错误。** `strsen.f:79-84` 的文档白纸黑字：
`SELECT is LOGICAL array, dimension (N)` / `SELECT(j) must be set to .TRUE.`。
它是**数组**，生成的 `arr<f2c_l4,1>` 完全正确。我的"最小复现"探针
（`LOGICAL SELECT(*)` + 无 EXTERNAL）拿 gfortran 一跑，参考自己也把它当数组
读（`BAD M=5`）—— **语料里根本不存在"过程哑元被当数组"这个 bug**。
差一点就照这个方向改，会把对的代码改坏。

**第二步（有效）**：改成直接调 `STRSEN` 并自己传入固定的 `SELECT=(T,T,F)`：
参考与实测**都是 `M=2`** → 我们的 `STRSEN` 没问题，差异在上游
（`SGEES` 交给它的 `BWORK` 内容不同）。探针自身的两个错要先修：`M` 写成了
`REAL`（应为 `INTEGER`），以及漏了 `WR`/`WI` 两个实参导致两边都段错误。
**教训重申：探针自己错的时候，两边会错得一样。**

**第三步（定位）**：`SGEES` 层把 `BWORK` 打出来：

```
             BWORK        SDIM
参考         T T F          2
实测         T T T          3      （SSLECT 两边都返回 F F F）
```

`SSLECT(WR(3),WI(3))` 两边都是 `.FALSE.`，所以 `BWORK(3)` 本应是 F。
bug 在 `sgees.f:412` 的 `BWORK(I) = SELECT(WR(I), WI(I))` 这一行。

### 根因

`sgees.f:225-232`：

```fortran
      INTERFACE
        LOGICAL FUNCTION SELECT_PROC_TYPE(WR, WI)
          REAL WR, WI
        END FUNCTION SELECT_PROC_TYPE
      END INTERFACE
      PROCEDURE(SELECT_PROC_TYPE) :: SELECT
```

两个 bug 叠在一起：

1. `PROCEDURE` **既不在** `_KEYWORD_DISPATCH` **也不在** `_ASSIGNMENT_KEYWORDS`
   → 落到 `_parse_keyword_statement` 末尾的 "Unknown statement, skip"，
   整条声明被丢掉；
2. `parse_interface` 的接口过程分支只匹配**裸** `FUNCTION` / `SUBROUTINE`，
   认不出 `LOGICAL FUNCTION ...` 这种**带类型前缀**的函数头 →
   `InterfaceBlock` 的 `procedures` 是空的，`LOGICAL` 这个返回类型
   **在 AST 里根本不存在**。

于是 `SELECT` 没有任何类型，`src/lowering/expr_hir.py:_lower_func_ptr_call`
按设计回落到隐式 REAL（F77 隐式规则里 `select` 首字母 `S` 正是 REAL，
这个回落"看着完全合理"）：

```cpp
// 错：LOGICAL 返回值在 EAX，按浮点读的是 XMM0 → 读到垃圾，非零即 .TRUE.
bwork[(i-1)] = (*reinterpret_cast<f2c_r4(*)(void*, void*)>(_p_select_))(f2c_arg(wr[(i-1)]), f2c_arg(wi[(i-1)]));
// 对：
bwork[(i-1)] = (*reinterpret_cast<f2c_l4(*)(void*, void*)>(_p_select_))(f2c_arg(wr[(i-1)]), f2c_arg(wi[(i-1)]));
```

**决定性验证**：只手改这一处铸型（`f2c_r4` → `f2c_l4`），
`BWORK` 从 `T T T` 变回 `T T F`、`SDIM` 从 3 变回 2，与参考完全一致。

### 修法

| 文件 | 改动 |
|---|---|
| `src/parser/parser.py` | 新增 `parse_procedure_decl`（`PROCEDURE(iface)[, ...] :: a, b`），注册进 `_KEYWORD_DISPATCH` + `_ASSIGNMENT_KEYWORDS`；接口过程头改走新的 `_parse_interface_proc_head`，它先吞类型前缀再认 `FUNCTION`/`SUBROUTINE`；新增 `_parse_interface_type_prefix` 取返回类型关键字 |
| `src/ast_nodes.py` | `InterfaceBlock.proc_return_types: dict`（proc 名 → Fortran 返回类型） |
| `src/hir/nodes.py` | `HirInterfaceBlock.proc_return_types` 同上 |
| `src/passes/ast_to_hir.py` | 传播 `proc_return_types`；`PROCEDURE` 计入 `is_meta`；`_convert_decl_cpp_type` 对 `PROCEDURE` 返回 `None`（不在这一层猜） |
| `src/passes/type_decl_pass.py` | `_collect_iface_return_types` **按 unit** 建表；`_scan_hir_body` 在 meta 跳过**之前**处理 `PROCEDURE`，经 `_procedure_decl_type` 把接口的返回类型落成 `CppType` |
| `src/passes/symbol_collector.py` | `PROCEDURE` 只登记名字（`is_dummy` / `used_as_function`），**不落类型** —— 落在这里会先跑隐式回落，把 `select` 又变成 REAL |

按 unit 建表是要害：`PROCEDURE(IFACE)` 只能指名**本单元**（或本单元 USE 进来）
的接口，跨单元同名接口不许串味。

### 验证

新测试 `tests/unit/test_procedure_decl_dummy_result_type.py`（3 条）：
真语料形状、`EXTERNAL` 老写法反向红线、`SUBROUTINE` 接口（无返回类型）不崩。
期望值全部取自 gfortran。

**测试自身的两个坑（都踩了）**：
- 探针第一版把 `EXTERNAL SEL` 漏在 `PROGRAM` 里 → **两边都段错误、都没有输出**，
  而两个空串比较相等 → 测试"通过"。已加 `assert want.strip()` /
  `assert got.strip()`：崩溃不许冒充"一致"。
- 探针第二版喂进循环的特征值**全是负的**，正确与错误两条路径结果相同
  （`M=5`），同构样本again。改成 `WR = K - (N/2+1)` 有正有负，
  错误路径必然 `M=0`、正确路径 `M=2`。

**修复前**：`BAD M=0`（实测）vs `OK M=2`（gfortran）→ 红。
**修复后**：3 passed。

### 门禁结果（R87 提交 `1014021f` 后）

权威测量（`build_lapack/curr/` 内 `python3 lapack_testing.py --fail-if-empty
--fail-on-unrecognized --merge-apis`）：

| 类别 | Default API 已跑 | 数值错 | 其他错 | 确定成功 |
|---|---|---|---|---|
| REAL | 1,630,330 | 86 | 3 | 1,630,241 |
| DOUBLE PRECISION | 1,631,502 | 31 | 0 | 1,631,471 |
| COMPLEX | 1,090,169 | 133 | 0 | 1,090,036 |
| COMPLEX16 | 1,091,478 | 100 | 0 | 1,091,378 |
| **合计** | **5,443,479** | **350** | **3** | **5,443,126** |

Extended API (`_64`)：5,443,176 跑 / 471 数值错 + 50 其他错。
BLAS（两套 API）：315,872 跑 / **0 数值错 + 0 其他错**。

原目标 driver **全部清零**：

```
sed 414→0   ded 303→0   zed 269→0   ced 269→0
（以及 sed_64 / ded_64 / zed_64 / ced_64 → 0，sgd 216→0）
```

门禁汇总的数值错从 **4,269 → 821**，其他错 57 → 53，ctest 0 failed（215 passed）。

**进度**：LAPACK+BLAS 确定成功 5,443,126 + 315,872 = **5,759,998 / 5,760,293 = 99.9995%**。

剩余失败（按 `.out` 汇总）转移到新的一批：`ssg`/`csg`/`zsg`/`dsg` 家族
（`?sbgv`/`?sbgst` 带状广义特征值，KA=KB≥2 的 type 20/21）、`ctest` 48×2、
`zgd`/`dgd` 25×2、`stest` 24×2。

---

## R88 — LOGICAL 哑元的**关系表达式**实参必须是 4 字节

**症状**：`ssg`/`csg`/`zsg`/`dsg` 家族 + `stest`/`ctest`/`dtest`，共 293（Default）
+ 414（`_64`）处数值失败。参考构建在全部 188 个 `.out` 上都是 **0**，所以全是我们的。

### 根因

`LOGICAL` 哑元的实参若是**关系表达式**，C++ 里它是 **1 字节的 `bool`**：

```cpp
// 修复前 build_lapack/curr/src_overlay/TESTING/MATGEN/slatms.cpp:404
F2C_ABI_PROC(slarot)(f2c_arg(f2c_l4(true)), f2c_arg(f2c_l4(false)),
                     f2c_arg(f2c::iadd(jr, jku) < n), &il, ...);
                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ 裸 bool
```

同一行前两个 LOGICAL **字面量**是规规矩矩加宽的 —— `CppF2CArg.render` 里有
`_is_logical_literal_expr` 这一支。而那个判定的 docstring 断言：

> 任何非字面量操作数都会产出 f2c_logical 结果（经由运行库运算符）
> 或宽度匹配的 C++ bool，所以不需要加宽

**后半句是错的**：运行库只为 **LOGICAL-vs-LOGICAL** 定义了 `f2c_l4` 的
`==`/`&&`/`||`（`common.h:131-137`），INTEGER 之间的关系比较走 C++
**内建**运算符，返回 1 字节 `bool`。`f2c_arg` 于是把这个 1 字节对象的地址
交出去（`common.h:1033` 的 `&val`），而被调方按 4 字节读：

```cpp
f2c_l4& lright = *static_cast<f2c_l4*>(_p_lright);   // slarot.cpp:24
```

高 3 字节是**未初始化的栈垃圾** → `.FALSE.` 读成 `.TRUE.`。

### 后果链

`slatms.f:797` 的 `CALL SLAROT( .TRUE., .FALSE., JR+JKU.LT.N, IL, ... )`：

```
LRIGHT 被读成 .TRUE. → NT 从 2 变 1 → 只转一对（本该两对）
  → A(12,50) 没被旋转、A(13,50) 丢了 -s*X 项
  → 被污染的 padding 回读进算法
  → ?gbsvx 的 RCOND 掉到 SLAMCH('Epsilon') 之下
  → sgbsvx.f:638  IF( RCOND.LT.SLAMCH('Epsilon') ) INFO = N + 1
  → stest.out: *** Error code from SGBSVX = 51  (= N+1 = 50+1)
```

只在 **N=50 / KL=KU=12 / type 7** 显形：type 7 = `SLATB4` 的
"Scaled near underflow"，只有这一档让被污染的 padding 在数值上可见。

### 决定性证据（两个子代理独立走不同路径得到同一结论）

- **路径 A**（stest/ctest 线）：驱动级对拍 → 归档成员二分（换 `slatms.cpp.o`
  为参考即清零）→ objcopy 符号改名做调用 trace，**第一处分歧在 SLAROT 第
  8051 次调用的 LRIGHT**（参考 F / 我们 T），而前 8050 次调用与全部 9343 次
  `SLARTG` 的入参**完全一致** —— 控制流没变，只有一个布尔被读错。
- **路径 B**（ssg 线）：把 tmglib 的 `slatms.cpp.o` 换成参考 →
  `ssg` 62→0、`csg` 85→0、`zsg` 71→0、`stest` 24→0、`ctest` 48→0、`dtest` 3→0；
  并用 valgrind 直接拍到 `slarot.cpp` 的 `if(lleft)`/`if(lright)` 读
  **未初始化栈值**，来源是 `slatms_` 的栈分配。

两条路径都指向同一行 `slatms.f:797`。

### 修法

`src/cpp_ir/expressions.py` 的 `CppF2CArg.render` 新增一支
`_is_relational_expr`：凡 C++ 结果**必为 `bool`** 的表达式（六个关系运算符，
含括号与嵌套），一律先加宽成文件的 LOGICAL 类型
（`f2c_arg(f2c_l4(expr))`），与字面量那一支同样处理。

按值传 4 字节临时量是唯一安全形式：**不能**改成"按类型复用静态槽"——
`common.h:1024-1031` 记录了那样做会把 `FIB(15)` 从 610 变成 26（递归重入 +
同语句复用）。

### 验证

新测试 `tests/unit/test_logical_actual_widens_to_f2c_l4.py`（2 条）：
- 红线：关系表达式**直接**作为 LOGICAL 哑元实参 → 修复前 `M=5`（5 次全真，
  bool 垃圾非零），gfortran `M=23`（3 真 2 假）；修复后一致。
- 反向红线：LOGICAL 字面量、LOGICAL 变量不许被改坏。

**探针自身的坑（第二次踩）**：第一版把表达式先赋给 LOGICAL 变量再传参，
不构成复现 —— `&var` 本来就是 4 字节。必须**直接**传表达式。

语料侧：`slatms.cpp` 的裸 bool 实参 **6 → 0**，全部变成
`f2c_arg(f2c_l4(...))`。修复前生成物里共 **114 处 / 40 个文件**受此影响
（MATGEN 8 个 `?latm[st]` 各 6 处，另在 TESTING/LIN 与少数 SRC）。

### 门禁结果（R88 提交 `e60c1702` 后）

权威测量（`build_lapack/curr/` 内 `python3 lapack_testing.py --fail-if-empty
--fail-on-unrecognized --merge-apis`）：

| 类别 | 已跑 | 数值错 | 其他错 | 确定成功 |
|---|---|---|---|---|
| REAL | 1,630,755 | **0** | **0** | 1,630,755 |
| DOUBLE PRECISION | 1,631,577 | 28 | 0 | 1,631,549 |
| COMPLEX | 1,090,511 | **0** | **0** | 1,090,511 |
| COMPLEX16 | 1,091,572 | 29 | 0 | 1,091,543 |
| **合计** | **5,444,415** | **57** | **0** | **5,444,358** |

BLAS（两套 API）：315,872 跑 / 0 / 0。ctest：215 passed / 0 failed。

一次修复清掉**两个失败组**（同一根因）：

```
ssg/csg/zsg/dsg + stest/ctest/dtest 及全部 _64 版本 → 全部 0
（约 700 处，两套 API 合计）
```

门禁数值错 **821 → 57**，其他错 **53 → 0**。
**进度**：5,444,358 + 315,872 = **5,760,230 / 5,760,293 = 99.9989%**。

剩余 57 处集中在两组，均已锁定在我们的 `liblapack`：
- `dgd`/`zgd` 25×4 = 50（`?GGEVX` 的 RESULT(4) = `DIFest/DIFtru`）
- `dtest_rfp` 2×2 + `ztest_rfp` 4×2 = 12（`DLANSF`/`ZLANHF`，只在 `NORM='F'`）

---

## R89 — kind selector 必须在**每一层** contains 子单元里解析

**症状**：剩余的 57 处数值失败，两组 —— `dgd`/`zgd`/`dgd_64`/`zgd_64`
各 25（`?GGEVX` 的 RESULT(4) = `DIFest/DIFtru`），
`dtest_rfp`/`dtest_rfp_64` 各 2 + `ztest_rfp`/`ztest_rfp_64` 各 4
（`DLANSF`/`ZLANHF`，只在 `NORM='F'`）。参考构建全部为 0。

### 定位过程

1. **驱动级对拍**（同一份参考 EIG 驱动对象）：四组合矩阵
   `refLap_refTmg`→0、`refLap_curTmg`→0、`curLap_refTmg`→25、
   `curLap_curTmg`→25 ⇒ **根因在我们的 `liblapack`**。
2. **归档成员替换无效**（换 `dtgsna`/`dtgsyl`/`dtgsy2`/`dtgexc`/`dlags2`/
   `dggevx`/`dtgevc` 都还是 25）。
3. **把参考的 1937 个 SRC `.o` 直接放上链接命令行**（目标文件优先于归档）
   → 仍 25。用 `-Wl,-Map` 看，我们的归档只剩 8 个成员被引用。
   ⚠️ 这 8 个里有 6 个（`dlamch`/`slamch`/`lsame`/`droundup_lwork`/
   `sroundup_lwork`/`ilaver`/`dsecnd_INT_ETIME`）的参考 `.o` 在
   `SRC/CMakeFiles/lapack_obj.dir/__/INSTALL/`，**我的 glob 一开始漏了它们**，
   于是"逐个替换"每次传空字符串、测试空转 —— 又是假实验。
4. 补上后逐个试：只有 **`la_xisnan.F90.o`** 能让 25 → 0（单变量确认）。

### 根因

`SRC/la_xisnan.F90`：

```fortran
module LA_XISNAN
   logical function SISNAN( x )
   use LA_CONSTANTS, only: wp=>sp
   contains
      logical function SLAISNAN( x, y )      ! 孙辈
      use LA_CONSTANTS, only: wp=>sp
   end function SISNAN
   logical function DISNAN( x )
   use LA_CONSTANTS, only: wp=>dp
   contains
      logical function DLAISNAN( x, y )      ! 孙辈
      use LA_CONSTANTS, only: wp=>dp
   end function DISNAN
end module LA_XISNAN
```

`KindResolutionPass.run` 的 contains 遍历**只有一层**：

```python
for child in getattr(hu, 'contains', []):     # 只到 SISNAN / DISNAN
```

F2018 11.1.4 允许 contains 再套 contains，`SLAISNAN`/`DLAISNAN` 因此
**从未被访问**，它们的 `kind_name='wp'` 永远解析不了，声明停在映射 flag 的
默认宽度 = `f2c_r4`（应该是 `f2c_r8`）。

`DLAISNAN = ( x.ne.y )` 是**标准 NaN 检测**，两个实参同址且按 4 字节读，
`x != y` 恒为假：

```
      gfortran   我们
DISNAN(NaN)   T         F
```

`DISNAN` 被 `dlange`/`dlanhs`/`dlansf`/`zlanhf` 及 `?GGEVX` 的 DIF 路径使用，
失效后正好解释这 57 处。

### 修法

`KindResolutionPass` 改成递归（`_resolve_tree`），并把外层单元名显式传下去
做宿主关联（与 `_enter_child_context` 同理：两个宿主可能有同名子程序）。

### 影响面（实测语料）

只有 **9 个单元**嵌套 ≥2 层：`LA_XISNAN` + `{c,d,s,z}B1NRM2`（各含 `_64`）。
后 8 个（`BLAS/TESTING/sblat1.f` 等）的嵌套子程序没有 kind selector，
**不受影响** —— 所以 `LA_XISNAN` 就是全部受害集合。

### 验证

新测试 `tests/unit/test_contains_child_dummy_types.py`（2 条）：红线是上面
那个两层模块，**修复前红（`DISNAN(NaN) = F`）、修复后绿**；第二条守卫探针
本身（防止空转比较）。

**过程中的自我纠正**：我先在两处非根因的位置做了改动
（`decl_resolution._merge_type_decls` 的 `lookup_current`、
`lower_to_cppir._child_lambda_params` 的 own-type 兜底），逐层调试确认
真正的根因只在 `KindResolutionPass` 的一层递归后，**把这两处都撤掉了** ——
最小修复只动一个文件。

### 门禁结果（R89 提交 `769727b3` 后）—— 全绿

```
LAPACK checks: 5444415 run, 0 numerical error, 0 other error
BLAS   checks:  315872 run, 0 numerical error, 0 other error
ctest: 215 passed, 0 failed
benchmark OK — 112.090s (cpu)
```

权威测量（`--merge-apis`）：

| 类别 | 已跑 | 数值错 | 其他错 | 确定成功 |
|---|---|---|---|---|
| REAL | 1,630,755 | 0 | 0 | 1,630,755 |
| DOUBLE PRECISION | 1,631,577 | 0 | 0 | 1,631,577 |
| COMPLEX | 1,090,511 | 0 | 0 | 1,090,511 |
| COMPLEX16 | 1,091,572 | 0 | 0 | 1,091,572 |
| **LAPACK 合计** | **5,444,415** | **0** | **0** | **5,444,415** |
| BLAS | 315,872 | 0 | 0 | 315,872 |

**进度**：5,444,415 + 315,872 = **5,760,287 / 5,760,293 = 100.00%**，失败 **0**。
（**更正（R90）**：当时写的"锚点与实测已跑数差 6 是探针口径的既有差异，
非本次引入"是**错的**。那 6 个检查是 COMPLEX16 DMD 的真实失败 —— 见 R90。）

### 本次会话四轮累计

| | 会话起点 | R87 | R88 | R89 |
|---|---|---|---|---|
| 门禁数值错 | 4,269 | 821 | 57 | **0** |
| 门禁其他错 | 57 | 53 | 0 | **0** |
| ctest failed | 2 | 0 | 0 | **0** |

四个根因（都属"名字解析/ABI 宽度"这一类，而非算法错）：

- **R87** `PROCEDURE(iface) :: name` 声明被解析器整条丢弃 + 接口函数头的
  类型前缀没被认 → 回调哑元回落隐式 REAL → LOGICAL 返回值按浮点读 XMM0。
- **R88** LOGICAL 哑元的关系表达式实参（`jr > jkl`）是 1 字节 C++ `bool`，
  被调方按 4 字节 `f2c_l4` 读 → `.FALSE.` 读成 `.TRUE.`。
- **R89** kind selector 只在 contains 的**第一层**解析 → 孙辈子程序的
  `wp=>dp` 丢失 → NaN 检测恒假。

---

## R90 — `CMPLX(x, y, KIND=wp)` 的结果种类必须由 KIND 决定

### 症状（门禁**看不见**）

`zdmd` / `zdmd_64` 各 3 处 `ZGEDMD` 失败，且 `TMP_ZXW`/`TMP_AU` 两条
汇总行之后整个程序就停了：

```
 L Loop Index =            1
 M =  10      N =  5
 :( .................ZGEDMD FAILED!...
 The input parameters were SVRR  1 10 5 10 10 -1 2.2204460492503131E-015
 :( ..................ZGEDMD FAILED!...
 ................ ZGEDMDQ FAILED!...
（参考：L=1..4 跑完，`ZGEDMD :: ALL TESTS PASSED` + `ZGEDMDQ :: ALL TESTS PASSED`）
```

**门禁的 `benchmark OK` 抓不到它**：DMD 的失败行不匹配
`lapack_testing.py` 的数值错误正则（`^ ?Error in \w+`），那一行 `runs` 记 0，
`--merge-apis` 的合并汇总表于是比锚点少 6 个检查
（COMPLEX16 参考 1,091,578 vs 我们 1,091,572，其它三类一致）。
这是上一轮用户指出的"个位数不一致"的真身，不是我当时以为的"探针口径差异"。

程序停在 L=1 也**不是**第二个 bug：`zchkdmd.f90:655` 的 ZGEDMDQ 残差失败
分支下有一个 `STOP`。所以"只跑一轮"是设计如此。

### 定位（每一步都带对照）

1. **四路换库**（同一份参考驱动 + 换 `liblapack`/`libtmglib`/`libblas`）：

   | | 第一次调用 X(1,2) | ZGEDMD | ZGEDMDQ |
   |---|---|---|---|
   | 全参考 | -1.69258902427040614E-01 | 通过 | 通过 |
   | 参考 lapack + **我们的 tmglib** | 2.13185745751436236E-02 | **通过** | **通过** |
   | **我们的 lapack** + 参考 tmglib | -1.69258902427040614E-01 | 3 处失败 | 失败 |

   ⇒ 我们的 tmglib 让 ZA 不同，但检验自洽通过；**元凶是我们的 liblapack**。

2. **单目标文件替换**（参考一切 + 只把我们的 `zgedmd.cpp.o` 放链接行最前，
   `--allow-multiple-definition`）：`1 block / 0 PASSED / 3 FAILED`
   —— 精确复现。`zgedmdq.o` 单独换入无变化。

3. **双向插桩**：源码 `zgedmd.f90` 与生成码 `zgedmd.cpp` 各插同样的 dump
   （`GEDMD_DUMP` / unit 91），跑同一输入后逐点比对。**关键**：我们的
   `X`、`Y`、`SINGV`、`RES` 的输入侧逐位相同，`t_or_n`/`whtsvd`/LWORK 相同，
   调用的也是同一个 `zgesvd_`。但 `S`（Rayleigh 商）差 1e-8。
   逐层推进：`X`/`Y` 相同 → **VK（缩放后的 V_k）开始分叉**。

4. **决定性算术检验**（同一侧自洽，不依赖两侧对拍）：
   `W(i,j) = (V_k/Σ_k)(i,j)`，所以必须有 `W(i,j) × RWORK(i) == 原始 W(i,j)`：

   | | RAW_WR(1,1) / Σ₁ | 实际 VK(1,1) |
   |---|---|---|
   | 参考 | 1.5455167632003064e-01 | **1.54551676320030640e-01** ✓ |
   | 我们 | 1.5455167632003064e-01 | **1.54551677874704613e-01** ✗ |

   同一个商，参考逐位吻合、我们差 1.6e-9 ⇒ 差异**只在存进去的那一步**。

### 根因

`SRC/zgedmd.f90:1012`：

```fortran
W(i,j) = CMPLX(RWORK(N+i),ZERO,KIND=WP)*W(i,j)     ! WP = real64
```

`CMPLX` 在 `src/intrinsics.py` 被**无条件**映射到 `f2c::cmplx_float`
（返回 `f2c_c8`）。两个 `f2c_r8` 实参先被降为单精度、再隐式升回 `f2c_c16`
存进 `W` —— 白丢一半尾数。KIND 选择子被整个丢掉，而它**正是**
`COMPLEX(KIND=WP)` 与 `COMPLEX` 的唯一区别（F2018 16.9.49）。

1e-8 的相对误差随后被 `ZGEEV` 放大成 Rayleigh 商的 1e-8 偏差，
`RES(i)` 与驱动**独立**算的 `RES1(i)` 差 ~1e-9，判据
`|RES-RES1|·Σ_K/(ANORM·Σ_1) <= 10·M·N·EPS = 1.11e-13` 变成 `7.33e-12`。

### 三个 arg 形态，都是同一个根因

* `CMPLX(x, y, KIND=wp)` —— 语料形状。关键字实参**不被**重排到位置，
  它以赋值形状的节点（`kind = wp`）到达 `_lower_intrinsic_call`
  —— 与 `_intrinsic_kind_arg` 给 `INT/FLOAT/REAL` 消费的形状**完全相同**；
* `CMPLX(x, y, wp)` —— 真位置形式。**原来这一种连编都编不过**：
  `f2c::cmplx_float(r, s, wp)` 三个实参对两个形参；
* `CMPLX(x, KIND=wp)` —— 单操作数（语料没有，F2018 16.9.49 允许）。

修法：KIND 是**类型选择子**，剔除后由所选构造函数的返回类型承载宽度。
选择子解析不出来时，调用原样不动。与 R42/R43 对 `INT(x, KIND)` 的处理同类。

### 改的文件

| 文件 | 改动 |
|---|---|
| `src/intrinsics.py` | 新增 `complex_ctor_for_kind(width)`（宽度→构造函数名字的单一权威） |
| `src/lowering/expr_hir.py` | `CMPLX` 分支：定位 KIND 选择子 → `_intrinsic_kind_arg` 求值 → 丢弃该操作数 + 换构造函数名 |
| `tests/unit/test_intrinsic_kind_selector_is_not_an_operand.py` | 旧断言把辅助函数名写死成 `cmplx_float`（那正是 bug 的一半），改为按 KIND 断言**具体宽度**的构造函数 |
| `tests/unit/test_cmplx_kind_selector_picks_result_kind.py` | 新增 5 条 |

### 验证

新测试 `test_cmplx_kind_selector_picks_result_kind.py`（5 条）：
红线三条（关键字两操作数 + 位置形式 + 关键字单操作数）**修复前红**
（`3.33333343267440796E-01` vs 参考 `3.33333333333333315E-01`；
位置形式报编译失败），修复后 5 条全绿。
反向红线两条独立可失败：`DCMPLX` 不受影响；**省略** KIND 的
`CMPLX(x4, y4)` 仍是单精度复数（防"一律双精度"的过度修正）。

真实语料端到端：用重新生成的 `zgedmd.cpp` 替进参考链接（排在归档前必胜）：

```
PASSED=8 FAILED=0        （修复前 1 block / 0 PASSED / 3 FAILED）
 >>>> ZGEDMD :: ALL TESTS PASSED.
 >>>> ZGEDMDQ :: ALL TESTS PASSED.
```

### 过程中的错误与自我纠正

* 手写探针连错三次（`RES` 分配 20 而不是 N；`TOL=-1.0` 越界；`WHTSVD`
  声明成 CHARACTER），最后一次两边都崩 —— 我据此以为"越界写"，
  实际是探针自己的 bug。**放弃手写探针，改用真实驱动 + 双实现插桩**，
  一次就把范围从"某个越界写"缩到"VK 这一步"。
* 早期把 `free(): invalid pointer` 当成我们侧的证据，而参考侧同样崩
  —— 又一次"空输出/同形输出当成证据"。
* 中间误判过"tmglib 也是元凶"（因为 ZA 确实不同），四路换库 + 看
  最终判定才澄清：tmglib 只改变数据，检验自洽通过。

### 门禁结果（R90 提交 `120a203b`）—— 全绿，且那 6 个检查回来了

```
build OK — curr                       (11:57:40, 714.3s)
benchmark OK — 120.910s (cpu)
baseline StemState.PASS / benchmark StemState.PASS
GATE EXIT=0
```

权威测量（`build_lapack/curr/` 里 `lapack_testing.py --fail-if-empty
--fail-on-unrecognized --merge-apis`）：

| 类别 | 已跑 | 数值错 | 其他错 | 确定成功 | 占比 |
|---|---|---|---|---|---|
| REAL | 1,630,755 | 0 | 0 | 1,630,755 | 100.00% |
| DOUBLE PRECISION | 1,631,577 | 0 | 0 | 1,631,577 | 100.00% |
| COMPLEX | 1,090,511 | 0 | 0 | 1,090,511 | 100.00% |
| **COMPLEX16** | **1,091,578** | **0** | **0** | **1,091,578** | **100.00%** |
| **LAPACK 合计** | **5,444,421** | **0** | **0** | **5,444,421** | **100.00%** |

| 类别 | 已跑 | 数值错 | 其他错 | 确定成功 |
|---|---|---|---|---|
| BLAS REAL | 81,216 | 0 | 0 | 81,216 |
| BLAS DOUBLE PRECISION | 81,200 | 0 | 0 | 81,200 |
| BLAS COMPLEX | 76,728 | 0 | 0 | 76,728 |
| BLAS COMPLEX16 | 76,728 | 0 | 0 | 76,728 |
| **BLAS 合计** | **315,872** | **0** | **0** | **315,872** |

**进度**：5,444,421 + 315,872 = **5,760,293 / 5,760,293 = 100.00%**，
自检查失败 **0**。**与锚点逐位一致** —— COMPLEX16 从 R89 的 1,091,572
回到 1,091,578，正是这个 bug 吞掉的那 6 个检查。

八个 DMD 驱动（s/d/c/z × 默认与 `_64`）全部 `ALL TESTS PASSED`，
且都跑满 L=1..4：

```
sdmd / ddmd / cdmd / zdmd            >>>> ?GEDMD :: ALL TESTS PASSED.
sdmd_64 / ddmd_64 / cdmd_64 / zdmd_64 >>>> ?GEDMD_64 :: ALL TESTS PASSED.
```

**这次修的是门禁的盲区**：`benchmark OK` 只比对"数值错/其他错"计数，
而 DMD 失败走的是驱动自己的 PASSED/FAILED 判定、且
`zchkdmd.f90` 在 ZGEDMDQ 残差分支下有 `STOP`，于是 `runs` 记 0，
合并汇总表少 6 个检查 —— 门禁仍报 PASS。**"0 错误"不等于"全部检查都跑了"**：
分母（`nb test run`）本身也会被吃掉。

---

## R91 — FORMAT 标签属于**单元**，不属于它的**名字**

### 症状

`BLAS/TESTING/sblat2.f` 的输出每行比参考**多 1 字节**，`sed -n '14p'`
对比：`43 vs 44`，10 字符的 `SGEMV` 右移一列。任务描述记为
"A 描述符宽度被写成 `len+1`（`A10` → `A11`）"。

### 定位（三次探针失败 → 找到真正的触发条件）

单文件转译 **A11 = 0**（`A10` 65 处，全对）。三次逐字节复制语料行的探针
都"通过"。真正的触发条件是**同目录两个文件一起转**：

```
sblat2.f 单独:        65 × A10,  0 × A11        ← 正确
sblat2.f + sblat3.f:   3 × A10, 42 × A11        ← 串了
```

`sblat2.f` 与 `sblat3.f` **各有** `SCHK1`/`SCHK2`/`SCHK3`，且都用标签
`9999` 打同一句话，但宽度不同（`sblat2` 的 `SNAME` 是 `CHARACTER*10` →
`A10`；`sblat3` 是 `CHARACTER*11` → `A11`）。

### 根因

`FormatCollectorPass` 把表存成 `{unit_name: {label: fmt}}`，
`lower_to_cppir._current_format_labels` 只用**单元名**查表：

```python
format_labels[hu.name.lower()] = unit_labels          # 生产
fmt_labels = (ctx_pass.format_labels or {}).get(cur_unit, {})   # 消费
```

两个文件都有 `SCHK1` → 后收集的**覆盖**前一个 → `sblat2.f` 的 `9999`
拿到了 `sblat3.f` 的 `A11`。

**这是同一缺陷类的第三次出现**：

| 轮次 | 表 | 症状 |
|---|---|---|
| R59 | 表达式界重算 | 第二个文件的同名单元覆盖第一个 → 数组开成 `x(0)` → 段错误 |
| R12 | 名字解析 | 同名单元的名字答错单元 |
| **R91** | `ctx.format_labels` | `sblat2` 的 `A10` 拿到 `sblat3` 的 `A11` |

`infrastructure.py` 里那条注解**本来就写着 `file_id → ...`** —— 意图是对的、
实现漏改了。`ScopedSymbolTable` 与 `module_rename_map` 早已用
`(file_id, unit_name)` 键。

### 改的文件

| 文件 | 改动 |
|---|---|
| `src/passes/format_collector.py` | 键改 `(file_id, unit_name)`；新增 `_labels_key()` 作为**这对键的唯一拼写**（生产方与消费方共用，不可能漂移） |
| `src/passes/lower_to_cppir.py` | `_current_format_labels` 接 `cur_file_id` 并按新键查表（父单元回退同理） |
| `src/passes/infrastructure.py` | 注解改成 `Dict[tuple, ...]`，注释说明为什么不能用名字 |
| `tests/unit/test_analysis_passes.py` | 旧契约断言更新到新键；**新增**"两个文件的同名 `chk1` 各留自己的表"用例 |
| `tests/unit/test_format_labels_are_per_unit_not_per_name.py` | 新增 2 条（红线 + 单文件反向红线） |

### 验证

红线测试**修复前红**（双文件 `{'11': 42, '1': 20, '10': 3}` vs 单文件
`{'10': 65, '1': 33}`），修复后绿。全量单测 **1533 passed / 0 failed**。

**门禁构建里的真实产物**（比单测更有说服力）：

```
sblat2.cpp:  65 × A10,  0 × A11      （修复前 3 × A10, 42 × A11）
sblat3.cpp:  45 × A11                （不变，它源里就是 A11）
```

端到端：`sblat2.out` 与参考**只差计时行**（`0.01` vs `0.00` 秒）：

```
<  Total time used =         0.01 seconds
---
>  Total time used =         0.00 seconds
```

原先的列位差异（43 vs 44 字节）**完全消失**，第 14 行逐字节相同。

### 门禁结果（R91 提交 `bce9ca3e`）—— 全绿

```
build OK — curr        (718.8s)
benchmark OK — 120.570s (cpu)
GATE EXIT=0
```

| 类别 | 已跑 | 数值错 | 其他错 | 确定成功 |
|---|---|---|---|---|
| REAL | 1,630,755 | 0 | 0 | 1,630,755 |
| DOUBLE PRECISION | 1,631,577 | 0 | 0 | 1,631,577 |
| COMPLEX | 1,090,511 | 0 | 0 | 1,090,511 |
| COMPLEX16 | 1,091,578 | 0 | 0 | 1,091,578 |
| **LAPACK 合计** | **5,444,421** | **0** | **0** | **5,444,421** |
| **BLAS 合计** | **315,872** | **0** | **0** | **315,872** |

**进度**：5,444,421 + 315,872 = **5,760,293 / 5,760,293 = 100.00%**，失败 **0**。

### 方法论教训

**单文件转译永远复现不出这一类 bug。** 三次探针全部"通过"不是探针写错了，
而是触发条件（同目录同名单元）在单文件下不存在。最小复现是
**两个文件一起转** —— 这与 R59 的教训同形：症状在第二个文件里，
而第一个文件看起来完全正常。

---

## R92 — 假定大小哑元 (`A(LDA,*)`) 的下标恢复 Fortran 形态

### 背景

任务 #23「数组可读性」的第 1 项要求把 `A(KWTOP,KWTOP-1)` 从展平的
`a[((kwtop-1-1))*((1)*(lda))+((kwtop-1))]` 变成 `a(kwtop, kwtop-1)`。
任务描述的前提是「两种形式并存……不是能力缺失，是两条路径不一致」。

**这个前提只对了一半，动手前先把它查清楚是这一轮的主要工作。**

### 定位：展平不是不一致，是一条**有实测支撑、且挂着硬性能门禁**的优化

实测（`scripts_v2/test_perf.py`，同一日内交替多轮）：

| 配置 | `perf_gauss2_complex` wall | cyc | 判定 |
|---|---|---|---|
| 常量界数值型**局部量**展平（现状） | 0.93 | 0.97 | PASS |
| 同上改走 `operator()` | **2.71** | **2.88** | **FAIL**（门禁 1.1） |

2.7–2.9x，精确复现了 `_use_cstyle_subscript` 注释里记的 2.8x，也复现了
`tests/perf/perf_gauss2_complex.f` 头部的实测（"SOL9 里 gauss2_ 从 7% 涨到
16%"）。根因是那类局部量降级成 **static** `f2c::arr`，`_dims/_lb/_owns/_p`
在 `.bss`，`operator()` 每次取元素重新加载 + 重测，而 `_dims[0]` 又是运行期
值（`lda`），编译器提不出去。

所以：**常量界数值型局部量的展平必须保留**。同一轮里 `perf_small_local_arr`
是另一个原因（小定长局部量每次调用 malloc/free），也不受影响。

### 改动：只去扁平化**假定大小哑元**

`_lower_cstyle_param` 的 `is_assumed_ptr` 分支（`REAL A(LDA,*)`，
`csyswapr`/`spbtrf`/`claqr3` 的那一类）改发 `CppFortranArrayRef`，
即 `operator()`，保留原始 Fortran 下标。

**为什么逐位相同**：`operator()` 自己减 `_lb`，而 `_lb` 就是这个符号的
lower bound —— `abi.calling._arr_view_deref` 构造 view 时用的和
`_param_subscript_info` 读的是**同一个** `CppArrayType.lower_bounds`。所以

* `lb=1`：`a(i,j)` → `_idx = i-1`，与展平式 `(i-1)` 相同
* `lb=0`：`a(i,j)` → `_idx = i-0`，与展平式 `(i-0)` 相同

实测（全 13 个 perf 用例，改动前后逐项交替）：

```
perf_gmmats_smallmatmul   1.13|1.13  →  1.13|1.13    无变化
其余 12 例                 逐项在噪声内
```

即**性能中性**——与上面那条 2.7–2.9x 不矛盾：`is_assumed_ptr` 的 view 是
**非拥有**的，`_owns=false` 短路了 sink 检查，_dims[0] 也进不了热循环的
寻址。这也解释了为什么语料里两个 `A(LDA,*)` 哑元早就在走 `operator()`
（`csyswapr`），而只有 `is_assumed_ptr` 那一条留在展平上。

### 决定性证据

任务给的原始例子 `claqr3.f:381  S = H( KWTOP, KWTOP-1 )`（`H(LDH,*)`）：

```c
// 改动前
s = h[((f2c::isub(kwtop, f2c_i4(1)) - 1)) * ((1) * (ldh)) + ((kwtop - 1))];
// 改动后
s = h(kwtop, f2c::isub(kwtop, f2c_i4(1)));
```

值等价由 `tests/unit/test_assumed_size_binds_as_arr.py` 新增的两条钉住：
`Z(LDZ,*)` 上写 `Z(I,1)`/`Z(I,2)`，**主维 LDZ=6 与循环上界 N=3 不等**，
跑 C++ 与 gfortran 逐值对拍。结构测试在 HEAD 上是**真红**
（`z[((1-1))*((1)*(ldz))+((i-1))]`），修复后转绿；值测试在 HEAD 上就通过
（值一直是对的，只是写法变了），它的角色是**等价性护栏**，不是红测试。

### 我推翻的自己的错误假设

1. **"去扁平化是纯可读性改动"** —— 错。对局部量是 2.7x 的代价，实测出来的。
2. **第一次微基准得出 0.998x（无差异）** —— 形状就错了：用的是**栈上**局部
   `arr`，编译器把 `_dims` 提出了循环；真实热例是 `.bss` 里的 static 数组。
   同构样本只证明一条代码路径，不能推翻仓库里已有的实测。
3. **想写进注释的"末维 `*` 被展平成 1 会静默算错"** —— 查了才知 rank-2 时
   `*` 只进 `capacity()`、不进步长，算术是**对的**；rank≥3 才会错，而语料里
   **没有** rank≥3 的假定大小哑元。没有证据的话不写进注释。

### 未做（及其理由）

第 2 项（切片 `A(:,:)` → `operator()`）与第 3 项（整数包装）见下节。

#### 第 2 项：切片保留 `.slice(...)`，**不**改 `operator()`

任务希望的形态是 `A({KWTOP,KWBOT}, KWTOP-1)`，现状是
`a.col(isub(kwtop,1), range{kwtop,kwbot})`。**维序并没有被重排**——任务描述
里的"维序被重排（Fortran 是行,列）"是误读：`col(idx, range{...})` 的
`range` 作用在**其余维度**上，而 Fortran `A(KWTOP:KWBOT, KWTOP-1)` 里那
一列正是 `range` 落在第 1 维、标量落在第 2 维，两者一致。

语料里切片本来就很少：`.slice(` 328 处、`.col(` 192 处、`.row(` 0 处
（`cpp_candidates` 全量 6795 个 .cpp）。相比第 1 项（展平 117,502 处），
这一项的可读性收益小一个数量级。

而代价是真实的：`CppSliceRef`/`CppColRef` 现在映射到运行时的
`col_proxy`/`range_proxy`（可写代理、支持初始化列表赋值、连续时返回非拥有
view 以便写回调用方存储），换成 `operator()(...)` 需要让 `operator()`
同时接 `range` 并返回**同样可写**的代理——即把 `slice()` 的整套重载族
（全 range → 扁平 `arr<T,1>`；含标量 → 多返回秩）在 `operator()` 上重建
一遍，同时不能破坏"纯标量实参必须返回 `T&`"这条硬约束（`f2c_arg(elem)`
184,420 处、`&a(i,j)` 大量用于 `void*` ABI）。这是运行时代理层的重构，
收益 520 处，风险落在最热的类型上。

**结论：不做。** 第 1 项（117,502 处）已经交付了这次任务绝大部分的可读性
收益。

#### 第 3 项：`-fwrapv` 实测**代价约 2 倍**，不可用

任务要求"必须先实测 -fwrapv 的优化代价"。实测方法：把 `dgetrf`/`dpotrf`/
`dgemm`/`dsyrk` 的生成目标码**分别**用带/不带该选项编译，放在归档前链接
（`-Wl,--allow-multiple-definition`），同一进程内交替跑（4 轮，±1% 一致）：

| 核 | 默认 | `-fwrapv` | `-fno-strict-overflow` |
|---|---|---|---|
| dgetrf | 0.088 s | 0.170 s (**1.93x**) | 0.160 s (1.81x) |
| dgemm | 0.497 s | 0.989 s (**1.99x**) | 0.991 s (1.99x) |
| dsyrk | 0.201 s | 0.521 s (**2.58x**) | 0.519 s (2.58x) |

`-fno-strict-overflow` 代价相同（GCC 下两者施加同样的优化限制）。原因：
这两个选项都禁止"有符号不溢出"假设，而 LAPACK 热核的向量化和归纳变量
强度削减依赖它。旁证：目标码反而**变小**（dtrsm −9.8%、dsyrk −5.5%），
正是向量化被关掉的信号。

另外，`f2c::iadd/isub/imul`（361,820 处）**本来就**用
`static_cast<U>`/`make_unsigned<T>` 显式回绕（`common.h:841-891`），
语义已经正确；`-fwrapv` 只影响**裸**算术。即"付 2 倍代价去修一个大部分
已经正确的语义"，不划算。

**结论：不加 `-fwrapv`。** 交付物是这份实测，不是改动。

### 门禁结果（R92 提交 `d2aec2c9`，权威口径 `lapack_testing.py --merge-apis`）

```
  SUMMARY                nb test run      numerical error          other error
  REAL                       1630755          0   (0.00%)          0   (0.00%)
  DOUBLE PRECISION           1631577          0   (0.00%)          0   (0.00%)
  COMPLEX                    1090511          0   (0.00%)          0   (0.00%)
  COMPLEX16                  1091578          0   (0.00%)          0   (0.00%)
  --> ALL PRECISIONS         5444421          0   (0.00%)          0   (0.00%)
  BLAS ALL PRECISIONS         315872          0   (0.00%)          0   (0.00%)
```

LAPACK + BLAS = **5,760,293** 检查，**0 numerical error / 0 other error**。
`build OK` / `benchmark OK — 122.170s (cpu)`（R91 基线 120.570s，差 +1.3%，
在噪声内，与"假定大小哑元去扁平化性能中性"的全 perf 语料实测一致）。

---

## R92-1 — R92 把下游那条 CHARACTER 守卫变成了死代码

### 症状

`regression_test.sh` TEST 1 挂：

```
CPP_BUILD_FAIL  intrinsics_iargc_getarg     [i4_ifort] / [i8_ifort]
CPP_BUILD_FAIL  string_sub_array_passing    [i4_ifort] / [i8_ifort]
RunStatus.DIFF  print                       [i4_ifort]
6245 results: 6032 PASS, 1 DIFF, 4 CPP_BUILD_FAIL, 208 SKIP
```

**只有 `ifort` 变体挂，`gfortran` 变体全过** —— 这是第一条线索：不是数值问题
（数值问题两侧都会挂），而是**某个 ABI 形状**在 ifort 下才走到。

### 根因

`_lower_cstyle_param` 的分支链**顺序**被 R92 改错了：

```python
if is_assumed_ptr:                      # ← R92 在这里加了无条件 return
    return CppFortranArrayRef(...)      #   渲染成 name(...)
# ↓ 永远到不了（死代码）
if (isinstance(_cpp_t, _CAT) and isinstance(_cpp_t.element_type, CppStringType)
        and not ...deferred and _cpp_t.element_type.length <= 0):
    return CppArrayRef(name=safe_name, indices=adj_indices)   # 必须是 []
```

那条 CHARACTER 守卫的注释**早就写明**为什么必须用 `[]`：假定长度的字符
数组由 ABI 传"扁平 char 缓冲 + 每元素隐藏长度"，`void*` deref 块把它暴露成
一个 **`fstring_view`**，而 `fstring_view::operator[]` 给的是第 i 个**元素
视图**；`operator()` 只给 `char&`。于是：

```c
strs1(i) = "AbCd";              // error: invalid conversion from 'const char*' to 'char'
f2c::getarg(i, buf(i));         // error: no matching function; fstring<M> vs char
```

关键：**假定大小的字符数组恰好也是 `is_assumed_ptr`**。R92 把
`is_assumed_ptr` 读成了"数值哑元"的同义词，而它的字面含义只是"末维是 `*`"；
守卫又在**下游**、不在改动的那几行里，所以"读过这个文件"等于没看见。

### 修复

把下游那条守卫的谓词提成**具名函数 `_is_assumed_char_elem_array`**，
两个分支共用（`()` 分支加 `and not _is_assumed_char_elem_array(_cpp_t)`），
让二者不可能再答得不一样。数值哑元的 `()` 形态（R92 的收益）原样保留。

### 决定性证据

* 结构：修复后字符哑元回到 `[]` —— `strs1[(i - 1)] = "AbCd"`、
  `f2c::getarg(i, buf[(i - 1)])`；数值的 `s = h(kwtop, isub(kwtop,1))` 不变。
* 红测试：`tests/unit/test_assumed_size_binds_as_arr.py` 新增
  `test_assumed_size_character_array_keeps_element_view_subscripts`
  （形态 + 编译双断言），**移掉守卫即失败、加回即通过**；另加一条对照组
  `test_numeric_assumed_size_dummy_still_keeps_fortran_form` 钉住 R92 的收益
  没被一并回退。
* 回归：`regression_test.sh` → **ALL TESTS PASSED (5 passed, 0 failed)**。

### 为什么 R92 自己的测试没抓住

R92 的测试只用 `Z(LDZ,*)`（**数值**）跨到新代码，而缺陷在**字符**那条路。
R92 的 commit message 里我还写了"两个形状的测试"——那是数值/字符的
**写法**不同，不是**代码路径**不同。跨路的样本（这两个 e2e 用例）**一直
在仓库里**，这就是"样本必须跨到受影响的每条路"的又一个实例。

### 我推翻的自己的错误假设

1. **"删掉 `build_lapack/` 导致回归"** —— 错。`CPP_BUILD_FAIL` 是生成的
   C++ 编译不过，与构建目录是否存在无关。我把"环境被动过"当成了"回归的
   原因"，而真正的证据（编译错误文本）一开始就能拿到。
2. **"假定大小哑元只有数值一种"** —— 错。语料里假定大小哑元 3307 处数值
   + 5 处 CHARACTER，而 CHARACTER 正是不走 `()` 的那一支。

### 性能

TEST 2 十三个 perf 用例全 PASS，且逐项与修复前一致
（`perf_gauss2_complex` 0.99|0.97、`perf_gmmats_smallmatmul` 1.14|1.13）；
TEST 5 LAPACK 基准 121.540s (cpu)、参考 112.960s。改动只影响**字符数组的
下标渲染**，数值路径逐字节不变，无性能影响。

### 回归结果（`regression_test.sh`，本机）

```
✔ TEST 1 — 最小复现案例回归测试 PASS   (1699: 1670 PASS / 0 DIFF / 0 FAIL / 29 skip)
✔ TEST 2 — 效率复现案例现状 PASS       (13 cases, 0 FAIL)
✔ TEST 3 — NASTRAN95 回归测试 PASS
✔ TEST 4 — MYSTRAN 流程 PASS
✔ TEST 5 — LAPACK 回归测试 PASS
ALL TESTS PASSED (5 passed, 0 failed, 0 status-only)
```

LAPACK 5,444,421 / BLAS 315,872，**0 numerical error / 0 other error**。

---

## R93 — 新构建机制让 `nastran.f90` 第一次真正被编译，暴露它自己的 4 个缺陷

### 背景：为什么这些缺陷以前看不见

`mds/nastran.f90` 是 NASTRAN 的**主程序**。旧的 per-corpus builder 把
`nastran.f90` 放在**链接行**上交给 gfortran 编，从不把它转成 C++，所以这个
文件里的缺陷一直不可见。`c988d538` 删掉三个 per-corpus builder 后，构建由
协议驱动（`builder_seam` → `generic_builder` → `src/flat_cmake.py`），
`nastran.cpp` 像任何单元一样被编译 —— 于是它编不过。

这是"**新机制完全取代旧机制**"这条线暴露出来的第一批缺陷：不是新机制引入的
bug，而是旧机制一直遮着的 bug。

### 缺陷 1：CHARACTER 选择子的 `SELECT CASE` 发了 C++ `switch`

Fortran 的 `SELECT CASE` 接受 CHARACTER 选择子，C++ `switch` 要求整型：

```
nastran.cpp:191: error: switch quantity not an integer
```

lowering 本来就有 if-else 链（开区间 `(: H)` 用它），但**派发只问了"有没有
开区间"**，于是没有区间的 CHARACTER 选择走了 `switch` 分支。修法是把问题问全
（`_selects_on_character`），并让链的临时量取**选择子的类型**（`auto`）而不是
`INTEGER`。

### 缺陷 2：`TRIM` 不接受 COMMON 块里的 CHARACTER

模板实参推导不考虑用户定义的隐式转换，`trim(rfdircty)`（`rfdircty` 是
`common_ref<fstring<72>>`）找不到重载。`INDEX` 早就带着这个转发器（`common.h`
里注释写了为什么），`TRIM` 漏了。

### 缺陷 3（**唯一也是运行时的**）：namelist 读取器读不了语料自己的卡

这一条编译期看不见，能链接成功，然后在**第一个 deck** 上失败
（`nastran.f90` 的 `case default` 会 `print "Error reading the memory
namelist."` 然后 `stop`）。

读取器匹配的是**字面量 `NAME=`**，而语料自己的卡
（`benchmarks/NASTRAN-95/bin/nastran.nml`）写的是：

```
&memory
  dbmem = 12000000        ← `=` 两侧都有空格
  ocmem =  2000000
/
&funits
  ftn(11) = 'NONE'        ← 每行一个**带下标**的元素
  ...
  ftn(21) = 'NONE'
/
```

**实测（不是推断）**：对着真实卡跑探针，四个组全部读失败 —— 包括早就有重载的
标量 `memory` 和 `directories`。所以这根本不是"少一个数组重载"：**卡里没有
一个名字匹配得上**。改成按**名字**匹配（再要求 `=`、下标、右边界），并让
**组头也按名字匹配**（一个流里连着几个组，每个 `.add()` 要跳到自己的组）。

> 这一条是靠**把读取器指向真实卡**发现的，不是靠照着重写器猜格式写测试。
> 数组重载的第一版是照**猜的**格式（`FTN = 'a','b','c'`）写的 —— 那个格式
> 树里没有任何一份卡在用 —— 它的测试通过，而语料照样什么都读不出来。

### 缺陷 4：同一个函数里两个 if 链 SELECT 共用临时量

**这条是缺陷 1 的修法之外，构建继续往前推进才露出来的**（TEST 3 在 baseline
构建阶段挂）。`nastran_cmd_line` 里连着两个 SELECT，**恰好都降成 if 链**：

```fortran
select case (status)        ! 开区间        → if 链，整型
case (1:) / case (:-1) / case default
select case (trim(theArg))  ! CHARACTER     → if 链
case ('-o') / case ('-l') / case default
```

链的临时量名字是**固定的** `_f2c_sw_val`，而 `_dedup_unit_body` 在**一个
Fortran 函数作用域**内按名字去重 `CppVarDecl`，只留第一个 —— 第二个链的声明
被丢掉，它的比较落在了**第一个链的** `f2c_i4` 上：

```
nastran.cpp:191: error: ISO C++ forbids comparison between pointer and integer
```

于是缺陷 1 的类型修复**在这里完全没生效**：第二个声明根本没进输出。

修法与既有的 counted-DO 临时量（`_do_it_<n>`）同构 —— **按 SELECT 唯一**，
计数器放在 **pass 上**。`expr_hir.py` 里 `do_trip_counter` 的注释已经写死了
"不能从内容推导、也不能放在 ctx 上"的原因（`LowerContext` 在
unit/ENTRY/label-copy 边界会重建，per-ctx 计数器会重启并碰撞，审计 round 5）。
`select_counter` 照它的样子 seed / harvest / reset。

### 教训

1. **"零引用"不等于"没人在用"** —— 同批次的另一个发现：`src/cmake_build.py`
   与 `src/cmake_sources.py` 确实没有任何 import，但 `deepf2c_test.cmake` 的
   `file(GLOB_RECURSE ... src/*.py)` + `CACHE INTERNAL` 把它们列成了 ninja
   依赖。删掉之后**陈旧缓存**仍指着它们，`ninja` 报
   `missing and no known rule to make it`，1439 个用例 CONVERT_FAIL。清缓存即
   恢复；已加 `CONFIGURE_DEPENDS` 让 glob 随树变化重扫。
2. **固定名字的合成临时量 + 按名去重 = 跨语句碰撞**。同作用域两个 SELECT
   会撞；这和 `dostep_samecontent_siblings.f` 是同一类。新加合成临时量时，
   先问"同一函数里会不会出现两次"。
3. **修复要对着真实输入验，不是对着自己猜的输入验**。缺陷 3 的第一版测试通过
   而语料读不出任何东西。

### 回归结果（`regression_test.sh`，本机）

见下方 R93 gate 小节。

## R93-1 — `nastran.f90` 编译通过后，基准阶段暴露的 2 个缺陷

R93 让 `nastran.f90` 第一次真正编成 C++。**编译**过去了，但 TEST 3 的基准阶段
随即报 `PASS: 119 / DIFF: 13`。这 13 个 DIFF 全部落在 D02-* 重启链上，根因只有
两个，而且都在**运行时**（不是转译器）——修完后 DIFF 13 → 2 → 0。

### 缺陷 5：`sprintf_builder::operator,` 少了 `std::string` 那一条臂

内部文件 WRITE 走 `sprintf_builder`（`write.h`），`operator,` 按值的**类型**
分派到各条 A 格式（`%s` 形态）的臂上。`fstring<N>` 有臂，`std::string` 没有 ——
于是 `std::string` 落到了**非 A 格式**的默认臂，被当成指针写进了文件名。

NASTRAN 的 SOF（substructure operating file）子系统用内部文件 WRITE 拼
`DSOPFF`/`DSREAD` 的文件名，再拿这个名字去 `OPEN(UNIT=90)`。指针文本让
`unit 90` 的 OPEN 越界，其后整条 D02 链全错。

这条**是被 R93 暴露的**，但不在 `nastran.f90` 里：修好编译之后，`nastran.f90`
才作为 C++ 参与链接；在此之前它作为 Fortran 对象链接，**内部 WRITE 走的是
gfortran 自己的运行时**，所以一直是"对"的。

### 缺陷 6：数组**元素**的子串用了写死的 `- 1`，无视数组自己的下界

`character(len=80), dimension(11:21) :: ftn` 的**元素子串**
`ftn(15)(1:4)`，读/写两侧都把元素下标发成了扁平的 `[(i) - 1]`：

```cpp
ftn[(15) - 1].substr(1, 4)     // 错：读的是 element 5（下界 11 时 = i - 10）
f2c::trim(ftn(15))             // 对：紧邻的一行，普通元素引用早就是 operator()
```

`[(i) - 1]` 只在**下界为 1** 时成立。运行时 `f2c::arr<T,N>` **带着**自己的 lbound
（`array_v2.h:340` 的 `operator()` 减 `_lb`；`[]` 在 402 行已标 DEPRECATED），
所以正确形态就是 `ftn(i)` —— 与**紧邻那行**的普通元素引用**完全一致**。

`ftn` 存 11 个元素（槽 0..10 合法），而下界是 11 ⇒ 下标 12 以上**全部越界**，
下界 11 的 `ftn(11)` 也读错了元素（读槽 10 = 元素 21）。

NASTRAN 用 `ftn(15)(1:4) == 'NONE'` 决定每个文件单元的名字。扁平下标读到的是
元素 5 的 `'NONE'` 填充值 ⇒ **每个单元都取默认名** ⇒ T00-00-1A 打出
`(NONE )`，而金标是 `(t00001a.ftn15 )`；T01-23-1A 同因。

读（`CppSubstringRef`）与写（`CppSubstringWrite`）是**两条独立的代码路径**，
注释里早已写明互为镜像 —— 两条一起改，否则同一元素的读和写会落在两种不同的
下标形态上。裸 C 数组（定长派生类型成员 / 外部模块裸数组，没有 `operator()`）
那条分支保留 `[]`，但改成按**它自己的**下界偏移（`raw_array_lb`），不再写死 1。

### 教训

1. **"修好编译"和"修好行为"是两次验收**。缺陷 5 是 R93 的**下游**：`nastran.f90`
   一进 C++，它的内部 WRITE 就从 gfortran 运行时换成了我们的
   `sprintf_builder`，同一份源码换了一条实现路径。**换路径的那一刻，旧实现一直
   替你遮着的缺陷就归你了。**
2. **同一个量在相邻两行有两种写法，先查是谁在下标它**。`ftn[(i) - 1]` 和
   `ftn(i)` 隔了一行 —— 并列存在就是最便宜的探针。这与
   `coexisting-paths-may-be-a-measured-optimization` 是同一类问题的镜像：那里
   要先查"并存是不是实测优化"，这里要查"并存是不是一条路径漏了 lbound"。
3. **写死的 `- 1` 是一个假设，不是一次转换**。`[(i) - 1]` 读起来像"Fortran 1 基
   转 C 0 基"，实际是断言了**下界等于 1**。这个断言在 20 个语料里对，在第 21 个
   （NASTRAN 的 `ftn`）错。凡是要转基，问一句"下界从哪来"。
4. **DIFF 计数降下来不等于缺陷数降下来**。13 → 2 是两个根因去掉一个的
   结果（`symptom-count-hides-root-cause-count`）；剩下的 2 是**另一个**根因，
   而它和第一个既不同层（运行时 vs 转译器）也不同类。

## R93-2 — 我上一版的修复按「形状」判定,打挂了 28 个用例

R93-1 的缺陷 6 修好之后,第一次跑门禁 **TEST 1 挂了**:6263 个结果里
28 个 `CPP_BUILD_FAIL`,是 **7 个 character 数组用例 × 4 个配置** ——
改之前它们全是 PASS。**这 28 个是我自己弄出来的回归,不是既有缺陷。**

### 根因:同一个下标点,有三种容器

`ftn(i)(1:4)` 这种「数组元素 + 子串」的落点其实有**三种**容器,而只有一种
有 `operator()`:

| 容器 | 下界在哪 | 元素取法 |
|---|---|---|
| `f2c::arr<T,N>` | 自己带着(`set_lbound`),`operator()` 减 `_lb` | `a(i)` |
| `f2c::fstring_view` | 无(元素长度是运行时值) | `a[i]`,**且 `operator()(i)` 是字符不是元素** |
| 裸 C 数组 `extern T name[N]` | 声明里的 `lower_bounds` | `a[i - lb]` |

我上一版写的是**形状判断**——「目标只有一个下标 ⇒ 它就是 `f2c::arr` ⇒
`operator()` 对」——于是把后两种也发成了 `operator()`:

```
error: expression cannot be used as a function          (fstring_view)
error: request for member 'substr' in
       'jcard.f2c::fstring_view::operator()((size_t)i)',
       which is of non-class type 'char'
```

`fstring_view` 尤其阴:它的 `operator()(i)` **能编译**,但它是**1-based 字符**
访问(返回 `char`),所以 `jcard(i).substr(...)` 里的 `jcard(i)` 是 `char`,
`.substr` 找不到 —— 错误信息指向 `.substr`,而真正的错在 `()`。

`CHARACTER*(*) :: JCARD(10)`(显式形状 + 假定长度)也是这个容器,这就是为什么
「假定尺寸」不是判据 —— 判据是**元素长度是不是编译期常量**。

### 修法:问声明,不问形状

仓库里**已经有**这个问题的唯一权威:

```python
_is_assumed_char_elem_array(cat)   # expr_hir.py
"""True when *cat*'s elements go through the ``fstring_view`` slice ABI."""
```

普通下标路径和 deref 块早就在共用它(`CppParam.is_assumed_char` 驱动),
**只有元素子串这两条路(读/写)漏了**。现在四条路都问同一个函数。
外部模块裸数组由 `is_bare_array_view` 回答 —— 和 section 那几条路一致。

> 这是 `unify-the-data-source-not-the-merge` 的正例:**权威早就存在**,
> 我第一版没去找它,凭形状自己推了一个,于是多出第三种写法。

### 附带发现的两个缺陷(都是「跑起来」才露出来的)

**7a. 写路径的 `hi` 和它自己的前缀用了两种下标。** 省略上界的子串写
`s(lo:)` 会把 `hi` 解析成元素的 `.len()`,而那段**单独**算了一遍元素引用,
用的是老的扁平写法。于是一条语句里两个元素:

```cpp
cc_cmd_describers(i).write_substr(1, cc_cmd_describers[(i) - 1].len(), " ");
```

**读前缀和写前缀必须走同一个分支** —— 这条已经写进注释。

**7b. `CALL SECOND(N)` 打到了用户自己的 `SUBROUTINE SECOND`。** R93 里为
NASTRAN 的 `CALL SECOND(SYSTM(18))` 加的 builtin 映射是**无条件**的,于是
`gap_save_hoist_same_name_shadow_variant` 里用户自己定义的
`SUBROUTINE SECOND(N)` 被改写成运行时 `f2c::second(10)` ——
非 const `int&` 绑字面量,编不过。修法与同一个函数里的 `flush` 一致:
**程序自己的过程优先**(`is_procedure`)。

**它为什么现在才露出来**:加新夹具改变了测试的 GLOB,逼出一次**全量重转译**;
在那之前,对象是 `SECOND` 映射**之前**建的,一直没被重新生成。
(`zero-references-is-blind-to-build-globs` 的镜像:构建缓存对源码变化也有一层盲。)

### 一个必须留意的边界

`is_procedure` 是**源码声明**级的事实,不是「这次编译里有这个符号」。
NASTRAN 的语料里**确实有** `mds/second.f`(定义了 `SUBROUTINE SECOND`),
但它**不在** compile database 的 1830 个单元里 —— 参考构建也没有它的 `.o`
(实测:gfortran 的 `CALL SECOND` 由内建提供)。

判据是 `sources = sorted({c.file for c in cmds})`(`build_plan.resolve`),
即**协议**。语料目录里有这个文件,不等于它被编译过
(`compile-commands-is-sole-authority`)。按这个判据:NASTRAN 的 `second`
不是 procedure(内建生效),夹具的是(用户定义生效)—— 两边都对。

### 教训

1. **「形状对」不等于「契约对」。** 一个下标点可能在几种容器上都出现;按
   形状推容器,就会在没样本的那几种上翻车。**先找权威谓词**——它往往已经
   存在,因为别的路径早就需要回答同一个问题。
2. **红色测试只证明了「这条路上有缺陷」,没证明「修法对别的路安全」。**
   我的新夹具在缺陷上确实红了,而同一个提交打挂了 28 个它**没走到**的用例。
   改 emitter 这种多路共用的点时,必须跑全量,不能只跑自己那条路。
3. **能在两种容器上都编译的写法,仍然可能语义错。** `fstring_view::operator()`
   编译得过,只是它给的是**字符**。判据要问「这个容器把 `()` 定义成什么」,
   不是「`()` 能不能编译」。

## R93-3 — TEST 4/TEST 5 各暴露一个根因,都不是"落点"

落点缺陷修好之后(MYSTRAN 从 112s 挂在 CMake configure → 509s 跑完构建进入基准),
TEST 4 与 TEST 5 各暴露出一个**更深**的根因。两者都与落点无关。

### 缺陷 10:TYPE/kind 的 `USE` 重命名没被解析 ⇒ DOUBLE 降级成 REAL

MYSTRAN 基准 `DIFF(256)`,其中 **540 个用例**打出
`*ERROR 1612: LAPACK DRIVER DSYEV CANNOT CONVERGE`(参考侧 0 个)。

我用**归档里 09-20 的 C++ 二进制**(上次门禁 PASS 时保存的)做对拍,先得到
"0 vs 4"—— 但那次探针看的是 stdout,而输出写进 `fort.6`,所以那个"0"是**假通过**
(`empty-output-equality-is-a-false-pass` 的同族)。重做后才成立。

逐层缩到最小复现:

```
转译版 dsteqr(d=(2,3,4), e=(1,1,0)) → info=2,特征值垃圾
原生 gfortran dsteqr(同一输入)      → info=0,特征值 0.267949 2 3.732051
触发条件:3×3 且 ≥2 个连续非零非对角元(需要 Givens 旋转)
```

再缩到**单一例程**:

```
dlartg(1, -1) → c=5.26e-315, s=0, r=0      期望 c=0.7071, s=-0.7071, r=1.4142
```

`r=0` 让每一次旋转都退化,数值必然发散。根因是**类型宽度**:

```fortran
use LA_CONSTANTS, only: wp=>dp        ! dlartg.f90:112
integer, parameter :: dp = kind(1.d0) ! la_constants.f90:89  ⇒ 8 字节
real(wp) :: c, f, g, r, s             ! dlartg.f90:122
```
```cpp
f2c_r4& f = *static_cast<f2c_r4*>(_p_f);   // 错:应是 f2c_r8
```

转译器没解析 `only: wp=>dp` 这种**重命名导入**,于是 `real(wp)` 落回默认单精度。
全语料只有 5 个文件用它,其中 3 个生成了错误的 `f2c_r4`:
`dlartg`(13 处)、`dlassq`(9 处)、`la_xisnan`(6 处)。`dlartg` 在
DSYEV→dsteqr→dlartg 这条链上,一错全倒。

### 缺陷 11:`namelist.h` 反向 include `common.h`,击穿 `#pragma once`

TEST 5(LAPACK)在**基线构建**挂,370 个单元:

```
error: redefinition of 'void f2c_strcpy(char*, size_t, const char*, size_t)'
  ... TESTING/EIG/dget54.cpp
```

`common.h` 包含 `namelist.h`,而 `namelist.h` 又 include 回 `common.h`。
这不是"多余",是**击穿 `#pragma once`**:同一个文件有**两种拼法**可达 ——

* 生成单元写 `#include "runtime/common.h"`,在 `-I <cpp_candidates>` 下经
  `cpp_candidates/runtime`(**符号链接**到 `src/runtime`)命中;
* 头文件自己写 `#include "common.h"`,经 `-I src` 命中。

同一文件两种拼法 ⇒ `#pragma once` 按路径去重失效 ⇒ `common.h` 进两次 ⇒ 全部重定义。
NASTRAN/MYSTRAN **看不到**,因为它们的布局不把 `runtime/` 放在 include root 下 ——
所以只有 TEST 5 能撞上。

同族的 7 个头(`fortran_string`/`write`/`io`/`unit_manager`/`common_manager`/
`stop`/`array_intrinsics`)**都不反向 include**;`namelist.h` 是唯一的例外,
而那正是 R93 里我改过的文件。

### 教训

1. **"修好一处"会暴露下一处,而它们可能毫无关系。** 落点缺陷、kind 重命名、
   include 环,三者机制完全不同,却串在同一次门禁里。TEST 4 的 509s 不是"差一点
   就好",是新缺陷第一次可见。
2. **对拍要看对地方。** 我的第一版归档对拍读了 stdout,而输出在 `fort.6` ——
   于是"0 次 ERROR"是假的。空输出/错文件都能造出假通过。
3. **同族里有一个异类,先查它。** `namelist.h` 是 8 个头里唯一反向 include 的;
   `dlartg` 是 5 个 `wp=>dp` 文件里唯一在关键链上的。异类本身就是判据。

## R94 — 协议忠实记录了"构建跑什么",但转换范围必须问"代码属于谁"

新机制把协议里的**每一个编译单元**都当成本体去转换。MYSTRAN 的协议有 3106 个单元,
而参考构建的产物划分早就写明了边界:

| 产物 | kind | 成员 | 来源 |
|---|---|---|---|
| `Binaries/lapack/lib/liblapack.a` 等 5 个 | archive | 全在 `submodules/` | 三方库 |
| `Binaries/mystran` | exe | 全在 `Source/` | 本体 |

两个集合**零交集**,三个语料都如此 —— 这就是用户描述的"lapack 编成库,mystran 直接链接"。
旧机制只转 1964 个(全 `Source/`),新机制转 3106 个,多出来的 572 个是 vendored
lapack 系(含 superlu/metis/GKlib),570 个是它们的 64 位生成源。

**症状**:TEST 4 DIFF(256)。LAPACK 的 `dp`(`la_constants.f90`,`kind(1.d0)`)
与 MYSTRAN 自己的 `dp`(`LSQ_MYSTRAN.f90`,`SELECTED_REAL_KIND(12,60)`)在一个
**按名字索引**的常量表里撞名,`real(wp)` 落成 `f2c_r4`,`dlartg` 返回 `r=0`。

### 修法:边界落在消费端,协议保持完整

协议**不能删** submodules —— 它是参考构建"会跑什么"的忠实记录,删掉会让
"从协议重建"这个自证失效(members 都是这些单元)。要收紧的是**转换集合**。

`build_plan.own_sources` 于是回答"这个单元是谁的代码",判据是**依赖链**而不是路径:

* LAPACK 的 3489 个 `*_64.f` 由 `GenerateSuffixedSource.cmake` 从
  **`benchmarks/lapack/BLAS/SRC|c|TESTING` 它自己的源**生成 ⇒ 是 LAPACK 的代码,
  进 `liblapack.a` 和 31 个 `_64` 测试 exe ⇒ **必须转**。
* MYSTRAN 的 570 个 `*_64.f` 由同一个 cmake 模块从 **`src_overlay/submodules/lapack`**
  生成 ⇒ 是那个被链接的库的代码 ⇒ **不转**。

同后缀、同目录形状、同为生成 —— 路径判据分不开,**只有输入能分开**,
而协议在 `generated_inputs[].depends` 里正好记着它。归属可传递,故按不动点算。

### R93-2 的老毛病又犯了一次

第一版判据我用了 `corpus_root` 前缀,而且**先量了一次 MYSTRAN 得到 0/3106 就以为
规则选错了对象** —— 其实是拼写没经 `overlay` 映射。改成 overlay 映射后三语料
"看着都对"(1964/1830/3305),于是我提交了。**用户追问一句"lapack 为什么要排除 64"
就打回来了**:3305 少了 3489 个 LAPACK 自己的单元。

这正是 R93-2 的同一个错误:**用"形状/位置"代替"它是谁"**。当时的教训写在
`ask-the-declaration-not-the-shape`,这次是它的镜像 —— 判据要用**语义归属**,
而语义归属在协议里一直有记录(`depends`),我却先用了路径。

### 教训

1. **"排除了什么"必须逐个语料问一遍"该不该排"。** 我给了 MYSTRAN 正确的答案,
   却顺手让 LAPACK 少转 3489 个文件 —— 只因为它长得像。一个规则在**所有**语料上
   "跑得通"不等于在**每个**语料上"是对的"。
2. **两处形态相同的东西,判据必须在第三个位置。** 两种 `_64` 在文件系统里不可分,
   判据在依赖图上。先找"哪个结构定义了这件事",再写比较。
3. **用户比我快。** "lapack 为什么要排除 64?它就是一个 .f 生成了两个 .f 最后进构建吧?"
   —— 一句话包含了正确答案。我的前缀规则连"它是本体生成的"这个基本事实都没验证。

## R94-1 — 范围本是 skill 的事实,我把它算在了消费端

R94 第一版把 `own_sources` 挂在 config 上:读 `corpus_root`,`overlay` 映射,再比路径。
**这是架构错误**,而且 skill 的契约早就写明了:

> You are producing one artifact: a **private protocol**. Everything downstream
> reads that file and nothing else about the project.

范围(哪些单元是语料自己的代码)是**关于项目的事实**,而"建立关于项目的事实"正是
skill 存在的理由。让消费端拿 config 再推一遍,等于一份事实两个推导方——MYSTRAN
两次被判错(第一次 0/3106,第二次误伤 LAPACK 3489)都出自这个结构。

### 判据:读工程自己的声明

skill 现在读到的是工程**自己的话**,分两级:

| 来源 | 语义 |
|---|---|
| `git config -f <checkout>/.gitmodules --get-regexp '^submodule\..*\.path$'` | 工程显式声明 vendor 的目录 |
| `<build>/CMakeCache.txt` 的 `<Name>_SOURCE_DIR` | 顶层构建实际拉进来的子项目(`CMAKE_HOME_DIRECTORY` 是工程自己) |

checkout 够得到,因为 skill **就是把它构建出来的那个流程**;构建树是兜底(树被单独
capture 时的同一答案)。

然后沿生成关系做**闭包**:由 vendored 单元生成的单元也属于那个库。

### 被实测否决的四个信号(全部试过,全部错)

1. **"编进归档 = 三方"** —— `liblapack.a` 的 4373 个成员**就是 LAPACK 自己的代码**。
   这条把一个"本身就是库"的语料整体判成外人。
2. **exe 成员 vs archive 成员** —— LAPACK 不相交,MYSTRAN **相交**(vendored
   SuperLU 的 host 代码 `c_fortran_dgssv.c` 两边都有)。
3. **对象输出路径 / include flags / 源码里的 `add_subdirectory`** —— MYSTRAN 把自己的
   `Source/` 和 vendored `submodules/` 编进**同一个** `CMakeFiles/mystran.dir/`,
   同一个 `-J` 模块目录。
4. **嵌套 `project()`** —— LAPACK 自己的 `INSTALL/` 也有一个。

四个都是"形状/位置"信号,而归属是**来源**问题。这正是 R93-2 与 R94 的同一个教训
的第三次出现:判据必须是"它是谁",而"它是谁"一直有权威记录。

### 关于 `64` 的说明(用户的判据,我验证了)

用户:"至于什么 64 不 64,只要它参与了构建就应该有,根本不需要特殊处理。"
实测成立:规则里**没有一处提到后缀**。`*_64` 只是普通单元,归属由**生成它的输入**
决定 —— MYSTRAN 的源自 `submodules/lapack`(走),LAPACK 的源自自己 `BLAS/SRC`(留)。
一个单元只要参与构建就是语料的一部分,除非工程声明它不是。

### 结果

| 语料 | 协议单元 | `own_roots` | 转换 |
|---|---|---|---|
| MYSTRAN | 3349 | `('src_overlay/Source',)` | **1964** |
| LAPACK | 6794 | `()` | **6794** |
| NASTRAN | 1830 | `()` | **1830** |

`own_roots` 为空 = **不缩小**(工程不 vendor 就不声明),不是"什么都不转"。
三个协议重生成后逐字对拍:唯一变化的字段就是 `own_roots`。

## R94-2 — 协议携带了范围,协议本身却不在仓库里

`own_roots` 现在是协议的一部分,而协议的缺席有明确后果:`resolve()` 硬报错
("this corpus has not been onboarded in this checkout")。三个协议文件
(`build_mystran|build_lapack|build_nastran/protocol_fortran.json`)目前
**未入库**——被 `.gitignore` 的 `build_*/*` 规则盖住——而 `src/build_plan.py`
的报错文案和 skill 的契约都写着它应当 "committed beside the corpus"。

现状能跑,是因为我本地有这些文件。**干净 checkout 上 TEST 3/4/5 会全部
在第一步失败**,而且失败信息会把原因指向语料("这个语料没被 onboard"),
而不是指向"协议没入库"这个真实原因。

这不是本次修复引入的(R94 之前协议同样是构建产物),但 R94 把**范围**这个
事实也放进了协议,于是"协议不入库"从"重抓一次"升级成"范围事实丢失":

| | 协议未入库时 |
|---|---|
| R94 之前 | 只有构建描述丢失,重抓即可 |
| R94 之后 | `own_roots` 一并丢失,重抓需要**再跑一次参照构建** |

待决(需用户定夺,我不擅自改 `.gitignore` 或提交 23MB 二进制大文件):
1. 把三个协议入库(总约 23MB,其中 LAPACK 12MB),并给 `.gitignore` 加例外;
2. 或让流程在缺失时自动重抓(需要参照构建树仍在);
3. 或把 `own_roots` 单独抽成一个小文件随语料提交,协议留作构建产物。

第 3 条最省:范围是个**小**事实(每语料一行),而协议是大的构建描述;
把两者放在同一个文件里,就注定要么提交 23MB,要么丢失范围。

## R95 — LAPACK 的自验证注册,新构建不生成

TEST 5 首次跑到基准阶段就失败,而**构建是绿的**(7045/7045 链接成功):

```
[OK] build OK — curr
benchmark FAIL — 0.022s (wall) (DIFF (unknown))
```

0.022s 说明根本没跑起来。两个独立原因,都指向同一处:

**其一,LAPACK 的三个 bench 钩子在删 builder 时丢了。** 已修(`99bdd72f`,
从 `c988d538^` 逐字迁回 benchmark 脚本)。它们从来不是 builder 代码——
`bench_hooks.py` 的契约就写着钩子住在语料的 benchmark 脚本里。

**其二(未修,是真正的大缺口):生成的构建没有 CTest 注册。**

```
$ python3 benchmark_lapack.py -x build_lapack/curr
no CTest registration in build_lapack/curr
```

LAPACK 的自验证靠**语料自己 CMakeLists** 里的 `add_test`:
`benchmarks/lapack/CMakeLists.txt` 的 `_collect_tests` 递归收集 215 个用例,
并把 `lapack_testing.py` 拷进构建目录。新机制用 `flat_cmake` 从协议**重新生成**
一份 CMakeLists,只有 `add_library`/`add_executable`,**不带任何测试注册**。

旧机制没这个问题:它原地构建(改编语料自己的 CMakeLists),`enable_testing()`
和 `add_test` 都在。

规模:需要在协议里表达"测试注册",或让生成器保留语料的测试片段。两条路都要
新增协议字段,属于**新机制尚未覆盖的一块**,不是本次范围修复引入的
(`flat_cmake` 与协议机制同日引入:fe6ce13e)。

验收影响:TEST 5 无法通过,直到这块补上。TEST 1–4 已全绿,且 TEST 4
(MYSTRAN,本次修复的主战场)从 `DIFF(256)` 变为 PASS。

### R95-1 — 补上:协议现在也携带测试注册

实现为协议的两个新段,都由 skill 用**构建系统自己的接口**捕获:

| 段 | 内容 | 来源 |
|---|---|---|
| `tests` | 215 条注册(name/command/working_directory/depends) | `ctest --show-only=json-v1` |
| `support_files` | 9 个文件的内容,101 KB | 各测试命令**读取**的路径 |

`support_files` 以**内容**携带而非命令,因为**没有命令可重放**:`lapack_testing.py`
是项目 CMake `file(COPY)` 进去的,八个 `*_64.in` 是项目 CMake 用 `string(REPLACE)`
从语料自己的 `.in` 派生的——两者都在 **configure 期**完成,不是构建边。在这里
重写那个 `string(REPLACE)` 就是复刻 CMake,且会与项目自己的实现悄悄漂移。

捕获时按语义区分(这是关键,否则会把 266 个路径全抄进来):

* `-DOUTPUT=` **丢弃** —— 它是测试的**结果**,不是输入。把它写出来等于
  交给套件一次"它没跑过"的运行,那正是假通过的形状。
* 树下的**可执行文件**丢弃 —— 构建产物,和别的产物一样被构建。
* 其余是文件的一律保留。

实测:215 条注册命名了 266 个 `${TREE}` 路径,其中 **196 个是 `.out`、62 个是
可执行文件**,真正需要的是 **9 个**。

### R95-2 — 同一个 bug 的第二面:`merge_variants` 丢字段

`merge_variants` 只传了 4 个字段(`compilation`/`products`/`generated_inputs`/
`comment`),`own_roots` 和 `tests` **都被丢掉**——而 `flat_cmake` 消费的正是
**合并后**的协议。

这意味着 **R94 的 `own_roots` 修复在真实构建路径上一直是失效的**,只是我的探针
走的是未合并协议,把这个事实掩盖了。同一个函数的同一个缺陷,同时废掉了范围修复
和测试注册,而两次失败都不指向它。

> 判据:一个字段被合并函数丢掉,不是"在别处处理了",而是**对所有消费者都不存在**。

### 实证(不靠阅读代码)

```
configure rc = 0
  BLAS/TESTING/cblat2_64.in: 1549 B      ← configure 期写出
  lapack_testing.py: 91357 B
ctest -N → Total Tests: 215             ← 与参考构建的 215 一致
```

顺带抓到一个**只有跑起来才会暴露**的 bug:`.in` 内容里的 `]]` 会终止 CMake 的
`[[...]]` 括号参数,报的是**解析错误、指向括号而非文件**。改成按需增加 `=` 层数。

### R94-3 — 已闭合:协议入库(压缩 0.71 MB)

R94-2 记的缺口已修(`c91ef487`)。`Protocol.save` 从写下那天就说 "worth
committing gzipped",而流程一直从被 gitignore 的 `build_*/` 读未压缩原文件
——**两样都没有**。

实测压缩比支持这个判断:

| 语料 | 原始 | 压缩 | 比例 |
|---|---|---|---|
| MYSTRAN | 10.8 MB | 0.27 MB | 2.5% |
| LAPACK | 12.7 MB | 0.40 MB | 3.1% |
| NASTRAN | 1.0 MB | 0.04 MB | 4.0% |
| **合计** | 24.5 MB | **0.71 MB** | |

做法:三个 `protocol_fortran.json.gz` 入库,`.gitignore` 加否定规则,
`resolve` 在缺失时展开到原位——**其他读者的路径一字不变**,所以这是存储决定
而非格式决定。

NASTRAN 需要三行:`build_nastran*/` 忽略的是**目录本身**,而被忽略目录内的
文件无法被后续规则重新纳入,所以否定必须先重新打开目录。`build_*/*` 那条
覆盖 MYSTRAN/LAPACK(它们的树没有被整体忽略)。

**验证方式**:删掉展开的 `.json` 再跑流程,三个语料全部恢复且事实完好 ——
MYSTRAN 1964 单元、LAPACK 6794 带 215 注册与 9 支撑文件、NASTRAN 1830。

这条缺口的性质值得记下:它**不影响本机门禁**(我在本地有这些文件,门禁
全绿),却会让**任何别人的 checkout 首步失败**——而失败信息把原因指向
"这个语料没被 onboard",而不是"协议没入库"。R94 把范围放进协议之后,
代价从"重抓一次"升级成"范围事实丢失"。
