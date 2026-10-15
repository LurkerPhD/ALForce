# 测试系统 — tests/ 布局 · CMake · test.py · diff · perf · unit

> **一句话**：测试只有一个权威工具 —— `scripts_v2/test.py`。
> 它驱动 CMake/CTest 构建、`f2c_diff.py` 判 diff、pytest 跑 unit，
> 并把每个测试×配置的通过状态写进 `todo_v2.yml`。
> **永远不要自己写批量转换/编译/diff 脚本**（`AGENTS.md` "🛠 Script Reference — DO NOT REIMPLEMENT"）。
> 手工编译运行只允许作为**中间诊断**，不得作为回归门禁。

本文以**代码为准**（每条断言附 `相对路径:行号`）。注释/docstring 可用来定位，
但只靠注释支撑的结论会显式标注「**注释云云，代码未证实**」。

---

## 1. `tests/` 目录总览

`tests/` 下每个子目录都是一种**测试种类（kind）**，由磁盘上的文件/目录形状定义，
CMake 与 `runner.py` 各自从磁盘 glob 发现（无手工清单，两侧不会漂移）。

| 目录 | 放什么 | 命名/入口约定 | 数量（本机实测） |
|---|---|---|---|
| `tests/e2e_single/` | 单文件 Fortran 端到端用例 | `*.f/.f90/...`；`gap_*.f` 是缺陷回归 | 1092 `.f` + 225 `.f90` + 2 `.F90`（共 1322 文件）；`gap_*` 前缀 517 个 |
| `tests/e2e_multi/` | 多文件端到端用例 | 每个子目录名=测试名，需 `CMakeLists.txt`，可选 `f2c_convert.txt` | 276 个子目录（275 有 `CMakeLists.txt`，249 有 `f2c_convert.txt`） |
| `tests/codegen_check/` | 只查生成码（无 Fortran 可执行） | `CODEGEN_CHECK` + `CHECK:` 注释断言 | 37 个（24 `.f` + 13 `.f90`） |
| `tests/codegen_check_multi/` | 多文件只查生成码 | 子目录名=测试名，需 `f2c_check.txt` | 6 个子目录 |
| `tests/runtime/` | C++ 运行期头文件探针 | 每个 `*.cpp` 一个 ctest，退出码即判词 | 31 个 `.cpp` + `check.h` |
| `tests/e2e_gen/` | 生成式端到端用例 | 子目录需同时有 `gen.py` + `check.py` | 1 个（`fmtmatrix/`） |
| `tests/unit/` | pytest 单元测试 | `test_*.py` | 140 个（其中 `test_gap_*` 12 个） |
| `tests/perf/` | 性能最小复现 | `perf_*.f` | 18 个 `.f` + `repro_code_alignment/` |
| `tests/cache/` | Fortran 参考输出（`0_fingerprints.yaml` 是旧 runner 的指纹表，flow 不再读写） | `<name>_<fc>_i{4,8}.txt` | 6112 `.txt` + 旧 `0_fingerprints.yaml` |

配套：

| 路径 | 作用 |
|---|---|
| `tests/CMakeLists.txt` | 顶层 CMake：声明各类测试的 glob 与注册 |
| `tests/cmake/alforce_test.cmake` | 所有 `alforce_add_*` 函数实现（43 KB） |
| `tests/cmake/f2c_compare.py` | **无任何引用**的遗留比较器（见 §14） |
| `tests/blacklist.json` | 已知失败清单，**只读，用户独控**（见 §13） |
| `tests/file_names_and_expected_cout` | 遗留扁平夹具清单（**无代码引用**，见 §14） |
| `tests/include/`、`tests/include_test.inc` | `#include`/`INCLUDE` 类 Fortran 夹具 |
| `tests/input_file_sample/input.txt` | 被复制进每个测试运行目录的输入样本 |
| `ALCorpora/alcorpora/verify/compare.py` | diff 的**权威算法**（`normalize`/`numclose`/`lockstep`） |

---

## 2. CMake 测试机制

### 2.1 顶层 `tests/CMakeLists.txt`

- `project(alforce_tests LANGUAGES C CXX Fortran)`（`:27`），C++17 / C11（`:29-32`），PIC 开（`:33`）。
- `include(cmake/alforce_test.cmake)` + `alforce_setup()`（`:54-55`）。
- 把 `tests/input_file_sample/` 复制进构建根（`:59`），供运行期 `open('input.txt')` 的用例。
- `enable_testing()`（`:61`）。

### 2.2 每个测试产生的 **3 个 target**

对 `alforce_add_single`（`tests/cmake/alforce_test.cmake:307-494`）的一个 `NAME`：

| target | 构建什么 | 关键点 |
|---|---|---|
| `f2c_<name>_<FC>` | Fortran 参考可执行 | `add_executable` + `RUNTIME_OUTPUT_DIRECTORY ${GEN_DIR}`（`:385`、`:413-415`）；可执行落在 `gen/<name>/` |
| `f2c_<name>_convert` | 管线 Fortran→C++，产出 `.cpp`+`.h` | `add_custom_command(OUTPUT ...)`（`:426-439`）依赖源 + `F2C_PIPELINE_DEPS` + `F2C_RUNTIME_HDRS` |
| `f2c_<name>_cpp` | C++ 可执行 | `add_executable`（`:448`），`GENERATED TRUE`（`:451`），`add_dependencies(_cpp _convert)`（`:460`） |

`GEN_DIR = ${CMAKE_BINARY_DIR}/gen/<NAME>`（`:311`），`WORK_DIR = .../work/<NAME>`（`:312`）。
三个聚合 target：`all_fortran` / `all_convert` / `all_cpp`（`:195-203`），各自把用例挂上去
（`:416`、`:441`、`:461`），供 `cmake --build ... --target all_cpp` 批量构建。

### 2.3 CTest 如何跑与判 diff

对每个 e2e 用例注册一个 ctest（`alforce_test.cmake:485-493`）：

```
add_test(NAME "<name>" COMMAND <python> scripts_v2/util/f2c_diff.py
         --name <name> --fc <FC> --build-dir <bindir> [--int8])
set_tests_properties(<name> PROPERTIES TIMEOUT 120
                     WORKING_DIRECTORY "${CMAKE_BINARY_DIR}/run/<name>")
```

- **每个测试有自己的运行目录** `run/<name>`（`:471-472`）：短夹具名（`gap_tmp.txt` 等）
  被多个用例共用，并行跑会互相覆盖（注释 `:463-470` 记载这曾造成假 DIFF）。
- `input_file_sample/` 也复制进每个运行目录（`:477-480`）。

### 2.4 编译 flag（tests 侧）

| flag | 位置 | 为什么 |
|---|---|---|
| `-fno-strict-aliasing` | `tests/CMakeLists.txt:37` | `void*` ABI 本质是 type-punning，严格别名会破坏它 |
| `-fno-tree-loop-distribute-patterns` | `tests/CMakeLists.txt:48` | g++ 会把运行期长度的清零循环变成 memset，e2e C++ 码要与 NASTRAN release 一致 |
| `-Wno-narrowing -Wno-stringop-overflow` | `tests/CMakeLists.txt:52` | 生成码故意越界（EQUIVALENCE/COMMON 叠加）与 i8→int extent 收缩，属噪声 |
| `-fwrapv` | **不设**（见注释 `tests/CMakeLists.txt:38-45`） | 算术 IF 用 `f2c::arith_if_neg/zero` 在无符号域算差，无需 translate-wide flag |
| `-falign-functions=64` | **tests 侧不设** | 只出现在语料 config（`f2c_lapack.json:10`、`f2c_mystran.json:10`）与 `tests/perf/repro_code_alignment/run.sh:24`；**e2e 测试构建不使用它** |

