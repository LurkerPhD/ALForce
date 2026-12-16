---
name: edd-error-to-test
description: 'EDD-loop error-to-test — Phase 1 of the edd_loop.py --fix pipeline. At the start of every edd loop cycle the benchmark suite is all-PASS. When the current cycle FAILs, identify which .f→.cpp conversion caused it and produce a minimal test case under tests/. This is the ONLY agent-invoked phase; Phases 2–4 are scripted verification/commit/TDD. Trigger words: edd loop gap, prod fail, cycle fail, extract from prod.'
argument-hint: '[--stem <stem>] [--log <log_dir>] — Extract a failing test case from a edd loop FAIL'
user-invocable: true
---

# 错误到测试（error-to-test）— EDD 循环失败测试案例缩减器

> 当 edd loop 循环失败时，隔离导致失败的 `.f`→`.cpp` 转换，并在 `tests/` 下生成最小独立测试案例。
>
> EDD 循环维护一个硬性不变条件：**每个循环开始时，完整基准测试套件全部 PASS**。
> 无论前一个循环成功（`.cpp` 被提升）还是失败（`.cpp` 被丢弃，`.f` 被恢复），
> 系统在当前循环开始前始终处于已知的良好状态。因此，当前循环的任何失败
> 都完全归因于**本次循环**执行的 `.f`→`.cpp` 转换。
> 参考知识库和context7

## 背景

EDD 循环（`scripts_v2/edd_loop.py`）逐个将 Fortran `.f` 文件替换为 C++ `.cpp` 翻译。每个循环：

1. 选择下一个 TODO stem → alforce 转换 → 构建 → 基准测试
2. 如果 PASS：提升该 stem，前进到下一个
3. 如果 FAIL：将该 stem 标记为 BUILD_FAIL / DIFF / TIMEOUT，回退到 `.f`

**每个循环开始时，基准测试套件全部 PASS。** 之前的循环要么成功（`.cpp` 提升为 PASS）
要么失败（`.cpp` 被丢弃，`.f` 被恢复以还原 PASS 状态）。这个不变条件确保
当前循环的失败是由**本次循环**执行的 `.f`→`.cpp` 转换触发的。

然而，根本原因可能不仅仅局限于当前的 `.cpp`。失败也可能源于当前 `.cpp` 与
**之前循环**的一个或多个 `.cpp` 文件之间的**交互**。这些之前的 `.cpp` 文件
在隔离状态下是良性的，但与新的转换结合时会暴露潜在的 bug。
在这种情况下，最小测试案例必须包含**两个**文件才能复现跨 `.cpp` 耦合。

该技能作为 `edd_loop.py --fix` 的**阶段 1** 通过 `config.json["prompt"]["error_to_test"]` 调用。
它是流水线中**唯一**由 agent 驱动的步骤——所有后续阶段（验证、git 提交、通过 `tdd_loop.py` 进行 TDD 修复）
都是脚本化的，不涉及 agent。

该技能的工作是桥接"edd loop FAIL"和"已提交的测试案例"之间的差距，以便 `alforce-tdd`
可以修复转换器。当前的 NASTRAN 二进制文件是跨循环增量构建的——查阅 `<target_dir>/f2c_log/`
获取完整的构建溯源追踪（基线、每个 stem 的构建日志、警告）。

## 何时使用

- `edd_loop.py` 报告某个 stem 的状态为 `BUILD_FAIL`、`DIFF` 或 `TIMEOUT`
- 之前 PASS 的基准测试在转换当前 stem 后现在 FAIL
- 需要从复杂的项目失败中提取**最小可复现案例**

## 前置条件

- 正在运行（或最近失败）的 edd loop，带有 `f2c_state.json`
- `<target_dir>/f2c_log/` 下的构建日志——每个循环都会为那个 stem 写一个日志文件记录构建输出。
  由于当前的 NASTRAN 二进制文件是跨循环增量构建的（每个 PASS stem 贡献其 `.cpp`，
  每个失败 stem 回退到 `.f`），`f2c_log/` 目录是**构建溯源追踪**——它准确记录了当前二进制文件是如何构建的。
  关键文件：
  - `baseline.log`——纯 Fortran 基线构建 + 基准测试（循环 0）
  - `<stem>.log`——处理 `<stem>` 的循环的构建输出
  - `cycle_<N>_<stem>.log`——旧版循环日志命名约定
- `<target_dir>/curr/benchmark_results/` 下的基准测试结果

## 调试工具

你可以使用系统上可用的**任何**调试和分析工具来调查失败。
当失败发生在运行时（崩溃、输出不匹配或间歇性行为）且原因从源代码不容易看出时，这些工具特别有用。

| 工具 | 用途 |
|------|----------|
| **gdb** | 单步执行 Fortran 或 C++，检查变量，崩溃回溯 |
| **perf** | 性能分析，识别热点，检测算法差异 |
| **valgrind** | 检测内存错误（未初始化读取、缓冲区溢出、泄漏） |
| **objdump** | 反汇编 Fortran `.o` 与 C++ `.o`，比较生成的代码 |
| **nm** | 比较符号表——检查 `C`（COMMON）与 `U`（未定义）的差异、`.init_array` 条目、多余的弱符号 |
| **readelf** | 检查 ELF 段、`.init_array` 条目、符号可见性 |
| **strace** | 追踪系统调用——比较 Fortran 与 C++ 的系统调用序列 |
| **diff / xxd / hexdump** | 当文本差异不够时进行二进制级别的输出比较 |
| **bisect_revert.py** | 临时将之前 PASS 的 stem 从 `.cpp` 回退到 `.f` 以隔离跨周期耦合 |

### 控制 Stem 的 cpp/h 切换 — 标准方法（禁止手动构建 / 临时脚本）

排查交互问题时，常需要把某个 stem 在 `.cpp` 与 `.f` 之间来回切换。
**不要手动运行编译器，不要编写临时构建脚本。**

标准方法：**`f2c_state.json` 是 `<repo>/.alforce/state.db` 的只读导出视图（绝不原地编辑，
也不会被读回）；排查时复制一份导出副本到 `/tmp` 并修改该副本的 `stem_status`，
然后用通用的 `scripts_v2/edd/generic_builder.py` 直接构建、按语料的验收计划直接测试
(`python3 -m scripts_v2.edd.bench_cli`)。**（构建不再有 per-corpus 脚本：corpus 由协议描述，builder 是同一个。）

