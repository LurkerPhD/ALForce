# CRASHED 诊断与 DIFF 核查规程

## 步骤 3b — CRASHED 诊断（优先于 DIFF 分析）

**CRASHED 表示二进制在运行过程中崩溃（段错误、异常终止等），输出为空或不完整。**
遇到 CRASHED 时，**第一反应永远是 gdb backtrace**，不要猜原因。

```bash
# 用 benchmark 的环境运行 gdb 获取崩溃回溯（按语料 verification_plan / 环境变量准备工作目录）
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
     '-ex', f'set environment NASTRANCFG {work_dir / \"nastran.nml\"}',
     '-ex', 'run',
     '-ex', 'bt',
     '-ex', 'bt full',
     '--args', exe, '<INP_FILE>'],
    cwd=str(work_dir), capture_output=True, text=True, timeout=15, env=env
)
for line in (result.stdout + result.stderr).split(chr(10)):
    if any(kw in line for kw in ['Signal', 'signal', 'SIGSEGV', 'SIGABRT', '#0 ', '#1 ', 'in ', 'at ']):
        print(line)
"
```

**backtrace 分析原则：**
1. **看调用链** — 崩溃的函数是否在当前 stem 的调用链中？如果不是（例如崩在 `mesage` 而当前 stem 是 `xcsa`），说明是**副作用**问题（COMMON 布局、静态初始化顺序等）。
2. **看崩溃指令** — 寄存器值能揭示问题：如 `rax=0x20202020`（4 个空格）说明 Hollerith DATA 初始化值被覆盖为零。

---

## 步骤 3c — 基准测试 DIFF

`.cpp` 翻译编译通过，但产生了**与 Fortran 参考版本不同的输出**。

**先判定：diff 是否疑似对 ULP 敏感的数值噪声 / 派生索引差异（交由人工与 `configs/config.json` `NOISE_SUSPECTED` 分支裁决，严禁提取端私自修改 diff 规则或放宽容差）**

提取 Agent **不得**私自修改 `compare.py`、验收计划容差或 `drop`/`mask` 规则。怀疑属于噪声时，按下面步骤取证后输出 `NOISE_SUSPECTED` 及证据并停止：

1. **精确逐字段分析 diff 行**（不是笼统看整行）。把 diff 行按字段拆开，记录每个字段的相对差和**绝对量级**。
2. **分类字段**，区分：
   - **真实物理量**（位移、应力主值、应变分量、von Mises 等）——相对差大且绝对量级非近零 → 可能是真实转换缺陷，继续提取复现案例。
   - **近零物理量**（绝对值 `~1e-6` 或更小）——可能属于近零数值伪影。
   - **派生输出**（主应力角度 `atan2`、载荷工况编号 LC、极值索引）——可能对 1 ULP 敏感。
3. **验证参考端稳定性**：检查纯 Fortran 参考构建（`origin_release`）与自身对比无非确定性飘移，核实主物理量差异是否在参考容差内。
4. **交付证据并停止**：若确认满足以上证据且无法归结为转换语义错误，按 `configs/config.json` `error_to_test` 模板要求**报告 `NOISE_SUSPECTED` 并附上逐字段证据后停止**。

**常规 DIFF 排查流程：**
1. 从日志中确定**哪些基准测试**失败，读取结果目录中的对比差异。
2. 确定差异类型：**数值型**（类型/提升/表达式顺序）、**行偏移**（I/O/控制流）、或**崩溃**（内存/ABI）。
3. 检查**调用图**与当前/`.cpp` 共享的 COMMON / MODULE 依赖。
4. 如果基准测试没有调用失败 stem 的函数 → 副作用（比较 `.o` 的 `nm` / `objdump`：多余符号、`C` vs `U`、`.init_array`），构建多文件案例。
5. 如果疑似**跨周期耦合**（当前 `.cpp` + 先验 `PASS` 的 `.cpp` 交互）→ 跳转 [`isolation-and-coupling.md`](isolation-and-coupling.md) 做隔离对照实验。
6. 提取最小复现程序时跳转 [`case-construction.md`](case-construction.md) 与 [`../../f2c-error-to-test/references/markers-and-baseline.md`](../../f2c-error-to-test/references/markers-and-baseline.md)。