Fortran 侧 flag 由 `alforce_setup()` 组装（`alforce_test.cmake:55-97`）：

- gfortran 基座（`:56`）：`-std=legacy -fcray-pointer -fallow-argument-mismatch
  -fallow-invalid-boz -fdec -finit-character=32 -finit-local-zero -fPIE -w`
- ifort 基座（`:68`）：`-zero -fpscomp:general -assume:byterecl -w -fPIE`
- 8 字节宽度追加项见 §5。

### 2.5 增量与依赖

- `F2C_RUNTIME_HDRS` = `src/runtime/*.h`（`alforce_test.cmake:213-214`），
  `F2C_PIPELINE_DEPS` = `scripts_v2/run_pipeline.py` + `scripts_v2/*.py` + `src/*.py`
  （`:223-226`），两者都 `GLOB_RECURSE ... CONFIGURE_DEPENDS`：**任何** src/、scripts_v2/ 改动
  都会触发重新转换；没有 CONFIGURE_DEPENDS 时删文件会在 ninja 里变成
  "missing and no known rule to make it"（注释 `:205-212`）。
- convert 命令还会删掉管线产出的 `runtime/` bundle、`f2c_report.json`、
  `success_manifest.json` 与源 symlink（`:434-437`），使 `gen/` 只留构建目标。

---

## 3. 各测试种类的注册规则

### 3.1 `e2e_single`（单文件）

`tests/CMakeLists.txt:67-75` 用一个大 GLOB 覆盖 14 种扩展名
（`.f .for .f77 .f90 .f95 .f03 .f08 .F .FOR .F77 .F90 .F95 .F03 .F08`），
`:77-84` 逐个 `NAME_WE` 去重（`_SEEN_${NAME}`）后调 `alforce_add_single`。

- **`gap_` 只是名字前缀，构建上无特殊含义**：GLOB 按扩展名，不按前缀（`tests/CMakeLists.txt:67-75`）。

### 3.2 `codegen_check`（只查生成码）

`tests/CMakeLists.txt:90-100` glob `codegen_check/*.f` 与 `*.f90`，同样去重后调 `alforce_add_single`。
`alforce_add_single` 检测源里的 `CODEGEN_CHECK` marker（`alforce_test.cmake:322`），
走**只转换+结构化 CHECK、无 Fortran exe、无 C++ exe** 的分支（`:323-379`），
注册的 ctest 调用 `scripts_v2/util/f2c_check.py`（`:370-375`）。断言语法见 §7。

### 3.3 `codegen_check_multi`（多文件只查生成码）

- 在 `tests/CMakeLists.txt:107-114` glob 子目录，调 `alforce_add_multifile_check`。
- 该函数读 `f2c_check.txt`（`alforce_test.cmake:807`），用
  `REGEX "^[A-Za-z0-9_./-]+$"` 过滤（`:816`，比 `^[^#].+` 更严——后者会让注释里的 `**`
  被当成路径，ninja 报缺依赖，注释 `:813-815`），**一次管线命令处理全部源**（`:834`），
  产出 `gen/<NAME>/.done`（`:836-842`）。
- ctest = `f2c_check.py --name <NAME> --multi --src <每个源> ...`（`:847-857`）。
- 与 `codegen_check` 的区别：源**保持分离**——它们之间的**交互**就是被测对象
  （同名 unit / 同名 COMMON / 模块与使用者），断言用 `--multi` 匹配**全部** `.cpp/.h`（`f2c_check.py:128-134`）。

### 3.4 `runtime`（C++ 头探针）

- `tests/CMakeLists.txt:131-140` glob `runtime/*.cpp`（`CONFIGURE_DEPENDS`），调 `alforce_add_runtime`。
- `alforce_add_runtime`（`alforce_test.cmake:768-786`）：**无 Fortran、无转换、无参考**，
  编译并 `add_test(NAME <name> COMMAND "$<TARGET_FILE:f2c_<name>_cpp>")`（`:782`），
  **退出码即判词**。
- 断言用 `tests/runtime/check.h` 的 `CHECK`/`CHECK_EQ`（`check.h:88`、`:90`），
  `main` 返回 `rt_check::done()`（`check.h:79-84`，仅当无失败且至少跑过一个检查才返回 0）。
  不用 `<cassert>`：套件带优化构建，`assert()` 在 NDEBUG 下会被编译掉——**会消失的检查等于 PASS**（注释 `alforce_test.cmake:758-762`）。

### 3.5 `e2e_gen`（生成式）

- `tests/CMakeLists.txt:154-170` glob `e2e_gen/*`，仅当目录**同时**有 `gen.py` 与 `check.py` 才注册，调 `alforce_add_generated`。
- `alforce_add_generated`（`alforce_test.cmake:651-743`）：`gen.py -o <GEN_DIR>/<NAME>.f90` 生成夹具（`:664-671`），
  再走 Fortran 参考 → 转换 → C++ 三步，最后由 `check.py` 逐 cell 评判（`:733-741`，`TIMEOUT 900`）。
- 生成夹具的 C++ 目标**强制 `-O0`**（`:724`）：最大单元 2.3 MB，`cc1plus` 在 `-O2/-O3` 下超 2 GB（注释 `:706-723` 有实测）。普通 e2e 仍是 `-O3`。

---

## 4. 多文件测试接线

### 4.1 目录约定

`tests/e2e_multi/<name>/` 至少要有：

| 文件 | 必需 | 作用 |
|---|---|---|
| `CMakeLists.txt` | 是 | 子目录构建脚本，`include(../../cmake/alforce_test.cmake)` |
| `*.f` / `*.f90` | 是 | 源 |
| `f2c_convert.txt` | 否 | 逐行列**要转换的源文件名**（`#` 注释）；不在列里的源保持 Fortran |

发现：`tests/CMakeLists.txt:174-183` glob `e2e_multi/*`，对含 `CMakeLists.txt` 的目录
`add_subdirectory("${D}" "cmake/${DIRNAME}")`（把 CMake 脚手架重定向到 `cmake/<name>/`，保持构建根干净）。

### 4.2 转换接线（以 `tests/e2e_multi/gap_a42k8/` 为例）

子目录 `CMakeLists.txt` 自建 3 组动作：

1. **读 `f2c_convert.txt`** 分流源（`gap_a42k8/CMakeLists.txt:18-34`）：在列 → `CPP_SRCS`，否则 → `NATIVE_SRCS`。
2. **Fortran 参考**：`add_executable(f2c_gap_a42k8_${FC_COMPILER} ${FORT_SRCS})`（`:44`，全部源）。
3. **转换**：`alforce_add_convert(gap_a42k8 bug.f a42a8.f)`（`:50`）——只对列入的源跑管线。
   `alforce_add_convert`（`alforce_test.cmake:496-576`）读 `f2c_convert.txt`（`:501-503`）并按 basename
   过滤 `ARGN`（`:505-511`）；无该文件时**转换全部** `ARGN`（`:512-517`）。
4. **C++ 可执行**：`add_executable(f2c_gap_a42k8_cpp driver.f ${GENERATED_CPP})`（`:74`），
   `LINKER_LANGUAGE Fortran`（`:77`，因为 `driver.f` 仍是 Fortran），
   `target_link_libraries(... m stdc++ ${F2C_BLAS_LINK_FLAGS})`（`:82`）。
5. **CTest**：`add_test(NAME "gap_a42k8" COMMAND <python> f2c_diff.py ...)`（`:93-100`）。

未列入 `f2c_convert.txt` 的源由 `alforce_add_fallback`（`alforce_test.cmake:579-614`）
以原生 Fortran 链接进 C++ 可执行（读表 `:587-590`，`if(_idx EQUAL -1)` 反选 `:594`，
`target_sources(f2c_<NAME>_cpp ...)` `:607`）——即"混合构建"。