`stem_status` 语义：
- `PASS` / `WIP` → 该 stem 用 `cpp_candidates/` 中的 `.cpp`/`.h` 编译
- 其它任何值（`TODO`、`BUILD_FAIL`、删除条目）→ 该 stem 用原始 `.f` 编译

```bash
# 1. 建立副本（真实 f2c_state.json 不动）
cp build_nastran/f2c_state.json /tmp/f2c_state.debug.json

# 2. 只修改副本的 stem_status —— 将 mis/akapm 从 .cpp 切回 .f（排查该 stem 的副作用 / 崩溃）
python3 -c "
import json
p = '/tmp/f2c_state.debug.json'
s = json.load(open(p))
s['stem_status']['mis/akapm.f'] = 'TODO'
json.dump(s, open(p, 'w'), indent=2)
print('副本中 akapm 切回 .f')
"

# 3. 标准构建入口：一个 corpus 的构建只有一条路——协议驱动的通用 builder。
#    它接受任意的状态文件，所以副本的 stem_status 直接喂给它。
python3 scripts_v2/edd/generic_builder.py \
    --config f2c_nastran95.json \
    --f2c-state /tmp/f2c_state.debug.json \
    -b build_nastran/debug_cpp

# 4. 直接按验收计划跑单个 case
python3 -m scripts_v2.edd.bench_cli build_nastran \
    -x build_nastran/debug_cpp/bin/nastran \
    --case <TEST>
```

> ✅ 副本放 `/tmp`，被 `.gitignore` 忽略，严禁进入 git。`cpp_candidates` 由构建脚本自动回退到
> `build_nastran/cpp_candidates`，副本无需额外配置。

**切换纪律（每次修改都必须）：**

1. **只改副本，绝不修改真实 `f2c_state.json`。** 真实状态保存在 `<repo>/.alforce/state.db` 中，`f2c_state.json` 只是只读导出视图，排查过程不触碰。
2. **逐一切换、逐一复制。** 每改一个 stem（或改一次状态）就重新从原文件复制一份新副本，
   不把多个切换混在一起，保证可以精确回滚到任意一步。
3. **排查结束清理副本。** 删除 `/tmp/f2c_state.debug.json` 与调试构建目录即可，真实系统状态未被触碰，无需恢复：
   ```bash
   rm -f /tmp/f2c_state.debug.json
   rm -rf build_nastran/debug_cpp
   ```

> ⚠️ 此方法只使用「副本 + `isolate_stem_check.py` + `scripts_v2.edd.bench_cli`」三件套，**不使用其它脚本，也不自建脚本**
> （不要用 `edd_loop.py` 触发，不要写临时构建脚本）。`f2c_state.json` 永不被污染，
> 无需「备份 → 修改 → 恢复」。
>
> 构建不再由语料自带的 python 脚本完成：语料由其 **protocol** 描述，构建经
> `scripts_v2/edd/builder_seam.py` → `generic_builder` → `src/flat_cmake.py` 一条路产生
> （`build_nastran95.py` / `build_mystran.py` / `build_lapack.py` 已删除）。脚本已经把这件事
> 接好了，无需在此传语料的构建脚本。

### 复核失败归因 — 只有目标 stem 转 cpp（区分「该 stem 的 cpp 缺陷」与「背景回归」）

当流程走到某个 stem 失败，但**无法确定是该 stem 的 `.cpp` 引入的问题，还是其它已 PASS stem 回归
（reconvert / 跨 stem 交互）造成**时，用「只有该 stem 转 cpp」的版本来复核：

**判别逻辑：**
- 建立副本，**只把目标 stem 标记为 PASS（转 cpp），其余全部标记 TODO（回退 .f）**。
- 用该副本构建 + 跑失败的 benchmark deck。
- **若 FAIL 复现** → 该 stem 的 `.cpp` 单独就能解释失败 → 它是真凶，围绕它提取最小案例。
- **若 PASS** → 失败是背景回归 / 跨 stem 交互，该 stem 无辜 → 不要围绕它提取，改用
  `bisect_revert.py` 或构建溯源定位真正回归的 stem（见「提取策略」第 6 步）。

**为什么这样有效：** 一个 stem 的 `.cpp` 如果单独替换就能复现失败，说明缺陷在该 stem 自身；
如果单独替换后消失，说明它是被其它 stem 的 `.cpp`（背景）拖累。这避免了把背景失败误判到
无辜 stem 上烧掉昂贵的 error-to-test / tdd 流程（已实证：MYSTRAN `vic/7/S30 mitc4 thermal stress
free expansion` 的 9 diffs 由 `EMG4/MITC4.f90` 单 stem 复现，但被误判给 SHELL_ABD / RSPLINE_PROC /
REDUCE_G_NM 等多个无辜 stem）。

**一键复核（脚本已封装全部步骤）：**

```bash
# 只把目标 stem 转 cpp → 构建 → 跑失败 deck 对比 golden
python3 .github/skills/edd-error-to-test/scripts/isolate_stem_check.py \
    --stem EMG4/MITC4.f90 \
    --config f2c_mystran.json \
    --deck-dir vic/7/S30 \
    --keep
```

脚本 `isolate_stem_check.py` 自动完成：建临时 f2c_state（把转换集设 PASS，其余 TODO）
→ 经 `builder_seam` 用协议驱动的通用构建器构建 → 用 `scripts_v2.edd.bench_cli` 按该语料
的验收计划（`verification_plan.json`）对比 `origin_release` golden 跑失败 deck
（`--deck-dir` 直接映射为 `--case`，前置重启用例会自动带上）。
`--deck-dir` 可选（省略则跑全量，从输出 grep 该 deck）。`--keep` 保留构建目录以便复查；
不加则复核完自动清理。脚本在构建/失败时返回非零退出码。

> ⚠️ **MODULE 生产者：脚本会自动带消费者闭包。** 若目标 stem 定义了 MODULE（如
> `Modules/CONSTANTS_1.f90`），alforce 的 `.cpp` **不产生 Fortran `.mod`**，单转它会让所有
> Fortran 消费者编译失败（`Cannot open module file ... .mod`）。脚本检测到生产者时会自动把
> **传递闭包消费者**（消费者的消费者，任意层）一起转 cpp，输出里会标注 `converted: N stems
> (producer + consumer closure)`。注意：深层被广泛依赖的生产者闭包可能很大（如 CONSTANTS_1
> → 667 stems），此时复核已接近全量，请评估是否仍有意义。

NASTRAN-95 用法：换 `--config f2c_nastran95.json` 与对应的 benchmark，golden 目录同为
`origin_release`。

