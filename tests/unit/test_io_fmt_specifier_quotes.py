"""`FMT=` 的字符字面量必须像位置形式一样还原 Fortran 的双写引号 `''`。

语料事实（edd 门禁 TEST 5：`ctest`/`dtest`/`stest` 及其 `_64` 共 6 个进程
100% CPU 空转，`ctest.out` 里出现乱码 `y^AS12.6,0`）：

`alahd.f:154` 的隐式格式 WRITE

```fortran
WRITE( IOUNIT, FMT = '( '' Matrix types:'' )' )
```

本该打印 ` Matrix types:`，deepf2c 却发射

```cpp
f2c::write(iounit, "( '' Matrix types:'' )", f2c::literal);
```

—— 字面量里的 `''` **从未被还原成单引号**，运行期的格式解析器于是把
`''` 读成"空字符串字面量"，把后面的 ` Test ratios:` 当成**格式描述符**
逐字符解析（`T`=`TR`、`E`+`S`=`ES`…），产出乱码标记。

**同一个 WRITE 写成位置形式就是对的**：

| 写法 | 路径 | `io.fmt` 存什么 |
|---|---|---|
| `WRITE(u,'( '' X'' )')` | `parser.py:5523` 保留原值 | `'( '' X'' )'` → io_hir 解码 ✓ |
| `WRITE(u, FMT='( '' X'' )')` | `parser.py:5651-5653` `strip("'\"")` | `( '' X'' )` → 解码前提被破坏 ✗ |

根因是 `parser.py` 的 `FMT=` 分支只 `strip("'\"")` 剥外层引号（而且是按
**字符集**剥，不是恰好一对外层引号），使 `io_hir.py:274` 的
`if clean.startswith("'") and clean.endswith("'")` 永不成立 —— 解码逻辑本身
没错，是**前提被上游破坏**。

**Fortran 的双写引号语义（已用 gfortran 实测钉死）**：

* `'( '' X'' )'` —— 里面的 `''` 各折成一个 `'`，**是格式串里字面量的一部分**；
* `'( '' It''''s here'' )'` —— 合法，打印 ` It's here`（`''''` 折成 `''`）；
* `'( '' It''s here'' )'` —— gfortran **拒绝**（`''` 折成 `'` 把字面量提前
  闭合，报 "Unexpected end of format string"）。

本文件断言：
1. **一致**：`FMT=` 与位置形式对同一个程序必须产出**逐字符相同**的格式串；
2. **不是残留**：`''` 必须已被折成 `'`（不能原样留着让运行期去猜）；
3. **语义**：两条路径与 gfortran 的输出逐字符一致（整段比对，不是取子串）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 每个 FMT= 语句都紧挨着放一条**位置形式**的同一语句：两条路径可以直接
# 比对，而且任一条回归都看得见（不会互相掩盖）。
PROG = """\
      PROGRAM P
      IMPLICIT NONE
      INTEGER IOUNIT
      IOUNIT = 6
      WRITE( IOUNIT, FMT = '( '' Test ratios:'' )' )
      WRITE( IOUNIT,     '( '' Test ratios:'' )' )
      WRITE( IOUNIT, FMT = '( '' It''''s here'' )' )
      WRITE( IOUNIT,     '( '' It''''s here'' )' )
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path: Path):
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True, exist_ok=True)
    (src / "p.f").write_text(PROG)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/p.cpp"))
    assert cpp, ("no .cpp emitted:\n" + (r.stdout or "")[-1200:]
                 + (r.stderr or "")[-400:])
    return out, cpp[0]


def _write_formats(cpp: Path) -> list:
    return [ln.strip() for ln in cpp.read_text().splitlines()
            if "f2c::write(" in ln]


def test_fmt_specifier_matches_the_positional_form(tmp_path):
    """红线：`FMT=` 与位置形式产出**同一个**格式串（逐字符）。"""
    _, cpp = _convert(tmp_path)
    lines = _write_formats(cpp)
    assert len(lines) == 4, "expected 4 writes:\n" + "\n".join(lines)
    fmt_a, pos_a, fmt_b, pos_b = lines

    assert fmt_a == pos_a, (
        "`FMT=` 与位置形式产出的格式串不同 —— `FMT=` 的 `''` 没被还原，\n"
        "运行期会把字面量当格式描述符解析并吐乱码：\n"
        f"  FMT= : {fmt_a}\n  位置 : {pos_a}")
    assert "' Test ratios:'" in fmt_a, (
        "`''` 没有折成 `'`：\n  " + fmt_a)
    assert "''" not in fmt_a, (
        "仍残留未还原的双写引号：\n  " + fmt_a)

    assert fmt_b == pos_b, (
        "内嵌引号的 `FMT=`/位置两条路径不一致：\n"
        f"  FMT= : {fmt_b}\n  位置 : {pos_b}")


def test_fmt_specifier_decodes_an_embedded_quote(tmp_path):
    """边界：`''''` 按 Fortran 语义折成两个引号（不是原样残留）。"""
    _, cpp = _convert(tmp_path)
    fmt_b = _write_formats(cpp)[2]
    # `''''` -> `''`: one folded pair survives, and the format parser folds
    # that pair once more at run time into the single `'` gfortran prints.
    assert "''''" not in fmt_b, (
        "四个引号原样残留（一次都没折）：\n  " + fmt_b)
    assert fmt_b.count("''") == 1, (
        "`''''` 应折成恰好一对引号：\n  " + fmt_b)


@pytest.mark.skipif(subprocess.run(["which", "gfortran"],
                                   capture_output=True).returncode != 0,
                    reason="needs gfortran")
def test_against_gfortran_output(tmp_path):
    """语义红线：四条 WRITE 的输出必须与 gfortran 逐字符一致。"""
    f = tmp_path / "p.f"
    f.write_text(PROG)
    ref = tmp_path / "ref"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, ("gfortran 拒绝了夹具（夹具本身不合法）：\n"
                               + r.stderr[:800])
    want = _run([str(ref)])
    assert want.returncode == 0, want.stderr[:400]
    assert " Test ratios:" in want.stdout, ("gfortran 基准不对：" + repr(want.stdout))

    out, cpp = _convert(tmp_path)
    gen = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(ROOT / "src"), str(cpp), "-o", str(gen), "-lpthread"])
    assert r.returncode == 0, r.stderr[:1500]
    got = _run([str(gen)])
    assert got.returncode == 0, got.stderr[:400]
    # Compare the WHOLE output, not a substring: the fixture contains both
    # spellings, so `" Test ratios:" in stdout` is satisfied by the (already
    # correct) positional line and would let the broken FMT= one pass.
    assert got.stdout.split() == want.stdout.split(), (
        "输出与 gfortran 不一致（`FMT=` 那条把字面量当成了格式描述符）：\n"
        f"  gfortran : {want.stdout!r}\n  deepf2c  : {got.stdout!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