---

## 5. 四种配置：ifort/gfortran × i4/i8

### 5.1 配置的来源

- `runner.CONFIGS = [('gfortran',False),('gfortran',True),('ifort',False),('ifort',True)]`
  （`scripts_v2/edd/runner.py:123-124`）。
- **但 `CONFIGS` 不被 `run_all` 使用**：`run_all` 自己构造（`runner.py:1546-1550`）：
  ```
  int8_modes = [False, True] if int8 is None else ([True] if int8 == 8 else [False])
  fc_list    = ['ifort','gfortran'] if fc is None else [fc]
  configs    = [(f, i8) for i8 in int8_modes for f in fc_list]
  ```
  默认展开顺序为 **ifort-i4, ifort-i8, gfortran-i4, gfortran-i8**。
  `CONFIGS` 仍作为契约被测试使用（`scripts_v2/tests/test_incremental_todo_flow.py:23`）。
- 配置标签 `RunResult.config = f"{'i8' if int8 else 'i4'}_{fc}"`（`runner.py:136-138`），如 `i4_gfortran`。

### 5.2 flag 映射

`run_config` 把配置翻译成 CMake 变量（`runner.py:573-591`）：

| CMake 变量 | 何时 | 效果 |
|---|---|---|
| `-DFC_COMPILER=<short>` / `-DCMAKE_Fortran_COMPILER` / `-DCMAKE_CXX_COMPILER` | 总是（`:575-577`） | 选编译器 |
| `-DINT8=ON\|OFF` | 总是（`:578`） | gfortran 追加 `-fdefault-integer-8`（`alforce_test.cmake:59`）；ifort 追加 `-i8`（`:72`） |
| `-DREAL8=ON` | **仅 int8 时**（`:584`） | gfortran `-fdefault-real-8`（`:62`）；ifort `-r8`（`:75`） |
| `-DGFORTRAN_DP8=ON` | **仅 int8 时**（`:591`） | gfortran 再加 `-fdefault-double-8`（`:64`），把 DOUBLE PRECISION 留在 8 字节 |
| `-DCMAKE_SUPPRESS_REGENERATION=ON` | 总是（`:582`） | 禁 CMake 自动 reconfigure |

**要点**：`-i 8` 打开的是**整个 8 字节配置**——同时置 `INT8`、`REAL8`、`GFORTRAN_DP8`，
不只是整数宽度。`-DREAL8`/`-DGFORTRAN_DP8` 的注释（`alforce_test.cmake:26-29`）说明
gfortran `-r8` 会把 DOUBLE PRECISION 提升成 16 字节 binary128（C++ 无对应物），
故用 `-fdefault-double-8` 抵消，使其与 ifort `-r8` 及 `f2c_r8 = double` ABI 一致。

### 5.3 CLI 侧

| flag | 语义 | 默认 |
|---|---|---|
| `--fc {gfortran,ifort}` | 选 Fortran 编译器 | `None` = 两个都跑 |
| `-i {4,8}` | 整数宽度（8 亦带 REAL8/DP8） | `None` = 两个都跑 |

`test.py:291-292` 声明；透传 `run_all(..., fc=args.fc, int8=args.i, ...)`（`test.py:194-196`）。

---

## 6. Fortran 输出缓存 `tests/cache/`

### 6.1 命名与语义

- 路径：`tests/cache/<name>_<fc>_i{4,8}.txt`。
  构造点在 `scripts_v2/util/f2c_diff.py:206-215`（`f"{name}_{fc}{int8_suffix}.txt"`，
  `int8_suffix = "_i8" if args.int8 else "_i4"`，`:284`）；
  runner 侧同样的构造在 `runner.py:418-419`。
- `mode` 指**整数宽度** `i4`/`i8`，**不是** build type / 优化级别。
- **只在 diff PASS 时写**（`f2c_diff.py:343-353`）：因此缓存文件永远是**已验证的 Fortran 参考**；
  失败路径（`:354-377`）从不写。缓存目录可能被整体删除，写前 `makedirs(..., exist_ok=True)`（`:349`）。
- **缓存是快路径，不是权威**（`f2c_diff.py:328-341`）：命中但比对不符时，**重跑**参考可执行再比；
  一致则以新参考为准并改写缓存。
- **投毒防护**：`_BAD_CACHE_PATTERNS`（`f2c_diff.py:220-227`：`Cannot open file`、`Fortran runtime error`、
  `forrtl:`、`severe (`、`Error termination`、`file not found`）命中即视为**不存在**，强制重跑
  （`f2c_diff.py:296-297`）。同一常量在 runner 侧也有一份（`runner.py:109-116`）。

### 6.2 失效与清理

- runner 决定**跳过 Fortran 构建**前会查缓存：`_fortran_cache()`（`runner.py:1375-1400`）
  要求文件存在**且** `mtime >= 源 mtime 最大值`（`:1389-1392`），并拒绝投毒内容（`:1393-1398`）。
- diff 前清理：`_prune_stale_fortran_cache()`（`runner.py:1430-1460`）删除过期或坏内容缓存，
  在 `runner.py:924-925` 调用。

### 6.3 git 管理

`tests/cache/` 被 `.gitignore:78` 忽略，且 `git ls-files tests/cache` 返回 0 ——
**它是生成的运行期 scratch，不是提交产物**。
`0_fingerprints.yaml` 同目录，是**旧 runner** 留下的指纹表；flow 不再产出或读取它（见 §7）。

---

## 7. 真值链：`test.py run` 的双线判定

> 下面这张图画出一次 `test.py run` 内部的双线判定。
> **可编辑源** [`../assets/test-verification.drawio`](../assets/test-verification.drawio)，
> **Markdown 渲染版** [`../assets/test-verification.svg`](../assets/test-verification.svg)（由 `assets/drawio_render.py` 生成）。

![测试真值链：test.py run 的 C++ 线 / Fortran 线双线判定](../assets/test-verification.svg)

**同一张图的 ASCII 结构**（便于 grep / 逐格对照；节点名与 drawio 一致）：

```
test.py run → CMake确定Targets
   ├─ C++ 线 ────────────────────────────────────────────────────────
   │   cmake缓存 ─命中──▶ cpp版代码            (跳过 f2c)
   │   cmake缓存 ─未命中─▶ f2c ─成功─▶ cpp版代码
   │                        └─失败─▶ F2C_FAIL
   │   cpp版代码 ─▶ 指纹比对
   │         ├─命中─▶ 与上次成功指纹一致 ⇒ 直接 PASS      ← 短路掉 构建/运行/对比
   │         └─未命中─▶ 构建cpp程序 ─成功─▶ cpp版bin ─运行─▶ cpp版运行结果
   │                        └─失败─▶ CPP_FAIL          └─运行失败─▶ CPP_FAIL
   ├─ Fortran 线 ────────────────────────────────────────────────────
   │   cmake缓存 ─命中──▶ fortran版运行结果          (跳过 构建+运行)
   │   cmake缓存 ─未命中─▶ 构建fortran程序 ─成功─▶ fortran版bin ─运行─▶ fortran版运行结果
   │                        └─失败─▶ FORTRAN_FAIL        └─运行失败─▶ FORTRAN_FAIL
   │                                (最小案例非法,不入库)
   └─ 对比 ◀─ cpp版运行结果 + fortran版运行结果
         ├─match──▶ 与fortran版一致 ⇒ PASS ─▶ 指纹比对(update)
         └─mismatch─▶ DIFF
```

**两条线现在同属一个依赖图**（旧版是两套过时机制，见下方“替代”说明）：