**复核纪律：**
1. 脚本只改临时副本，绝不改真实 `f2c_state.json`（脚本内部用 build_dir/_isolate_f2c_state.json）。
2. 每个 stem 单独复核一次（每次调用独立构建目录，不混在一起）。
3. 复核完 `--keep` 未指定时自动清理；若用了 `--keep`，手动清理：
   ```bash
   rm -rf build_mystran/isolate_MITC4
   ```

**判定后的行动：**
- FAIL 复现 → 围绕该 stem 提取最小测试案例（提取策略逐级走）。
- PASS → 该 stem 无辜，用 `bisect_revert.py`（见「步骤 3c」）定位真正的背景 stem；若确认是
  reconvert 回归，围绕回归的 stem 建案例。

**已实证**：MYSTRAN `vic/7/S30 mitc4 thermal stress free expansion` 的 9 diffs 由
`EMG4/MITC4.f90` 单 stem 复核即复现（还暴露另外 2 个被 bisect 漏掉的 FAIL），而它曾被误判给
SHELL_ABD / RSPLINE_PROC / REDUCE_G_NM 等多个无辜 stem——复核把它们一一排除。

### 安装缺失工具

如果某个需要的工具不可用，**尝试通过系统包管理器安装**，不要轻易放弃：

```bash
# Debian/Ubuntu
sudo apt-get install -y gdb perf valgrind binutils strace

# RHEL/Fedora
sudo dnf install -y gdb perf valgrind binutils strace
```

优先使用 `sudo apt-get`。如果安装失败（例如没有 sudo 权限），注明限制并使用可用工具绕过。

## 调查工作流

### 步骤 1 — 识别失败的 Stem

从目标构建目录读取 `f2c_state.json`。状态为 `BUILD_FAIL`、`DIFF`、`TIMEOUT`
或当前循环中任何非 PASS 状态的 stem 是罪魁祸首。

```bash
# 查找失败的 stem(s)
python3 -c "
import json
state = json.load(open('build_nastran/f2c_state.json'))
fails = {k:v for k,v in state.get('stem_status',{}).items() if v != 'PASS'}
print(json.dumps(fails, indent=2))
"
```

如果多个 stem 失败，选择**第一个**（字母顺序最早）作为主要嫌疑人；
额外的 stem 应单独调查。

### 步骤 2 — 分类失败

检查 `<target_dir>/f2c_log/<stem>.log`（或基线/循环日志）中的内容：

| 失败模式 | 检测方法 | 下一步 |
|---------|---------|--------|
| **BUILD_FAIL** | 构建日志中的编译或链接错误 | 步骤 3a |
| **DIFF** | 基准测试报告 `FAIL` 并带有差异输出。包含两种子类型：**数值/行偏移 DIFF**（C++ 输出与 Fortran 不同）和 **CRASHED**（二进制崩溃，输出为空或只有几行） | 步骤 3b（CRASHED）或 步骤 3c（普通 DIFF） |
| **TIMEOUT** | 测试超过时间限制 | 步骤 3c（检查无限循环） |

### 步骤 3a — 构建失败

`.cpp` 翻译编译出错。常见原因：
- alforce 生成了无效的 C++ 语法
- 缺少类型声明或头文件
- 模板实例化失败

**流程：**
1. 读取**原始 Fortran 源文件** `benchmarks/NASTRAN-95/source/<dir>/<stem>.f`
2. 读取**生成的 C++** `<target_dir>/cpp_candidates/<dir>/<stem>.cpp`
3. 在构建日志中找到**第一个错误**——这是 g++ 拒绝的那一行
4. 将该行回溯到原始的 Fortran 语法
5. **定位生成错误 C++ 的 Python 代码生成器：**
   - 在 `src/codegen/generator.py`（或 `src/transformer/`）中搜索错误中出现的 C++ 模式
   - 常见入口点：`generator.py` 中的 `_visit_*` 方法、AST 节点处理器
   - **调试方法**（选择一种）：
     - **`print()`**——在问题代码行之前添加 `print(f"DEBUG: var={var}")`，然后正常运行并检查 stdout
     - **`pdb.set_trace()`**——插入 `import pdb; pdb.set_trace()` 在该点进入交互式调试器
   - 在失败的 stem 上运行**完整的生产流程**，使用单独的目标目录以避免覆盖当前状态：
     ```bash
     # 复制配置并将 target_dir 修改为临时目录
     cp f2c_nastran95.json /tmp/debug_cfg.json
     # 编辑 /tmp/debug_cfg.json → 将 "target_dir" 改为 "/tmp/debug_nastran"
     python3 scripts_v2/edd_loop.py resume -c /tmp/debug_cfg.json
     ```
   - 当 edd_loop 为失败的 stem 调用 alforce 时，流水线将命中断点
   - 使用 `p`（打印）、`u`（上移栈帧）、`l`（列出源代码）来检查代码生成点的变量和 AST 节点
   - 完整的生产流程确保所有流水线阶段在真实项目上下文中运行（includes、COMMON 块、跨文件符号）

   > ⚠️ **找到根本原因后，不要直接修改 `src/`。** 而应反向工作，构建一个可复现问题的**最小测试案例**（转到步骤 4），提交它，然后让 `alforce-tdd` 修复 `src/`。
6. 构建一个仅包含该语法模式的最小 Fortran 程序
7. 验证：Fortran 编译通过 ✓，alforce 生成的 C++ 编译失败 ✗

### 步骤 3b — CRASHED 诊断（优先于 DIFF 分析）

**CRASHED 表示二进制在运行过程中崩溃（段错误、异常终止等），输出为空或不完整。**
遇到 CRASHED 时，**第一反应永远是 gdb backtrace**，不要猜原因。

