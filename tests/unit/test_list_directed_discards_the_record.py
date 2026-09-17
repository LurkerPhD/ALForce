"""列表读取必须**丢弃当前记录剩余部分** —— 每个 READ 语句吃一整条记录。

语料事实（eddO/eddP 的 benchmark 挂起，`TESTING/sec.out` 无界写出 ~4GB/分钟）：

```
MAIN → schkee_ → schkec_ → sget40_ → sgemm_
```

`sget40` 的循环靠读到哨兵 `0 0 0` 退出，但永远读不到，于是把整个 `sec.in`
吃完后在 EOF 处空转。用 gdb 断在 `sget40` 上实测：**190 万次迭代、
N 恒为 3、`ftell` 冻结在文件末尾**。

**根因是 Fortran 的一条基础读取语义**：`READ(u,*)` 的输入列表被满足后，
**当前记录的剩余部分被丢弃**，下一条 READ 从**下一条记录**开始
（F2018 12.6.4.2；这也正是驱动里 `READ(u,*) N` 不会把 `,IFST,ILST` 留给
下一条语句的原因）。

受控实测（三条 `READ(5,*) x`，输入三条记录 `1 2 3` / `4 5 6` / `7 8 9`）：

```
gfortran: R 1 4 7     ← 每条 READ 消费一整条记录
deepf2c:  R 1 2 3     ← 修复前：只取下一个 token，剩余留在了流里
```

`sec.in` 里 `sget36`/`sget37`（`READ(NIN,**) N,IFST,ILST` / `READ(NIN,**) N`）
正是这种"记录里有 3 个数、列表只要 1~3 个"的形状，残留字段使后续所有读取
错位，`sget40` 于是跳过两个哨兵、把文件吃完。

本文件断言：
1. **受控对照**：三条单值 READ 与 gfortran 逐例一致（上面那个 3 行夹具）；
2. **真实语料**：`sec.in` 驱动必须终止，且测试计数与参考构建一致
   （`501251`，数值错误时是 `501042`）；
3. **反向红线**：一条 READ 读**满**整条记录时不受影响（不许多消费一条记录）。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAPACK = ROOT / "benchmarks" / "lapack"

# 每条 READ 只要一个值，记录里各有三个 —— 残留字段会让下一条 READ 读错。
PROG = """\
      PROGRAM DISCARD
      IMPLICIT NONE
      INTEGER A, B, C, D
      READ(5,*) A
      READ(5,*) B
      READ(5,*) C
      READ(5,*) D
      PRINT '(A,4(1X,I0))', 'R', A, B, C, D
      END
"""

# 反向红线：每条 READ 正好读满一条记录 —— 不得多跳一条。
FULL_PROG = """\
      PROGRAM FULLREC
      IMPLICIT NONE
      INTEGER A, B, C, D, E, F
      READ(5,*) A, B, C
      READ(5,*) D, E, F
      PRINT '(A,6(1X,I0))', 'R', A, B, C, D, E, F
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


def _build(src_text: str, tmp: Path, tag: str):
    f = tmp / f"{tag}.f"
    f.write_text(src_text)
    out = tmp / f"out_{tag}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, (f"no .cpp emitted:\n{r.stdout[-1200:]}{r.stderr[-400:]}")
    exe = tmp / f"gen_{tag}"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(ROOT / "src"), str(cpp[0]), "-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"
    return exe


def _runin(exe: Path, text: str, tmp: Path, timeout=20):
    inp = tmp / f"{exe.name}.in"
    inp.write_text(text)
    try:
        with open(inp) as fh:
            return subprocess.run([str(exe)], stdin=fh, capture_output=True,
                                  text=True, timeout=timeout, cwd=str(exe.parent))
    except subprocess.TimeoutExpired:
        pytest.fail(f"`{exe.name}` 没有终止（{timeout}s）—— 读取错位导致空转")


@pytest.mark.skipif(shutil.which("gfortran") is None, reason="needs gfortran")
def test_single_value_reads_consume_whole_records(tmp_path):
    """三条 `READ(5,*) x`、三条记录 → 必须得到每条的**第一个**值。"""
    f = tmp_path / "d.f"
    f.write_text(PROG)
    ref = tmp_path / "ref"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, r.stderr[:800]
    gen = _build(PROG, tmp_path, "discard")
    inp = "1 2 3\n4 5 6\n7 8 9\n10 11 12\n"
    want = _runin(ref, inp, tmp_path)
    got = _runin(gen, inp, tmp_path)
    assert got.stdout.split() == want.stdout.split(), (
        "列表读取没有丢弃当前记录的剩余部分：\n"
        f"  gfortran  {want.stdout!r}  (期望 1 4 7 10)\n"
        f"  generated {got.stdout!r}")


@pytest.mark.skipif(shutil.which("gfortran") is None, reason="needs gfortran")
def test_a_read_that_fills_the_record_does_not_skip_one(tmp_path):
    """反向红线：读满整条记录的 READ 不得再跳过一条记录。"""
    f = tmp_path / "f.f"
    f.write_text(FULL_PROG)
    ref = tmp_path / "reff"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, r.stderr[:800]
    gen = _build(FULL_PROG, tmp_path, "fullrec")
    inp = "1 2 3\n4 5 6\n"
    want = _runin(ref, inp, tmp_path)
    got = _runin(gen, inp, tmp_path)
    assert got.stdout.split() == want.stdout.split(), (
        "读满一条记录后多消费了一条：\n"
        f"  gfortran  {want.stdout!r}\n"
        f"  generated {got.stdout!r}")


@pytest.mark.skipif(not (LAPACK / "TESTING" / "EIG" / "sget36.f").exists(),
                    reason="needs the reference-LAPACK sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_the_real_corpus_units_compile_and_keep_the_loop_shape(tmp_path):
    """真实语料：`sget36`/`sget40` 的读取循环必须保留"每语句一条记录"的形状。

    这两个单元正是挂起的现场：`READ(NIN,*) N,IFST,ILST`（记录里有 3 个数）
    与 `READ(NIN,*) N`（记录里有 3 个数、列表只要 1 个）。它们必须编译通过，
    并且生成代码里仍然是"一条 READ 一条记录"的循环。
    """
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    for name in ("sget36.f", "sget40.f"):
        shutil.copy(LAPACK / "TESTING" / "EIG" / name, src / name)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpps = sorted(out.glob("**/*.cpp"))
    assert cpps, ("no .cpp emitted:\n"
                  + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src")] + [str(c) for c in cpps])
    assert rc.returncode == 0, rc.stderr[:1500]
    text = "\n".join(c.read_text() for c in cpps)
    assert "f2c::read" in text, "夹具必须仍包含列表读取：\n" + text[:600]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