| 线 | 上游过时判定 | 判定者 |
| --- | --- | --- |
| **整条链** | 每个节点的 mtime + 生成它的命令行 | **CMake/Ninja 自身**——一个图 |
| **内容感知的写盘** | `convert.py` 只在字节不同才落盘 | 保住 `.cpp` 的 mtime ⇒ 下游被剪枝 |

旧版 C++ 线在 `cpp版代码` 之后另有一套**指纹比对**（`tests/cache/0_fingerprints.yaml`），
因为转换命令带 `--force` 会无条件重写 `.cpp`，Ninja 只认 mtime 于是必重建下游。
现在这一步的职责**下移到了写盘处**：`scripts_v2/flow/convert.py` 先跑转译器到 scratch，
再 `read_bytes()` 比对，**字节相同就不写**——`gen/<t>/<t>.cpp` 的 mtime 因此保持不变，
Ninja 自然剪掉编译与对比。于是不再需要指纹表：**内容感知的写盘让 mtime 重新成为内容的代理**。

README 视图中的“指纹比对”节点在实现里对应 `convert.py` 的 **逐字节比对后再落盘**
（`read_bytes() != f.read_bytes()` 才 `copy2`）；
`cmake缓存`/`CMake确定Targets` 两个节点合并成了**一张图**（`scripts_v2/flow/CMakeLists.txt`）。

**关键读法**：

1. **verdict 是构建产物**：每个测试的结果落在 `gen/<t>/verdict.txt`，由构建过程本身写出
   （e2e 走 `verify.py` 的 diff，check/probe/unit 走 `make_verdict.py`）。重跑时 Ninja 直接跳过，
   driver 只读文件——**没有任何东西被重新判定**。这是"重复触发不重跑"的根据。
2. **Fortran 线是 golden**：`gen/<t>/ref.txt` 由参考可执行产出；`对比` 是权威比较
   （`f2c_diff.py` / `alcorpora.verify.compare`）。参考**有界**运行（同 C++ 线 60s），
   结果记在 `gen/<t>/ref_status.txt`：参考自己超时就**不写 ref.txt**（空/截断的 golden 会让
   所有 C++ 对比失真），该测试判 `TIMEOUT`——否则参考挂着会把 golden 这条**构建期**命令
   永久卡住（ctest 的 `TIMEOUT` 到不了构建期命令）。
3. **各阶段独立终态**：driver 从 Ninja 的 `FAILED:` 行把失败归到
   `CONVERT_FAIL` / `CPP_BUILD_FAIL` / `FORTRAN_BUILD_FAIL`，其余非 PASS 归 `DIFF`。
4. **内容决定身份**：一个测试是否需要重做，取决于它的输入（Fortran 源、`src/`、runtime 头）
   是否变化——由 Ninja 的图回答，不由一张结果表回答。

> **与代码的对应**：driver 见 `scripts_v2/flow/run.py`（`runner.run_all`
> 按 kind 分派：unit 走进程内 pytest、其余交给本流程；`test.py` 无感替换）；图见
> `scripts_v2/flow/CMakeLists.txt`；全部决策（配置/转换/引用构建/判定产物/
> 逐目录扫描）在 `scripts_v2/flow/flow_cmake.cmake`，它同时被 flow 顶层和
> `tests/cmake/alforce_test.cmake`（e2e_multi 目录与独立工程所 include）包含，
> 于是流程与独立工程共用同一份实现。

---

## 8. DIFF 判定：`f2c_diff.py` 与权威比较算法

### 8.1 调用契约

`scripts_v2/util/f2c_diff.py` 由 CTest 按路径调用（不是 import）：

```
--name <name> [--fc gfortran|ifort] [--build-dir DIR] [--int8] [--expect-exit N]
```

**退出码**：匹配 → `sys.exit(0)`（`f2c_diff.py:353`），不匹配 → `sys.exit(1)`（`:377`）；
Fortran/C++ 可执行缺失或运行期错也 `exit(1)`（`:306`、`:313-319`、`:323-324`）。

### 8.2 运行的退出状态契约（`:103-164` `run_exe`）

- 每个测试**声明它断言的退出码**：源里写 `! F2C_EXPECT_EXIT 41`（注释 marker），
  由 `read_expected_exit()`（`:238-264`）读入；无 marker 默认 0（干净退出）。
- **崩溃永远是失败**：信号杀死时 Python 返回**负**码（SIGSEGV→-11），永远不等于非负的期望值，
  两次崩溃不可能相等（`:140-144`，注释 `:113-118`）。
- 有声明期望时比较的是 **ZERO / NON-ZERO**：`p.returncode == 0` 判负（`:155`），
  因为运行期错误的退出码是**运行库**属性（同一 EOF 场景 gfortran 判 2、ifort 判 24），
  钉死一个字面值会让参考构建自己失败（注释 `:145-154`）。
- **stderr 不参与比对**：它是编译器/运行库的诊断，不是程序产出（注释 `:120-125`）。

### 8.3 比较算法（权威在 `ALCorpora/alcorpora/verify/compare.py`）

`f2c_diff.py:188-200` 的 wrapper 调 `normalize` / `lockstep`（`:185` 从 `alcorpora.verify.compare` 导入）：

- `normalize(text, drop, keep, mask)`（`compare.py:47-95`）：
  - 每行 `rstrip()`（`:85`）；空行丢弃（`:88-89`）；
  - `drop` 正则命中的行**不比较**（`:90-91`）；`keep` 非空时只比较命中者（`:92-93`）；
  - 行内空白**折叠为一个空格但不 strip 前导空白**（`:94`；注释 `:74-78` 说明前导空白保留是有意的）。
  - `f2c_diff.py` 用 `drop=()`（`:190`、`:199`），即 e2e diff **不做 drop/keep/mask 过滤**。
- `lockstep(gen, base, ..., rtol=0.05, max_diffs=20)`（`compare.py:134-165`）：
  逐行；长度不等的一侧补字面量 `'(missing)'`（`:154-157`）；
  行不同时用 `numclose` 判是否"数值上等价"（`:158`）；`max_diffs` 截断并追加 `(N more lines)`（`:160-164`）。
- `numclose(gen_line, base_line, rtol, atol=0.5)`（`compare.py:98-131`）三步语义：
  1. **字节相等** → 通过（唯一能让非数值行通过的路径，`:115-116`）；
  2. 两侧数字个数相同（否则视为 shape 不同，`:119-121`），逐对：绝对差 `<= atol` 或相对差 `<= rtol`（`:123-130`）；
  3. 把两侧**所有数字遮蔽为 `#` 后仍需文本相等**（`:131`），保证非数值部分不同仍判失败。
  - 数字正则**只认 `E` 指数，不认 `D`**（`compare.py:37`；注释 `:26-28` 说明接受 `D` 会改变"一行里有多少个数字"的判断，从而影响长度检查）。
- `f2c_diff.py` 用 `rtol=0.05`（`:193`），`atol` 取默认 `0.5`。

### 8.4 失败产物与显示

不匹配时：`save_diff()`（`f2c_diff.py:64-101`）把并排 diff 写入
`gen/<name>/<name>_diff.txt` 并复制两侧可执行到 `gen/<name>/`；同时向 stdout 打前 10 行
（`:360-373`）。返回 `FAIL: <name>`。

### 8.5 `tests/file_names_and_expected_cout`

一个 1628 行的扁平文本，形如**源文件名一行 + 若干 `|期望输出行|`**（`head` 实测：
`add_reals.f` 后跟 `|x"zi\'l|` 等）。**在整仓 grep 该文件名只有它自身**——
**无任何代码引用**（`f2c_compare.py` 也不读它）。**注释云云，代码未证实**其用途；
按现状它是遗留夹具，判定不经过它。**不要**据此文件推断 diff 逻辑。