```bash
# 用 benchmark 的环境运行 gdb 获取崩溃回溯
cd <project_root>
python3 -c "
import subprocess, os, time, shutil
from pathlib import Path

na_root = Path('benchmarks/NASTRAN-95').resolve()
exe = Path('build_nastran/curr/bin/nastran').resolve()
nml_path = na_root / 'bin' / 'nastran.nml'
inp_dir = na_root / 'verification' / '<TEST_DIR>'

run_id = int(time.time())
tmp_home = Path(f'/tmp/nastran_home_{run_id}')
tmp_home.mkdir(parents=True, exist_ok=True)
(tmp_home / 'dmap').symlink_to(na_root / 'dmap')

work_dir = Path(f'/tmp/bench_work_{run_id}')
work_dir.mkdir(parents=True, exist_ok=True)
shutil.copy2(inp_dir / '<INP_FILE>', work_dir / '<INP_FILE>')

scratch_dir = tmp_home / f'<TEST_DIR>_{run_id}' / 'scratch'
scratch_dir.mkdir(parents=True, exist_ok=True)

nml_text = nml_path.read_text()
nml_text = nml_text.replace(\"dircty = 'scratch'\", f\"dircty = '<TEST_DIR>_{run_id}/scratch'\")
(work_dir / 'nastran.nml').write_text(nml_text)

env = os.environ.copy()
env.update({'NASTRANHOME': str(tmp_home), 'NASTRANCFG': str(work_dir / 'nastran.nml'),
            'GFORTRAN_ERROR_BACKTRACE': '0'})

result = subprocess.run(
    ['gdb', '-batch',
     '-ex', f'file {exe}',
     '-ex', f'set environment NASTRANHOME {tmp_home}',
     '-ex', f'set environment NASTRANCFG {work_dir / chr(97) + nastran.nml}',
     '-ex', 'run',
     '-ex', 'bt',
     '-ex', 'bt full',
     '--args', exe, '<INP_FILE>'],
    cwd=str(work_dir), capture_output=True, text=True, timeout=15, env=env
)
# 提取崩溃信息
for line in (result.stdout + result.stderr).split(chr(10)):
    if any(kw in line for kw in ['Signal', 'signal', 'SIGSEGV', 'SIGABRT', '#0 ', '#1 ',
                                  'in ', 'at ']):
        print(line)
"
```

**backtrace 分析原则：**
1. **看调用链** — 崩溃的函数是否在当前 stem 的调用链中？如果不是（如本案例中崩在 `mesage` 而当前 stem 是 `xcsa`，调用链是 `nastran→xsem00→semint→tmtsio→page→mesage`），说明是**副作用**问题（COMMON 布局、静态初始化顺序等）
2. **看崩溃指令** — `rax` 等寄存器值能揭示问题：`rax=0x20202020`（4 个空格）说明 Hollerith DATA 初始化值被覆盖为零

### 步骤 3c — 基准测试 DIFF

`.cpp` 翻译编译通过，但产生了**与 Fortran 版本不同的输出**。这是一个**语义差距**——C++ 的行为不同。

**先判定：diff 是否出现在不重要的物理量上（决定是否值得深挖 / 是否应在 diff 流程中排除）**

在花费大量精力构建最小案例之前，先检查这个 diff 是不是**对 ULP 敏感、但不影响仿真结果**的噪声。若是，正确的做法是**谨慎地在 benchmark diff 流程中排除**（需充足证据证明不影响仿真结果），而不是强行构造一个注定无法稳定复现的 gap 案例。

**判定步骤：**
1. **精确逐字段分析 diff 行**（不是笼统看整行）。用 `scripts_v2/edd/compare.py` 的 `numclose` 逻辑或独立脚本，把 diff 行按字段拆开，看每个字段的相对差和**绝对量级**。
2. **分类字段**，区分：
   - **真实物理量**（位移、应力主值、应变分量、von Mises 等）——相对差大（>5%）且绝对量级非近零 → 可能是真实转换缺陷，深挖。
   - **近零物理量**（绝对值 ~1e-6 或更小）——相对差再大也物理可忽略（例如自由膨胀 deck 的应力本就是数值伪影，物理上应接近零）。
   - **派生输出**（主应力角度 `atan2` 结果、载荷工况编号 LC、极值索引）——对 ULP 敏感、不反映物理超差。
3. **验证是否影响仿真结果**（充足证据）：
   - 纯 Fortran 两次构建（`fort_ref` vs golden）应 **0 diff**（证明求解器稳定）。
   - diff 的物理量绝对差在工程可接受范围（如应力绝对差 ~1e-6，相对整体量级可忽略）。
   - 主要位移/载荷响应在容差内。
4. **若确认为不重要数据**：在 benchmark diff 流程中**谨慎排除**——对近零物理量用绝对容差（`max(|base|,|gen|) < 阈值` 时只比较绝对差），对 LC/角度等派生字段不参与物理容差。**必须有第 3 步的证据**，不能凭空放宽容差。

> ⚠️ **反面教材（已实证）**：MYSTRAN `vic/7/S30 mitc4 thermal stress free expansion` 的 9 个 diff，根因是 MITC4 热载 1 ULP 差异被放大——但逐字段分析发现 7/9 行因**载荷工况编号**（LC，整数索引）、部分行因**主应力角度**（atan2 近零放大）FAIL，物理量本体在 5% 内。曾误判为"MITC4 转换缺陷"并做了 `fma_acc` 修复（让 C++ 匹配 gfortran 的 FMA 实现），但这是**追着底层实现跑**——换编译器/优化就失效。正确做法是修 **diff 流程**（排除不重要的派生输出 + 近零物理量用绝对容差），而不是改 alforce 去匹配某个编译器的 FMA 细节。

**流程：**
1. 从基准测试日志中确定**哪些基准测试**失败
2. 读取基准测试结果目录中的 `compare.txt` 查看差异
3. 确定差异的类型：
   - **数值型**：浮点值不同 → 可能是类型/提升问题
   - **行偏移**：多余/缺失的输出行 → 可能是 I/O 或控制流问题
   - **崩溃**：段错误或 abort → 可能是内存或 ABI 问题
4. 研究**调用图**：失败的基准测试调用了失败 stem 中的哪些函数？
5. 如果基准测试没有调用失败 stem 中的任何函数：
   - 失败是**副作用**——COMMON 块布局、静态初始化、符号介入
   - 比较该 stem 的 Fortran `.o` 与 C++ `.o` 的 `nm` / `objdump`
   - 寻找：多余的符号、COMMON 块（`C`）与未定义（`U`）的差异、`.init_array` 条目
   - 最小测试案例必须捕获**跨文件交互**（多文件测试）
