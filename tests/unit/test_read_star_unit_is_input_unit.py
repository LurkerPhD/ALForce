"""`READ(*,*)` 的 `*` 是**单元**，对 READ 来说是 5（stdin），不是 6。

语料事实：`TESTING/EIG/{c,z,d,s}chkdmd.f90`（4 个文件）用

```fortran
      WRITE(*,*) 'M = '
      READ(*,*) M
      WRITE(*,*) M
```

这是**真的从 stdin 要输入**的测试驱动（gfortran 下会等你敲 M、N）。

**`*` 在两个位置含义不同**（F2018 12.5.6.2）：单元位置的 `*` 对**输入**语句
表示 `INPUT_UNIT`，对**输出**语句表示 `OUTPUT_UNIT`。deepf2c 的运行期把这两个
单位命名为 `f2c::input_unit = 5` / `f2c::output_unit = 6`（`io.h:41`），
`ISO_FORTRAN_ENV` 的 `INPUT_UNIT`/`OUTPUT_UNIT` 也映射到它们
（`intrinsics.py`）—— 也就是说"权威"早就在，只是单元位置的 `*` 没去问它。

实测（同一程序，stdin 给 `1 2 3`，三行对照）：

```
源                     gfortran                deepf2c
READ(*,*) A    →   A=1（读 stdin）      A=0（读了 stdout，什么都没读到）
READ *,  B     →   B=2（读 stdin）      B=0（另见：列表也被丢了，R53）
READ(5,*) C    →   C=3（读 stdin）      C=1（正确）
WRITE(*,*) A,B,C →  1 2 3               0 0 1
```

`READ(5,*)` 对、`READ(*,*)` 错 —— 差别只在 `*` 的解析，这正是要钉的点。

本文件断言：
1. **发射**：`READ(*,*)` 发射单元 5，`WRITE(*,*)` 仍发射单元 6（反向红线）；
2. **运行**：`READ(*,*)` 真的从 stdin 读到值，与 gfortran 逐值一致。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 三个 READ 并列：只有把 `*` 和显式 5 放在一起，才能看出 `*` 被解析成了什么。
PROG = """\
      PROGRAM STARUNIT
      IMPLICIT NONE
      INTEGER A, B, C
      READ(*,*) A
      READ(5,*) B
      READ(*,*) C
      WRITE(*,*) A, B, C
      END
"""

STDIN = "1\n2\n3\n"


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path: Path):
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True, exist_ok=True)
    (src / "s.f").write_text(PROG)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/s.cpp"))
    assert cpp, ("no .cpp emitted:\n" + (r.stdout or "")[-1200:]
                 + (r.stderr or "")[-400:])
    return out, cpp[0]


def test_read_star_uses_the_input_unit(tmp_path):
    """发射红线：`READ(*,*)` → 5；`WRITE(*,*)` → 6（反向红线）。"""
    out, cpp = _convert(tmp_path)
    text = cpp.read_text()
    reads = [ln.strip() for ln in text.splitlines() if "f2c::read(" in ln]
    writes = [ln.strip() for ln in text.splitlines() if "f2c::write(" in ln]
    assert reads, "no f2c::read emitted:\n" + text[:600]
    assert writes, "no f2c::write emitted:\n" + text[:600]

    # 两条 `READ(*,*)` 必须是单元 5；中间那条 `READ(5,*)` 也应是 5。
    assert all("f2c::read(5)" in ln for ln in reads), (
        "`READ(*,*)` 的 `*` 是单元、对 READ 等价于 INPUT_UNIT(5)，"
        "不是 OUTPUT_UNIT(6) —— 发成 6 就是去读 stdout：\n"
        + "\n".join(reads))
    assert all("f2c::write(6)" in ln for ln in writes), (
        "反向红线：`WRITE(*,*)` 的 `*` 仍是 OUTPUT_UNIT(6)：\n"
        + "\n".join(writes))


@pytest.mark.skipif(subprocess.run(["which", "gfortran"],
                                   capture_output=True).returncode != 0,
                    reason="needs gfortran")
def test_read_star_actually_reads_stdin(tmp_path):
    """运行红线：`READ(*,*)` 真的从 stdin 取值，与 gfortran 逐值一致。"""
    f = tmp_path / "s.f"
    f.write_text(PROG)
    ref = tmp_path / "ref"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, r.stderr[:800]
    want = _run([str(ref)], input=STDIN)
    assert want.returncode == 0, want.stderr[:400]
    assert want.stdout.split() == ["1", "2", "3"], (
        "夹具本身没读对（gfortran 基准）：" + repr(want.stdout))

    out, cpp = _convert(tmp_path)
    gen = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(ROOT / "src"), str(cpp), "-o", str(gen), "-lpthread"])
    assert r.returncode == 0, r.stderr[:1500]
    got = _run([str(gen)], input=STDIN)
    assert got.returncode == 0, got.stderr[:400]
    assert got.stdout.split() == want.stdout.split(), (
        "`READ(*,*)` 没从 stdin 读到值：\n"
        f"  gfortran  {want.stdout!r}\n"
        f"  generated {got.stdout!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