---

## 9. `f2c_check.py` — `CODEGEN_CHECK` 的结构化断言

`scripts_v2/util/f2c_check.py`（157 行），由 ctest 调用：

- 断言写在源注释里：`C CHECK: HAS <子串>` / `C CHECK: NOT <子串>`；
  `CHECK` 也可出现于任意位置（正则 `CHECK(?:\[..\])?:\s*((?:NOT|HAS)\s+)?(.+)`，`:99`）。
- **配置限定**：`CHECK[I8]` / `CHECK[I4]` / `CHECK[GFORTRAN]` / `CHECK[IFORT]`
  （`KNOWN_QUALS` `:51`；`_applies` `:54-64`）。
  **未知限定符是 ERROR 而非忽略**（`:105-110`）——静默忽略会把为一个配置写的断言套到所有配置上。
  全部断言都只属于其它配置时，判为"**空通过**"并打印 `CHECK PASS (0 of N ...)`（`:118-124`），
  这与"文件里一个断言都没有"的 FAIL（`:115-117`）不同。
- 匹配对象：单文件取 `gen/<name>/<name>.cpp` 与 `.h`（`:136-139`）；
  `--multi` 取 `gen/<name>/**/*.cpp` 与 `*.h` **全部拼接**（`:128-134`）。
- 退出码：任一断言失败返回 1，否则 0（`:150-153`）。

`check_pass_metadata.py`（§14）与它同级但**职责不同**：前者静态扫描 `src/passes/*.py` 的
`produces` 声明，后者检查**生成码文本**。

---

## 10. `scripts_v2/test.py` — 唯一的测试入口

### 10.1 子命令

`main()`（`test.py:280-324`）实现 `list` / `run` / `report`：

| 子命令 | 行为 |
|---|---|
| `list` | 打印 `discover_tests()` 每个测试名 + `[kind]`（`:114-119`） |
| `run [names...]` | 跑测试、存 fingerprints、同步 `todo_v2.yml`（`:138-216`） |
| `report` | 读 `tests/cache/0_fingerprints.yaml` 汇总（`:271-277`） |

`run` 就是"全量跑 + 同步 `todo_v2.yml`"（docstring `test.py:10-12`、`:310-323`
的裸调用默认走 `cmd_run`）——**没有单独的 `update` 子命令**。
**不带任何子命令时 = `run` 全量全配置**（`:310-323`）。

### 10.2 `run` 的参数

| flag | 语义 | 默认 |
|---|---|---|
| `names...` | 指定测试名 | 空 = 全部 |
| `--filter STR` | 名字子串，**大小写不敏感**；与 `names` 联用时先按 filter 再按 names 收窄（`:163-167`） | `''` |
| `--kind KIND` | 只跑某 kind（`e2e_single/e2e_multi/custom/codegen_check/unit/runtime/e2e_gen`，取自 `runner.ALL_KINDS`）；空选择直接返回 0（`:168-174`） | `None` |
| `--fc FC` | Fortran 编译器 | `None`=两个 |
| `-i {4,8}` | 整数宽度（连带 REAL8/DP8，见 §5） | `None`=两个 |
| `--mode/-m {debug,release,d,r}` | 构建类型 | `release` |
| `--cc CC` | C++ 编译器 | `g++` |
| `-v/--verbose` | 每测试一行进度（含配置标签） | 关 |

`--jobs/-j`：**在 `run` 的参数表中不存在**（`test.py:288-303` 无该 flag）。
并行度由 `runner._resolve_jobs()` 决定 = `max(1, os.cpu_count() or 1)`，
且**传入的 jobs 值会被忽略**（`runner.py:463-483`，docstring 称之为 policy 而非 knob）。
故 `test.py` **恒用全部逻辑核**。

### 10.3 `run` 的执行顺序（`test.py:138-216`）

0. **取构建锁**（`edd/lock.py`）：`flock(LOCK_EX|LOCK_NB)` 在 `PROJECT_ROOT/.test_build.lock`。
   另一个 `test.py run` 或 edd/tdd 门禁在跑 → **当场拒绝（exit 1，打印持锁者 pid）**，不排队。
   **非阻塞 + 内核随进程释放** ⇒ 不会死锁，也没有陈旧锁（见 §10.6）。
1. **校验 `todo_v2.yml`**：解析失败即 `ERROR` 并 **返回 1，拒绝覆盖**——
   损坏的表绝不能被空表重建（会丢人类维护的条目）。
2. **解析测试集**（names / `--filter` / `--kind`）。
3. **（无 purge）** —— `test.py run` **从不**删除 `build_test_v2_*`。删除构建目录的历史
   层（条件 purge、`--purge` 原子删除）已**全部移除**：测试集变化由 flow 的 configure
   指纹（覆盖测试集 + 全部 cmake 源）自行触发重配，src/ 或 runtime 头改动由 CMake/Ninja
   的依赖图精确判定哪些 `.o`/`.cpp` 需要重编——**重编完全由 cmake 依赖控制**。
   > **历史**：这里曾有 (a) 一层**条件** purge（测试集变了就删，靠每个 build dir 的
   > `.test_list.snapshot` 判定），已删；(b) 一个 `--purge` 手动全清（原子改名再删），
   > 因为**没有任何场景使用**（无调用者，edd/tdd/pdd 都不传）也已移除。
   > 两者都会**四个配置一起删**，且非原子时留下半截目录（`.test_list.snapshot` 仍在 ⇒
   > 下一轮认为"没变" ⇒ 永不重建，实测把一个配置的 ~1700 个测试判成假 BUILD_FAIL）。
4. `runner.run_all(tests, fc, int8, jobs=None, mode, cc, on_result=_record)`——
   唯一入口；unit 走进程内 pytest，其余交给 `flow`（见 §7）。
5. `runner.save_results(results)`。
6. `verify.sync_todo_v2_incremental(results)`——**每次 run 都增量同步状态表**：
   某配置 PASS 从 entry 的 `configs` 移除，清空即转 `done`；未触及的条目不动。
7. 打印**阶段计时**与**按 kind 计时**。
8. 任一 `BAD_STATUSES` → 返回 1。

`BAD_STATUSES = {BUILD_FAIL, CONVERT_FAIL, CPP_BUILD_FAIL, FORTRAN_BUILD_FAIL, DIFF, TIMEOUT, NOT_FOUND}`（`test.py:37-39`）——
任一即 exit 1，**绝不静默成功**。

### 10.4 `report`

读 `runner.RESULTS_YAML = tests/cache/0_fingerprints.yaml`（`runner.py:71`），
经 `runner.cached_results()`（`runner.py:1823-1836`）。该文件格式 `{test: {config: fingerprint}}`，
**只持久化 PASS**（见 §10.5）。

### 10.5 进度显示

显示策略集中在 `scripts_v2/edd/progress.py`（runner 只上报事件，不格式化）：
每个阶段一个 `[k/N]` 计数器（`TestProgress.phase/phase_done`，`progress.py:102-132`），
计数只在最终汇总表（`summary_table`，`:253-302`，行分 Test/Convert/Unit，
`Total` 按**stem 折叠**取最坏状态）。

### 10.6 单写者锁（`scripts_v2/edd/lock.py`）

`test.py run` 与 edd/tdd 门禁（`verify._run_all`）**同时只允许一个**。它们共写三样东西：
`build_test_v2_*`（purge 会删、构建会写）、`tests/cache/0_fingerprints.yaml`、`todo_v2.yml`
（都在 run 末重写）。两个写者并发会同时坏掉这三样——实测把 `build_test_v2_i4_ifort`
删成半截（无 build.ninja）→ 那个配置 ~1700 个测试被误判 BUILD_FAIL。