6. 如果失败是**跨周期耦合**（当前 `.cpp` + 之前的 `.cpp` 交互）：
   - 确定哪些之前的 PASS stem 与当前失败的 stem 交互
     - 检查调用图：失败的测试是否调用了某个之前 `.cpp` 中的函数，而该函数又调用了当前 stem？
     - 检查当前与之前 `.cpp` 文件之间共享的 COMMON 块
     - 使用 `scripts/bisect_revert.py` 逐个将之前的 `.cpp` 文件临时回退到 `.f`，检查 FAIL 是否消失：
       ```bash
       # 将 akapm 回退到 .f，重新构建，对 D07-02-1A 运行基准测试
       python3 scripts/bisect_revert.py --stem akapm --benchmark --test D07-02-1A -n 20

       # 一次回退多个 stem
       python3 scripts/bisect_revert.py --stem akapm --stem akp2 --benchmark

       # 仅修改状态（不构建），保留临时文件供检查
       python3 scripts/bisect_revert.py --stem akapm --no-build --keep-temp
       ```
     - 该脚本创建 `f2c_state.json` 的**临时副本**（绝不触碰真实文件），将目标 stem 修补为 `_REVERTED_`，构建，并可选地运行基准测试
   - 最小测试案例将是**多文件**的：包含当前 stem `.f` + 耦合的之前 stem `.f`，两者都在 `f2c_convert.txt` 中标记为要转换
   - ⚠️ **常见盲点：运行时的 CRASHED 并不总能被独立测试复现。** 一个 `.cpp` 文件可能编译、链接并通过所有独立和多文件测试，但在完整项目构建中运行时崩溃。根本原因：每个 `.cpp` 文件为每个 COMMON 块生成 `__attribute__((weak)) char blockname_[N]`。当 10+ 个 `.cpp` 文件为同一个变量声明了同一个 COMMON 块但具有不同的 Fortran 类型（由于 IMPLICIT 规则），链接器选择一个弱定义，但访问大小不同 → 内存损坏。示例：`/BLANK/ ZCOM` 在一个有 `IMPLICIT INTEGER (A-Z)` 的文件中是 INTEGER，但在另一个使用默认类型的文件中是 REAL。创建一个包含失败 stem 和所有共享不匹配 COMMON 块的 PASS stem 的多文件测试，但注意如果崩溃依赖于多个文件之间的静态初始化顺序，即使是这个测试也可能无法复现。
7. 构建一个最小 Fortran 程序 + 失败 stem 的函数，该程序：
   - 使用代表性输入调用 stem 函数
   - 打印在 Fortran 和 C++ 编译之间不同的输出
   - （对于副作用问题）复现跨文件链接模式

### 步骤 4 — 构建最小测试案例

**第 0 步（必须最先做）：构建参数标记对齐。**

部分 Fortran 构造只在特定编译参数下才会失败/通过。测试套件
（`tests/cmake/alforce_test.cmake`）通过 `.f` 文件头注释声明 **per-test 标记**。
**必须在提取案例时就决定是否需要标记**——由缺失参数导致的 DIFF 不是 alforce 的
缺陷，`src/` 无法在事后修复。

| 标记注释 | 作用 |
|---------|------|
| `C NEEDS_FNO_AUTOMATIC` | Fortran 编译加 `-fno-automatic`（gfortran）/ `-save`（ifort）；alforce pipeline 加 `--fno-automatic` |
| `C NEEDS_NO_PREPROCESS` | `Fortran_PREPROCESS OFF`（Hollerith 常量跨续行） |
| `C NEEDS_FIXED_FORMAT` | `-ffixed-form` / `-fixed`（.f90 使用定长格式特性） |
| `C NEEDS_NO_IMPLICIT_SAVE` | `-fautomatic` 覆盖（PURE 与 `-fno-automatic` 冲突） |

⚠️ **`-fno-automatic` 陷阱（假 DIFF 最常见原因）：** 提取工具
`scripts_v2/util/verify_gap.sh` 的 FFLAGS **全局含** `-fno-automatic`（第 14 行），
而测试套件 `FORT_BASE` **不含**（提交 71fbdc21 移除全局 flag，改为 per-test
标记机制）。`-fno-automatic` 使局部存储成为 static 并被零初始化；缺它时未初始化
局部变量 / EQUIVALENCE 组是栈垃圾（UB）。因此"读取未初始化存储"的案例在两者间
行为不同：verify_gap.sh 下参考输出确定为零（看似 PASS），测试套件下参考输出随机
垃圾 → 永久 DIFF（实例：gap_equiv_scalar_array_overlay）。

**判定：** 用带与不带 `-fno-automatic` 分别编译精简后的 Fortran 并运行，
若输出不同 → 案例依赖该参数 → **必须加 `C NEEDS_FNO_AUTOMATIC`**。
需要加的情形：读取未初始化局部变量/数组、EQUIVALENCE 组存储未写先读、
跨调用隐式 SAVE 累积。提交前对照 `tests/cmake/alforce_test.cmake` 确认套件实际 flags。

**验证必须走测试套件入口，不能用 verify_gap.sh 作最终判定**（flags 与套件不一致）：

```bash
python3 scripts_v2/test.py run --filter gap_<原因描述> 2>&1 | grep -E 'FAIL|DIFF'
```

若套件显示 PASS（或无法归因的 DIFF），先复查标记，再判定案例无效。

**选择最便宜的测试格式。** 并非所有差距都需要完整的 e2e 测试（构建 + 运行 + diff）。
按 [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) 中的**格式阶梯**从最便宜的格式开始：

1. 能否在 **Python 层**断言？（pipeline/CppIR/emitter 输出检查）→ 单元测试 `tests/unit/test_*.py`
2. 错误是否在**生成的 C++ 文本**上可见？（如 `F2C_COMMON(...)` 绑定顺序、缺失符号、多余的模式）→ `tests/codegen_check/<name>.f` + `C CODEGEN_CHECK` + `C CHECK:` 断言（无需 g++/运行，`f2c_check.py` grep 生成文本）
3. 只有构建错误、崩溃或输出 diff 且**无法化简为代码生成层面症状**时，才走 e2e_single / e2e_multi。

运行时 DIFF 往往能化简为代码生成层面症状：先检查生成的 C++——如果发出的代码本身就错，
codegen_check 或单元测试更便宜且同样有决定性。