实现：`flock(LOCK_EX | LOCK_NB)` 锁 `PROJECT_ROOT/.test_build.lock`。**为什么不会死锁**：

- **非阻塞**：拿不到就**当场拒绝**（打印持锁者 pid + 起始时间），从不排队等待——
  没有"无限等一把锁"，就没有死锁；
- **内核随进程释放**：flock 绑在打开的文件描述上，进程正常退出 / SIGTERM / **SIGKILL** /
  重启都会释放，**因此不存在陈旧锁**，也不需要 PID 存活探测（PID 文件方案恰在此处出错或竞态）。
- 锁**文件**可能残留，那是 0 字节记账、不参与判定，无害。

同进程内**可重入**（第二次 `acquire` 是 no-op），所以外层入口与内层调用都能取。

---

## 11. runner 内部流程（`scripts_v2/edd/runner.py`）

> **⚠️ 11.4 / 11.5 描述的是旧构建路径，已不在 `run_all` 的调用链上。** 现在
> `runner.run_all` 按 kind 分派：unit 由 `_run_unit_test` 进程内跑 pytest，其余
> 交 `flow.run.run_all`（见 §7）。`_run_configs` / `_fingerprint` / 结果缓存
> 仍留在文件里并被 `scripts_v2/tests/` 的单元测试覆盖，但 `run_all` 不再调用它们。

### 11.1 状态常量

`RunStatus(str, Enum)`（`runner.py:82-95`）：`PASS/DIFF/TIMEOUT/BUILD_FAIL/CONVERT_FAIL/
CPP_BUILD_FAIL/FORTRAN_BUILD_FAIL/SKIP/NOT_FOUND`。
注意 `runner.py:117-121` 把 `CONVERT_FAIL/CPP_BUILD_FAIL/FORTRAN_BUILD_FAIL/SKIP/NOT_FOUND`
重新绑定为**纯字符串**（非枚举成员），因 `RunStatus` 子类化 `str`，两者可比。
失败严重度排序 `FAIL_TYPE_RANK`（`:1897-1899`：convert 6 > cpp_build 5 > fortran_build 4 > build 3 > diff 2 > timeout 1）。

### 11.2 kinds 与 `classify_test`

`ALL_KINDS`（`runner.py:316-317`）：
`e2e_single, e2e_multi, custom, codegen_check, unit, runtime, e2e_gen`。
`classify_test(name)` 判定顺序（`runner.py:325-361`）：
unit（在 pytest 目录）→ runtime（`tests/runtime/<name>.cpp`）→ codegen_check
（`tests/codegen_check/` 有该源，或 `codegen_check_multi/<name>/f2c_check.txt`，或源含 `CODEGEN_CHECK`）
→ e2e_gen（`e2e_gen/<name>/gen.py`）→ e2e_multi（`e2e_multi/<name>/CMakeLists.txt` **且**含
`alforce_add_convert`）→ **custom**（是 e2e_multi 目录但 CMakeLists 不含 `alforce_add_convert`）→
否则 `e2e_single`。

### 11.3 发现

`discover_tests()`（`runner.py:266-305`）从磁盘 glob：
`e2e_single/`+`codegen_check/` 按 `FORTRAN_EXTS` 后缀取 stem（`:270-275`）；
`e2e_multi/` 子目录含 `CMakeLists.txt`（`:276-279`）；
`codegen_check_multi/` 子目录含 `f2c_check.txt`（`:284-287`）；
`e2e_gen/` 子目录含 `gen.py`+`check.py`（`:293-296`）；
pytest 目录（`tests/unit` + 各 `.github/skills/*/tests`）里的 `test_*.py` 取 stem（`:297-301`）；
`tests/runtime/*.cpp` 取 stem（`:302-304`）。

### 11.4 并行与每个配置的流程

- **配置间并行**：`_run_configs`（`runner.py:1588-1634`）用 **`ProcessPoolExecutor`**
  （不是 Thread——module 级 memo 缓存会跨线程竞争，注释 `:1591-1605`），
  每配置一个 worker（`:1623-1626`）。每 worker 的并行度
  `jobs_per = max(1, n_cores // len(configs))`（`:1617`）。内存预算按并发配置数设置（`:1611`）。
- `run_config` 三阶段（文档 `runner.py:500-513`）：
  - **Configure**（`:572-648`）：构 `cfg_cmd`，用 `_cmake_source_fp()` 作配置指纹写
    `build_dir/.cmake_config.fp`（`:610-615`），不符才重配置；失败则所有活动测试 `BUILD_FAIL`。
  - **Phase A — convert**（`:701-780`）：`ninja -k 0` 跑 `f2c_<t>_convert`；
    瞬态失败重试（串行 `-j 1`，`:739-741`）；仍失败 → `CONVERT_FAIL`，并**删除该测试的 `gen/<test>`**
    以免残留 .cpp 造成假 BUILD_FAIL（`:762-771`）。
  - **Phase B — 结果缓存**（`:781-817`）：对已转换测试查 `_load_cached`（codegen_check 除外，`:793`）。
  - **Phase C — build**（`:819-919`）：跑 C++/Fortran exe target，`_build_with_victim_requeue`
    批量后单独重跑受害 target（`:864-866`）；按 target 标签分 `cpp_failed` / `fortran_failed`（`:913-916`）。
  - **ctest 运行+判 diff**（`:928-1032`）：`ctest --test-dir <bd> [-j jobs] -R '^t1$|...'`（`:952-956`），
    实时解析行：`***Failed`→DIFF（`:985`）、`***Timeout`→TIMEOUT（`:991`）、
    `***Not Run`→BUILD_FAIL（`:1000-1001`）、` Passed `→PASS（`:1004`）。
  - **组装**（`:1033-1097`）：状态优先级 cpp_build > fortran_build > build > ctest 判词。

### 11.5 结果缓存（fingerprints）

- `RESULTS_YAML = tests/cache/0_fingerprints.yaml`（`runner.py:71`），格式 `{test: {config: fp}}`
  （config 形如 `i4_gfortran`）。
- `save_results()`（`:1845-1885`）：**只有 PASS 被持久化**——非 PASS 会把 `(test,cfg)` 移除
  （`:1871-1875`）；fingerprint 为 `'MISSING-ARTIFACTS'` 的 PASS 也不写（`:1876-1881`）。
- `_load_cached()`（`:1781-1791`）比对当前 fingerprint 与磁盘记录，命中则直接给 `PASS`。

### 11.6 unit → pytest

`_run_unit_test(name)`（`runner.py:1464-1480`）构造：

```
<sys.executable> -m pytest <abs test file> -q -p no:cacheprovider --no-cov
```

cwd=`PROJECT_ROOT`，timeout 300s；`returncode == 0` → PASS，否则 BUILD_FAIL（`:1478`）。
`--no-cov` 关掉 `pytest.ini` 的覆盖率 addopts。unit 测试**只跑一次**（不随配置重复），
`run_all` 把 `PYTEST_KINDS` 与 build 测试分开处理（`:1521`、`:1536-1542`）。

### 11.7 BLAS 与 MATMUL

`alforce_setup` 在 gfortran 配置下把 vendored `3rd/openblas/lib/libopenblas.so` 只链进
**生成码的 `_cpp` target**（`alforce_test.cmake:117-147`），并把 `F2C_NO_BLAS` 定义改为
**目录作用域的 CXX 生成表达式**（`:190-192`），覆盖 e2e_multi 自建的 target。
ifort 配置**不链 BLAS**（vendored OpenBLAS 是 gfortran 构建，`DT_NEEDED` 里带
`libgfortran.so.5`，与 Intel 运行时同进程会争 Fortran I/O unit，注释 `:129-143`），
于是走可移植 kernel，定义 `F2C_NO_BLAS`（`:159-166`）。

---

## 12. perf 套件（`scripts_v2/test_perf.py`）

### 12.1 度量方式

对每个 `tests/perf/*.f`（`test_perf.py:222`，共 18 个）：

1. `gfortran <FFLAGS>` 编译 + 跑 → Fortran 墙钟（`:150-154`）；
2. `python3 scripts_v2/run_pipeline.py <src> --force --fc gfortran --fno-automatic --finit-local-zero`
   转换（`:159-164`）；
3. `g++ <CXXFLAGS>` 编译 + 跑 → C++ 墙钟（`:172-176`）；
4. **ABAB 交替** fort/cpp 计 `pairs` 次、每次翻序，取最小墙钟与最小 `perf stat cycles:u`
   （`run_abab`，`:97-130`），以抵消负载漂移。ratio = `cpp/fort`。

`FFLAGS`/`CXXFLAGS`（`:37-45`）镜像 NASTRAN all-C++ release 构建，含 `-fno-strict-aliasing`。

### 12.2 判词

- 单个全局 `--max-ratio`（默认 `inf` = **只看不定罪**，`:206-209`）。
- 给有限阈值时：**FAIL 当且仅当 `min(wall_ratio, cyc_ratio) > 阈值`**（`:192-195`）——
  取两者较小值作为"抗负载"的估计。`perf` 不可用时 cycle 缺失（显示 `-`），判词降级为墙钟比（`:220-221`）。
- **没有 per-case 覆盖**：源里的 `C PERF_RATIO` / `C PERF_XFAIL` 头注释**只是文档**
  （docstring `:15-16`）。注意 `regression_test.sh:8-12` 的注释称 `C PERF_XFAIL` 会放过用例，
  与 `test_perf.py` 的实现不符 —— **代码为准：不存在该机制**。
- 报告列 `wall|cyc` 双比值（`:248`）。

### 12.3 `repro_code_alignment/` 最小复现

4 个文件：`.gitignore`、`code_address.f`、`driver.c`、`run.sh`。

- **意义**：证明"**同一份机器码、只改链接地址**"即可让热函数性能差 ~30%。
  `run.sh:2-18` 记载四个 64 字节相位中恰有一个慢（~0.0019 vs ~0.0014 s）。
- 用法：`./run.sh`（原始）、`--fixed`（加 `-falign-functions=64`，效应消失，
  `run.sh:24`）、`--perf`（加 `perf stat` 计数，`:66-78`）。
- 手段：stub `lsame`/`xerbla`（`:31-43`），遍历 `PADS="0 16 32 48 64 80 96 112"`（`:56`），
  即用 padding 主动移动函数地址。
- 这是 `AGENTS.md` 里"全局 64 字节函数对齐"策略的**可复现证据**；但注意该 flag
  **只应用于语料构建，不在 `tests/` 的 e2e 构建里**（§2.4）。

### 12.4 在回归门禁中的位置

`regression_test.sh` 中 TEST 2 = `python3 scripts_v2/test_perf.py --max-ratio inf`，
用 `run_test_status` 注册 —— **status-only，永不阻塞**（`regression_test.sh:87-88`）。

---

## 13. unit 测试（pytest）

### 13.1 配置

- `pytest.ini:12`：`testpaths = tests/unit .github/skills`。
  **不含** `tests/runtime`（那是 ctest 的 C++ 探针，`:6-7`）、**不含** `scripts_v2/tests`
  （它们按顶层名 `edd` import、由 `.githooks/pre-commit` 跑，列进来会双收，`:8-11`）。
- `pytest.ini:13-17`：`addopts = --cov=src --cov-branch --cov-report=term
  --cov-report=html:build_unit_cov`。无自定义 marker。
- `conftest.py:1-16` 仓库根 bootstrap：把仓库根插到 `sys.path` 前（`:13-14`），
  再 `import scripts_v2`（`:16`）以执行 `ALCorpora` 子模块路径 bootstrap——
  子模块路径只在 `scripts_v2/__init__.py` 定义一次，测试与生产入口因此一致。
- `tests/unit/conftest.py` 另有 fixture（`repo root`、`token_kinds`、`token_values`、
  `equiv_ref_names`、`src_path`，`:17`/`:55` 等）。
- 门禁另经 `runner.pytest_test_dirs()`（`runner.py:231-238`）= `[tests/unit, *各 skill 的 tests/]`
  发现；当前 `.github/skills` 下**没有** `test_*.py`（实测 0 个）。

### 13.2 关键**架构契约**守卫（必读）

| 文件 | 断言什么 |
|---|---|
| `tests/unit/test_pass_dependencies.py` | 每个 pass 读的 ctx 字段必须在 `requires`（或 `produces`）里；扫描 `ctx.X`、`ctx_pass.X`、`self._ctx.X` 三种拼写（读法 `:48-70`），白名单 `:21-24`（`int_width`,`real_width`,`fortran_compiler`,`name_suffix`,`fno_automatic`,`source_map`,`work_dir`,`output_dir`）。`test_requires_covers_ctx_reads` `:73-93`。**硬失败契约**：`test_pipeline_hard_fails_on_unmet_dependency`（`:107-115`）与 `..._invalid_pipeline_definition`（`:118-126`）断言未满足依赖 → `not result.ok` 且诊断含字段名 |
| `tests/unit/test_pass_diagnostics.py` | `test_only_ast_to_hir_reads_input_data`（`:87-106`）：只有 `ast_to_hir.py` 能读 `input_data["files"]`；`test_pipeline_def_has_purge_enabled`（`:109-118`）：`purge_ast_after_n_passes == 8` **且** `passes[7].name == "entry-expander"`；`test_pipeline_purge_fires`（`:121-172`）：purge 之后 pass 收到 `None`（`:161-164`），关闭时收到原值（`:171-172`） |
| `tests/unit/test_layer_imports.py` | 分层 import 约束（docstring `:1-15`；实现为多个测试 `:70-347`）：`lowering` 不得 import `passes`；`cpp_ir` 不得 import `hir`/`passes`；`passes` 不得 import `lowering`（除 `lower_to_cppir.py`）；另禁 passes 里裸递归 AST（`:140-157`）、lowering 里遍历 `all_hir_units`（`:160-177`）、passes 里构造 CppIR 节点（`:180-251`）、`CppTranslationUnit` 带 Fortran 字段（`:254-267`）、emitter 里的 Fortran 格式逻辑（`:270-288`）、abi import hir（`:329-347`）。**`if TYPE_CHECKING` 块被跳过**（`:49-50`） |
| `tests/unit/test_arch_guards.py` | ~15 组更广的 grep/AST 守卫（`:1-6`）：passes 里无 `isinstance(x, dict)`（G1）、lowering 里无 `input_data`（G2）、无裸 `except: pass`（G3）、无 `print(`（G4）、无 `from src.abi import *`（G5）、无 `ctx.hir_units =`重新赋值（G6）等；另 `test_flow_analysis_named_exprs_is_exhaustive`（`:519-562`）断言 `flow_analysis._NAMED_EXPRS` 恰等于所有声明 `name` 字段的 `HirExpr` 子类 |
| `tests/unit/test_pass_pipeline_controls.py` | `stop_after` / `pass_filter` / `bisect_limit` / `debug`（逐 pass JSON 快照）/ `dump_ir`（完整 HIR+CppIR JSON）的语义（`:30-131`） |
| `tests/unit/test_codegen_determinism.py` | 在 `PYTHONHASHSEED ∈ {0,1,2}` 下各起**独立子进程**转换 5 个 deck，断言 `.cpp` 文本逐字节相同（`DECKS` `:54-60`，`_convert` `:68-93`，`test_conversion_is_byte_identical_across_hash_seeds` `:96-109`）；docstring（`:1-29`）记载一处真实回归：一个仅改类型的编辑把 dict 换成 `set(...keys())`，使生成码依赖字符串哈希序 |