遵循与 `f2c-error-to-test` 相同的**有效性标准**（按所选格式，参见[合法测试案例](#什么是合法的最小测试案例)）。

**对于单文件案例**（差距隔离在一个 `.f` 文件中）：

```fortran
C gap_<原因描述>.f — 来源: benchmarks/NASTRAN-95/source/<dir>/<stem>.f
C <此处按需加构建参数标记，如 NEEDS_FNO_AUTOMATIC — 见步骤 4 第 0 步>
C 生产周期: <stem>  失败: <BUILD_FAIL|DIFF>
C Fortran:   通过 (编译并运行)
C alforce:   失败 (<failure_mode>)
      PROGRAM GAP_<原因描述>
      <提取的声明和逻辑>
      PRINT *, <结果>
      END
```

**命名规则：** 文件名/目录名必须保留 `gap_` 前缀（单元测试为 `test_gap_` 前缀），
前缀之后根据复现的错误原因取简短、有意义的描述性名字（如 `gap_common_member_order.f`、
`gap_implicit_type_conflict.f`），**禁止用 stem 作名字**（`gap_<stem>` 不允许）。
同一原因已有同名案例时依次递增 `_2`、`_3`。

直接放在 `tests/e2e_single/gap_<原因描述>.f` 中（或按格式阶梯放入
`tests/unit/test_gap_<原因描述>.py` / `tests/codegen_check/gap_<原因描述>.f` /
`tests/e2e_multi/gap_<原因描述>/`）。

**对于多文件案例**（跨文件交互、COMMON 块副作用）：

创建 `tests/e2e_multi/gap_<原因描述>/` 包含：
- `CMakeLists.txt`——**模仿** `tests/gap_cross_file_var/CMakeLists.txt`
- `f2c_convert.txt`——列出要转换为 C++ 的 `.f` 文件
- 多个 `.f` 文件——复现该差距的最小集合
- `README.md`——解释跨文件关系以及为什么需要多文件

> ⛔ **禁止"只转生产者、不转消费者"的 gap。** 分层的全部意义是 consumer 先转、
> producer(module)后转:module 只有在它的**所有** consumer 都转 C++ 成功后,才允许
> 被转成 C++。因此 **gap 测试绝不允许把 `f2c_convert.txt` 只写一个 MODULE producer
> 而把它的 consumer 留在 Fortran**——那违反分层,需要一个不存在的 stub `.mod` 兜底,
> 且必然导致 mixed 构建的接口污染(`ambiguous` / `no IMPLICIT type`)。
>
> 合法形态只有两种:
> - **producer 及其全部 consumer 闭包一起转换**(multi-file,`f2c_convert.txt` 列出
>   producer + 传递闭包消费者),或
> - **案例完全不涉及"module 单转 + Fortran consumer 共存"**(如单文件、纯跨文件 CALL)。
>
> 若一个案例需要"module 转 C++ 但 consumer 仍 Fortran"才能复现,说明真正的问题是
> **分层没有先转 consumer**,应该修流程/测试形态,而不是生成一个依赖 stub 的 gap。

**多文件 CMakeLists.txt 的关键点：**
```cmake
include(../cmake/alforce_test.cmake)
# ... 遵循 tests/gap_cross_file_var/ 的精确模式
```
顶层的 `tests/CMakeLists.txt` 已经为所有子目录添加了 `add_subdirectory()`。
如果你的新目录没有被识别，检查它是否在 `.gitignore` 中，然后重新运行 cmake 配置。

### 步骤 4b — 生产兄弟扫描（提取端的类级贡献）

最小案例复现的是**一个**生产实例。形状特判的代理修复只对这一个实例生效，而
它能否被识破，取决于测试里是否带了**同类构造的其他真实实例**。提取端能做、
且不依赖根因知识的类级贡献，就是**生产兄弟扫描**：

1. **找同一构造**：识别失败根因所在的语法/语义模式（COMMON 布局、切片实参、
   ENTRY、CHARACTER 隐藏长度、EQUIVALENCE 组……）。这个模式在缩减时已经看到过。
2. **在生产源码里搜兄弟**：对触发失败的 stem 所在家族及关联目录
   （`benchmarks/NASTRAN-95/source/` 同目录、同构造的其他调用点/声明点）grep
   同一模式，列出真实存在的其他实例。
3. **只提取当前也失败的兄弟**：对每个兄弟运行 alforce——
   - 也失败 → 提取为变体（同一 `e2e_multi/` 目录多文件，或 `_2`/`_3` 递增），
     与主案例一起提交；
   - 已通过 → 不提取（它不是 gap；全量回归已覆盖，且代理修复也未必会让它失败）。
4. **价值**：变体是**生产里真实存在**的兄弟，不是凭空构造的——一个只处理主案例
   形状的代理修复，会在真实兄弟实例上当场失败，从而被本 gap 周期拦下，而不是
   拖到下一个 EDD cycle 才暴露。

无真实兄弟时跳过，不影响案例合法性。判别**轴**的选择（哪条变异才是判别轴）是
修复者定位根因后的职责（AGENTS.md §5），不由提取端承担。

### 步骤 5 — 验证并提交

```bash
# 1. Fortran 在全部 4 个套件配置下编译+运行（exit 0、自检 PASS、stderr 为空）
#    命令模板见 f2c-error-to-test 的 4-Config Fortran Baseline；任一配置失败 → 案例不合法
# 2. alforce 流水线——必须 FAIL（测试套件入口，非 verify_gap.sh）
python3 scripts_v2/test.py run --filter gap_<原因描述> 2>&1 | grep -E 'FAIL|DIFF'
```

只有步骤 1 的 **4 个配置全部通过** 且步骤 2 的 alforce 失败，案例才合法。
任一 Fortran 配置编译失败 / 自检 FAIL / stderr 有噪音（如 gfortran
`IEEE_DENORMAL`）→ 案例不合法，重新设计（用编译器无关的断言表达同一语义，
绝不以编译器浮点环境差异作为验证手段）。

如果两者都通过（Fortran 通过 ✓，alforce 失败 ✗），**立即停止，不要再细化**，
把案例文件**保持为未跟踪（untracked）状态**留在 `tests/` 下，交给脚本验证并提交
（edd --fix 的 `et_collect_tests` 收集 → `et_verify_*` 验证 → `et_commit` 提交 → 注册
`todo_v2.yml`）。

> ⚠️ **agent 严禁执行任何 git 写操作**（`git add` / `git commit` / `git rm` 一律禁止）。
> `et_collect_tests` 只收集**未跟踪**的 `tests/` 新文件——如果 agent 自己 commit 了，
> 文件变成已跟踪，脚本收集不到任何案例，会判定"无测试文件"并把本轮弃用重试
> （表现为 edd 循环反复"第 N 次尝试"）。提交由脚本 `et_commit` 完成，作者会带
> `/agent` 后缀；agent 提交则作者是裸 `Lurker`，二者可区分。

然后交给 `alforce-tdd` 修复 `src/`。

---

## 什么是合法的最小测试案例

**合法性标准按所选格式而定。** 格式由 `f2c-error-to-test` 的阶梯决定（单元测试 /
`codegen_check` / e2e_single / e2e_multi），各自的完整标准见
[`f2c-error-to-test`](../f2c-error-to-test/SKILL.md)。下面第 1–2 条适用于 e2e 格式；
codegen_check 用 `C CODEGEN_CHECK` + `C CHECK:` 断言，单元测试用 pytest 断言。

| # | 标准 | 检查方法 |
|---|------|---------|
| 1 | Fortran 在 **全部 4 个套件配置**（gfortran/ifort × i4/i8）下编译并运行 | 每个配置编译+运行：exit 0、自检 PASS、**stderr 为空**（命令见 [`f2c-error-to-test` 的 4-Config Fortran Baseline](../f2c-error-to-test/SKILL.md#4-config-fortran-baseline-mandatory-for-e2e)） |
| 2 | 输出包含自检 | stdout 包含通过/失败指示或参考值 |
| 3 | alforce 在某处失败 | `python3 scripts_v2/test.py run --filter <name>` 显示 FAIL 或 DIFF |
| 4 | 独立或连贯的多文件 | 单个带 `PROGRAM` 的 `.f`，或带 CMakeLists.txt 的目录 |
| 5 | 溯源注释 | 头部标识原始的 NASTRAN 源文件和失败模式 |
| 6 | 已提交 | 由脚本提交：agent 保持文件**未跟踪**，`et_commit` 会 `git add` + `git commit`（作者带 `/agent` 后缀）。agent 自己 commit 反而会被 `et_collect_tests` 判定无案例 |
| 7 | 根本原因注释 | 如果已知根本原因，在 `.f` 测试文件中写为注释，以减少 `alforce-tdd` 的工作 |

**如果第一次尝试的最小案例满足标准 1–5，立即停止并保持文件未跟踪。**
不要进一步细化，不要自己 git commit。一个会让 alforce 失败的案例本身就具有
独立价值；脚本会完成收集、验证与提交。

---

## 常见生产循环失败模式

| 症状 | 可能原因 | 调查方法 |
|------|---------|---------|
| `BUILD_FAIL` — 缺少符号 | 生成的 C++ 引用了未声明的标识符 | 检查 Fortran 源文件中的隐式类型、跨文件 EXTERNAL |
| `DIFF` — 输出中多余行 | C++ 写了额外的 `[f2c]` 调试信息或页面布局不同 | 比较原始输出；检查 I/O 格式化差异 |
| `DIFF` — 行偏移（如 BANDIT） | 由数值敏感性导致的多余/缺失 BANDIT 迭代 | 这是 gfortran 的已知问题，不是 alforce 的问题——重新运行基准测试 |
| `DIFF` — 数值不同 | 类型不匹配（REAL*4 vs REAL*8）、提升或精度 | 检查 `-i8`/`-r8` 标志；比较 Fortran 与 C++ 的类型大小 |
| `DIFF` — 不调用该 stem 的基准测试 | 副作用：COMMON 布局、`.init_array`、符号介入 | 比较 Fortran `.o` 与 C++ `.o` 的 `nm`；需要多文件测试 |
| `DIFF` — 仅当 ≥2 个特定 stem 都是 `.cpp` 时才失败 | 跨周期耦合：当前 `.cpp` + 之前 `.cpp` 交互 | 用二分法找到耦合伙伴；用两个 stem 创建多文件测试 |
| `CRASHED` — 二进制文件在启动或执行早期崩溃 | 不同 `.cpp` 文件之间的 COMMON 块变量类型不匹配：由于 IMPLICIT 规则，同一个 COMMON 变量在不同文件中具有不同类型（例如 `/BLANK/ ZCOM` 在一个文件中是 INTEGER，在另一个文件中是 REAL）。每个 `.cpp` 生成一个弱 `char blockname_[SIZE]`——链接器选择一个缓冲区，但访问大小不同 → 内存损坏。 | 比较共享该 COMMON 块的所有 PASS stem 中的 `COMMON /name/ var1, var2` 声明。检查 IMPLICIT INTEGER 与默认 REAL 类型。在二进制文件上运行 `nm` 以确认是单个弱定义。无法通过单文件/多文件测试单独复现——需要大约 10+ 个 `.cpp` 文件的完整组合，所有这些文件都声明了重叠的 COMMON 块。修复：确保所有文件对同一个 COMMON 变量的类型一致。 |
| `DIFF` / `BUILD_FAIL` — TDD 修改 alforce 后 EDD 的 stem 回归（之前 PASS 变 FAIL） | 最近的 TDD 循环对 `src/` 的修复改变了转换行为，导致该 stem 重新生成的 `.cpp` 行为变化 | **阅读 `tddlog/*` 中对应时间段的日志**，确认是哪次 `src/` 修改引起的（`tdd_*.log` 记录了修复过程与回归结果）；用 `git log` 定位该 fix commit，必要时回滚或缩小范围 |
| 任何 FAIL（BUILD_FAIL / DIFF / CRASHED / TIMEOUT） | 协议驱动的构建（`builder_seam` → `generic_builder`）与验收机制（`bench_suite.py`）经过大量检验，不大可能出现构建/测试本身的问题 | **不要优先排查构建/测试工具**——问题基本出在 alforce 本身（lexer/parser/passes/lowering/runtime）；直接聚焦当前 stem 的 `.f`→`.cpp` 转换与生成的 `.cpp` 行为 |

---

## 提取策略（逐级尝试，严禁放弃）

如果简单的单文件提取后测试通过了（无 DIFF/FAIL），说明需要更复杂的手段，
必须按以下顺序逐级升级，绝对禁止删除文件声称「无法提取」：

1. **精简 Fortran 源文件** → 只保留触发 bug 的语法结构
2. **如果精简后测试 PASS（不再触发 bug）**，说明删掉了关键部分 → 找回被删的部分，更谨慎地删
3. **如果单文件无法触发，检查是否有跨文件依赖（COMMON、INCLUDE、USE 等）**
   → 创建 `tests/e2e_multi/gap_<原因描述>/` 目录，包含所有相关文件 + CMakeLists.txt + f2c_convert.txt
   → 参见 `tests/multi_*` 目录了解多文件测试案例的格式
4. **如果以上均失败，直接将完整的原始 Fortran 源文件复制到 `tests/e2e_single/gap_<原因描述>.f`**，去掉call等和其他文件关联的语句（用continue代替），写一个简单的 `PROGRAM` 包裹起来，看是否能复现 bug
5. **如果完整原文件测试也 PASS（与 edd loop 结果矛盾）**，说明 bug 是跨 stem 交互造成的
   → 创建多文件测试案例，包含这个 stem 和所有依赖的其他 stem 源文件
6. **如果多文件测试仍然 PASS**，说明需要完整的项目上下文（COMMON 块跨 10+ 文件的累积交互）。
   使用以下方法创建临时构建环境，只转换当前 stem，其他 stem 保持 Fortran，验证 crash 是否复现：
   ```bash
   # 1. 从原始 f2c_state.json 创建一个临时副本，只标记目标 stem 为 TODO
   python3 -c "
   import json, shutil, os, sys
   stem = sys.argv[1]
   src = 'build_nastran/f2c_state.json'
   dst = '/tmp/f2c_state_isolated.json'
   state = json.load(open(src))
   # 将所有 stem 设置为 TODO，除了当前 stem 保持 TODO
   for s in state.get('stem_status', {}):
      state['stem_status'][s] = 'TODO'
   json.dump(state, open(dst, 'w'))
   print(f'已创建 {dst}，所有 stem 重置为 TODO')
   " '$stem'

   # 2. 构建纯 Fortran 基线，确认不转换任何文件时 benchmark 全 PASS
   python3 scripts_v2/edd/generic_builder.py \
       --config f2c_nastran95.json \
       --f2c-state /tmp/f2c_state_isolated.json \
       -b /tmp/isolated_build

   # 3. 将 f2c_state 改回只对目标 stem 标记 PASS
   python3 -c "
   import json
   stem = '$stem'
   state = json.load(open('/tmp/f2c_state_isolated.json'))
   for s in state.get('stem_status', {}):
      state['stem_status'][s] = 'TODO'
   # 将所有 PASS stem（除了目标 stem）标记为 PASS
   # （从原始 f2c_state.json 中读取哪些是 PASS）
   orig = json.load(open('build_nastran/f2c_state.json'))
   for s in orig.get('stem_status', {}):
      if orig['stem_status'][s] == 'PASS':
          state['stem_status'][s] = 'PASS'
   json.dump(state, open('/tmp/f2c_state_isolated.json', 'w'))
   "

   # 4. 用临时 config 运行 edd loop，只处理目标 stem
   # 先创建临时 config
   python3 -c "
   import json
   cfg = json.load(open('f2c_nastran95.json'))
   cfg['target_dir'] = '/tmp/isolated_build'
   cfg['f2c_state'] = '/tmp/f2c_state_isolated.json'
   json.dump(cfg, open('/tmp/isolated_cfg.json', 'w'))
   "

   # 5. 运行：构建 + benchmark（只用临时导出副本，不触碰 state.db）
   python3 scripts_v2/edd/generic_builder.py \
       --config /tmp/isolated_cfg.json \
       --f2c-state /tmp/f2c_state_isolated.json \
       -b /tmp/isolated_build
   ```
   如果隔离构建中 crash 消失，说明是跨文件累积交互；如果 crash 仍然出现，说明问题出在目标 stem 自身的 COMMON 声明与其他 PASS stem 生成的 `.cpp` 文件之间的符号冲突。

⚡ **核心原则：ANY test case is better than NO test case。**
即使不是最「最小」的，完整原文件作为测试案例也有价值。绝不删除！

---

## 相关技能

| 技能 | 用途 |
|------|------|
| [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) | 通用差距提取（不限于 edd loop） |
| [`alforce-tdd`](../alforce-tdd/SKILL.md) | 下一步：修复 alforce 使此测试通过 |
| [`edd-loop`](../edd-loop/SKILL.md) | 在 FAIL 时调用此技能的外层循环 |
| [`onboard-corpus`](../onboard-corpus/SKILL.md) | 语料的验收计划：跑法与判据的唯一描述 |
| [`onboard-corpus`](../onboard-corpus/SKILL.md) | 语料的私有协议：构建的唯一描述 |

## Module .mod pollution guard

涉及 `module ... end module` 的测试案例，编译验证 Fortran 时编译器会在**当前
工作目录**（即测试源目录）生成 `.mod` 编译产物。这些 `.mod` **绝不允许留在
测试源目录，更不能被提交**（`.gitignore` 的 `*.mod` 只挡未跟踪文件，一旦被
`git add` 跟踪后即失效）：

- **编译验证显式隔离 `.mod` 输出**：gfortran / ifort 都用 `-J <临时目录>`
  把 `.mod` 写到独立目录，与测试源目录隔离（命令模板见
  [`f2c-error-to-test` 的 Module .mod 约束](../f2c-error-to-test/SKILL.md#module-mod-pollution-guard)）。
- **验证后清理**：删除临时 `.mod` 目录，确认测试源目录下无任何 `.mod` 残留
  （`git status` 不应出现 `.mod`）。
- **提交排除 `.mod`**：`git add` 只加 `.f`/`.f90`/`CMakeLists.txt`/
  `f2c_convert.txt`；目录式 `git add <dir>` 前先 `git status` 确认目录内无 `.mod`
  （et_commit 模块同样适用）。

> 反面案例：`gap_module_use_derived_type_transitive` 误提交 gfortran i4 的
> `types_mod.mod`/`desc_mod.mod`，陈旧 `.mod` 被 `-I` 优先拾取，导致派生类型
> LOGICAL 4↔8 字节布局错位，gfortran i8 配置永久 DIFF。

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。

## 白盒优先与防空转纪律 (White-box First)

- **前 5 步先读报错源码**：对 `F2C_FAIL` 或可复现编译/转译错误，优先读取 `.f2c_work/parse.json`、`generate.json` 与 `src/alforce/` 中抛出对应诊断的源码，配合单次内存探针确认触发条件，再按语义手写最小复现。
- **禁止盲跑多轮黑盒 `ddmin` 或 Bash 循环批跑 `run_pipeline.py`**：禁止未先定位发射逻辑就在大文件（尤其是语料原 `.F`/`.inc` 切片）上用双层/批量循环串行反复调用 `run_pipeline.py` 做黑盒扫表，也禁止在 `/tmp` 堆砌后台并发缩减脚本；对 `BUILD_FAIL` 等生成代码结构性问题，应先对照生成 `.h`/`.cpp` 定位对应 `src/alforce/` 发射点，再以 2–3 次假设驱动的小步验证收口。
- **伴随头文件命名规范**：`e2e_single` / `codegen_check` 若需 `#include` 辅助头文件，头文件必须同样以 `gap_` 前缀命名（如 `gap_<name>.inc` / `.h`），否则请放入 `tests/e2e_multi/gap_<name>/` 目录，避免被校验器拒绝或遗漏提交。
- **遇到非确定性立即排查 `PYTHONHASHSEED` / 预算**：同输入结果飘移时立刻停下 `ddmin`，直接核对 hash seed、遍历顺序或 solver 预算并固化复现条件。