unit 目录：140 个 `test_*.py`，平铺；其中 `test_gap_*` 12 个（缺陷专属回归）。
`verify.py:75-109` 的 `verify_unit_test_fails`/`verify_unit_test_passes` 用
`pytest <file> -q -p no:cacheprovider --no-cov` 单独跑一个文件（TDD 流程用）。

---

## 14. `tests/blacklist.json`（**只读，绝不修改**）

- 结构：三个顶层键（`blacklist.json:1-83`）：`gfortran`（45 项）、`ifort`（1 项）、`common`（29 项）。
- `runner.load_blacklist()`（`runner.py:383-401`）读入；把 `common` **折进** `gfortran` 与 `ifort`
  两组（`:397-399`），同时保留 `common` 原键（`:400`）。
- 应用（`run_config`，`:537-555`）：`bl = blacklist.get(fc_short, set())`；命中的测试 →
  `RunResult(status=SKIP, detail='blacklisted')`。`verify.verify_regression`（`verify.py:142-170`）
  在判"所有非黑名单配置 PASS"时会**排除** SKIP 的配置（否则一个编译器黑名单的测试永远无法被接受）。
- **键空间**：loader 对**每个**顶层键都做 `set(v)`（`:396`），即任何顶层键都会被当作
  "编译器组"，不存在 `convert`/`build`/`diff` 等分阶段键。
- **规则**：`blacklist.json` 由**用户独控**，Claude **不得**修改/注释/增删
  （`AGENTS.md` §3 "Never touch the BLACKLIST"、§"🛠 Script Reference"、
  `docs/architecture/README.md`）。

---

## 15. 检查脚本与 CI 的其他门禁

### 15.1 `scripts_v2/util/check_pass_metadata.py`（`produces` 一致性）

静态 AST 扫描 `src/passes/*.py`（326 行）：

- 对每个 `Pass` 子类，收集它**直接写**（`ctx.X = ...`、`ctx.X[k]=...`、经本地别名的原地改写）
  与**引用**到的 ctx 字段（`_CtxCollector`，`:113-238`），双向核对（`:275-296`）：
  - **漏声明**：直接写了但 `produces` 没声明（`:287-290`）；
  - **多余声明**：`produces` 声明了但类体从未引用（`:292-295`）。
- 跨 pass helper：调用别的 `src/passes/` 模块里的 helper 时，会把 helper 体内的 ctx
  写/读并入调用方（`:225-238`），避免把经共享 helper 刷新字段的 pass 误报。
- 退出码：0 一致 / 1 有差异 / 2 出错（`:299-326`）。
- **CI 里独立为一个 job**（`.github/workflows/ci.yml:32-33`）。

**与 `codegen_check` 的关系**：两者都检查"pass/pipeline 的声明与事实是否一致"，
但层次不同 —— `codegen_check` 断言**生成的 C++ 文本**（运行时经 CTest 跑 `f2c_check.py`），
`check_pass_metadata.py` 断言**`src/passes/` 的 Python 声明**（静态，不经构建）。
它们互为补充，不互相替代。

### 15.2 其余 util 检查

| 脚本 | 作用 | 触发点 |
|---|---|---|
| `scripts_v2/util/check_determinism.py` | 同一输入跨 `PYTHONHASHSEED` 逐字节一致 | CI job（`ci.yml:35-44`），`--single tests/e2e_single/2int.f` |
| `scripts_v2/util/check_no_scratch_debris.py` | 防止 scratch 产物被提交 | `.githooks/pre-commit:79-81` |
| `scripts_v2/util/check_width_threading.py` | 函数读 width 是否绑定 | 手工 / audit |

### 15.3 CI（`.github/workflows/ci.yml`）

五个 job：`unit-tests`（`python -m pytest tests/unit/ -q --tb=short`，`:22`）、
`metadata-check`（`check_pass_metadata.py`，`:33`）、
`determinism-check`（`check_determinism.py --single ...`，`:44`）、
`lint-check`（`ruff check src/ scripts_v2/ tests/`，`:57`）、
`typecheck`（`mypy src/`，`:70`）。

### 15.4 完整门禁 `regression_test.sh`

| TEST | 命令 | 是否阻塞 |
|---|---|---|
| 1 | `python3 scripts_v2/test.py run` | **是**（首个失败即 abort，`regression_test.sh:85`、`:42-61`） |
| 2 | `python3 scripts_v2/test_perf.py --max-ratio inf` | 否（status-only，`:87-88`） |
| 3..N | 每个语料一个 `edd_loop.py allcpp`（语料集由 `f2c_*.json` **发现**，不写死，`:90-107`） | **是** |
| — | 归档（`archive_state.py`） | 否（诊断） |

### 15.5 遗留/无引用文件（**不要**据此推断行为）

- `tests/cmake/f2c_compare.py`：docstring 称"由 CMake 的 `f2c_<name>_diff` target 调用"，
  但**整仓 grep `f2c_compare` 零命中**，不存在该 target —— **无引用**。它自带一套
  `normalize_line`/`compare` 逻辑，与 §7 的权威实现**不同**（例如它做 `.15g` 数值归一化、
  丢弃空行前先 `rstrip`）。现行判 diff **只走** `scripts_v2/util/f2c_diff.py`。
- `tests/file_names_and_expected_cout`：见 §7.5，**无代码引用**。

---

## 16. 常用命令速查

```bash
# 全量（4 配置：ifort/gfortran × i4/i8）
python3 scripts_v2/test.py run
# 只 i4 / 只 i8（8 同时打开 REAL8 + GFORTRAN_DP8）
python3 scripts_v2/test.py run -i 4
python3 scripts_v2/test.py run -i 8
# 只一个编译器
python3 scripts_v2/test.py run --fc gfortran
# 单测 / 子串过滤 / 按 kind
python3 scripts_v2/test.py run add_reals
python3 scripts_v2/test.py run --filter common
python3 scripts_v2/test.py run --kind unit
# 列出 / 汇总
python3 scripts_v2/test.py list
python3 scripts_v2/test.py report
# perf（只看，不定罪）
python3 scripts_v2/test_perf.py --max-ratio inf
# perf 单例 + 绑核
python3 scripts_v2/test_perf.py --pin 3 perf_section_arith
# unit（直接 pytest；--no-cov 可跳过覆盖率）
python3 -m pytest tests/unit -q
# 对齐最小复现
tests/perf/repro_code_alignment/run.sh --fixed
# 完整门禁
./regression_test.sh
```

---

## 17. 待确认

- `tests/file_names_and_expected_cout` 的**原始用途**与是否已完全退役：无代码引用，
  **待确认**（当前判定不经过它）。
- `tests/cmake/f2c_compare.py` 是否应删除：无引用，**待确认**（不得在本任务内改动）。
- `ALCorpora/alcorpora/verify/compare.py` 的 `field_lockstep`（列模型比较）是否被
  `f2c_diff.py` 使用：**未使用**——`f2c_diff.py` 只用 `normalize`/`lockstep`（`f2c_diff.py:185`）；
  `field_lockstep` 服务于语料表格判定，本仓库的 e2e diff 不经过它。

参考：[`performance.md`](performance.md)、[`tdd.md`](tdd.md)、[`edd.md`](edd.md)、
[`reference/scripts.md`](reference/scripts.md)、`AGENTS.md`。
