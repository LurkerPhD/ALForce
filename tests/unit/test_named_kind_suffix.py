"""命名 KIND 后缀必须解析成数值 kind —— 否则机器参数按单精度算。

### 语料事实（edd 门禁 TEST 5：SVD 类 driver 早退，占检查缺口 79%）

`benchmarks/lapack/BLAS/SRC/dnrm2.f90:90`：

```fortran
integer, parameter :: wp = kind(1.d0)
real(wp), parameter :: tsml = real(radix(0._wp), wp)**ceiling((minexponent(0._wp)-1)*0.5_wp)
```

生成出来是**单精度**的机器参数：

```cpp
static f2c_i4 wp = f2c::kind(1.E0);          // wp 根本没折叠
static f2c_r8 tsml = 1.0842021724855044e-19; // 2^-63  ← 单精度
static f2c_r8 tbig = 4503599627370496.0;     // 2^52
static f2c_r8 ssml = 3.777893186295716e+22;  // 2^75
static f2c_r8 sbig = 1.3234889800848443e-23; // 2^-76
```

双精度应是 `2^-511 / 2^486 / 2^537 / 2^-538`。后果链条：

`tsml` 从 1e-154 变 1e-19 → 1e-200 这类小量被误判为"大数"、乘单精度的
`ssml=3.78e22` 后平方下溢为 0 → **`DNRM2` 在 1e-200 量级返回 0**（参考实
现返回 2.236e-200，两侧对拍实测）→ `DGEQP3` 的 QR 得到全零 R → `DGESVDQ`
返回垃圾 U/VT → `DDRVBD`/`ZDRVBD` 因 `INFO=2` 整体 `RETURN`
（`ddrvbd.f:829`）→ 一个 driver 少 74,100 次检查。

### 根因

`src/parser/_expr_mixin.py` 的 REAL/DOUBLE 字面量分支同时有三个缺陷：

1. `parts[0].replace("D","E")` **无条件**改写 —— `1.D0` 的文本变成 `1.E0`，
   "这是双精度"只剩 `lit_type` 一个载体，而下游（命名后缀解析、参数折叠）
   看的是**文本**；
2. 命名后缀只认硬编码的 `dp/r8/d/q/dk/rd/dble` 七个名字，`_wp`/`_sp` 这类
   **用户自己定义的 kind 常量**不在其中；
3. **从不把 kind 写进 `Literal`**（对比 INTEGER 分支明确传了 `kind=kind`）。

于是 `0._wp` 既拿不到 `wp` 的值，也没有任何数值 kind，回落到默认实数 kind=4。

语料里这类不可折叠的 `wp`/`sp`/`dp` 有 **44 个 / 22 个文件**。

本文件钉住三件**各自独立可失败**的事：
1. 命名后缀解析出的 kind 必须是 `kind(1.d0)` 的**值**（8），不是默认 4；
2. 反向红线：原本正确的 `_8`、`_4`、裸 `1.0`、`1.d0` 不许被带坏；
3. **同一形状的最小夹具**（原来单独转译的是 git-ignored 的
   ``benchmarks/lapack/BLAS/SRC/dnrm2.f90``）：`TSML` / `TBIG` 两个缩放常数
   必须是**双精度**的（`tsml` 约 1.49e-154，不是 1.08e-19）。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

_PROBE_SRC = """\
      SUBROUTINE KINDPROBE(A, B, C, D, E, F)
      INTEGER, PARAMETER :: WP = KIND(1.D0)
      INTEGER, PARAMETER :: SP = KIND(1.0)
      REAL(WP) :: A, B
      REAL(SP) :: C, D
      REAL     :: E, F
      A = 1.0E-200_WP
      B = 1.0_WP
      C = 1.0E-30_SP
      D = 1.0_SP
      E = 1.0_8
      F = 1.0_4
      END
"""

# `dnrm2.f90` 的两个缩放常数，逐字搬过来（其余部分与本性质无关）：命名 kind
# 后缀 `_wp` 必须解析成 `WP = KIND(1.D0)` 的值 8，参数折叠才是双精度的。
_CONST_SRC = """\
subroutine kindconst( a )
   implicit none
   integer, parameter :: wp = kind(1.d0)
   real(wp), parameter :: tsml = real(radix(0._wp), wp)**ceiling( &
       (minexponent(0._wp) - 1) * 0.5_wp)
   real(wp), parameter :: tbig = real(radix(0._wp), wp)**floor( &
       (maxexponent(0._wp) - digits(0._wp) + 1) * 0.5_wp)
   real(wp) :: a
   a = a + tsml + tbig
end subroutine kindconst
"""


def _transpile(out_dir: Path, *files: Path):
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         *[str(f) for f in files], "--to-step", "transpile",
         "-o", str(out_dir), "--quiet"],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (
        "转译失败：\n" + (r.stdout or "")[-3000:] + (r.stderr or "")[-3000:])
    return r


def _only(out_dir: Path, name: str) -> Path:
    hits = [p for p in out_dir.rglob(name)]
    assert len(hits) == 1, f"期望恰好一个 {name}，实测 {hits}"
    return hits[0]


def _assigns(cpp: Path) -> dict:
    """`{变量名: 赋值右侧原文}` —— 只看函数体里的简单赋值。"""
    out = {}
    for m in re.finditer(r"^\s*(\w+) = (.+);\s*$", cpp.read_text(), re.M):
        out.setdefault(m.group(1), m.group(2))
    return out


def test_a_named_kind_suffix_resolves_to_its_parameter_value(tmp_path):
    """红线：`1.0E-200_WP` 中 `WP = KIND(1.D0)` = 8，这个字面量必须是双精度。

    `_WP` 不在硬编码白名单里、kind 也没写进 Literal，于是它按默认实数
    （单精度）渲染成 `1.0E-200f` —— 1e-200 直接下溢成 0。
    """
    src = tmp_path / "kindprobe.f"
    src.write_text(_PROBE_SRC)
    out = tmp_path / "out"
    _transpile(out, src)
    got = _assigns(_only(out, "kindprobe.cpp"))

    assert got.get("a", "").endswith("f") is False, (
        f"`1.0E-200_WP` 渲染成了 {got.get('a')!r} —— 带 `f` 就是按单精度处理，"
        "1e-200 会下溢成 0。\n  `WP` = KIND(1.D0) = 8，命名后缀必须解析成 8。")
    assert got.get("b", "").endswith("f") is False, (
        f"`1.0_WP` 渲染成了 {got.get('b')!r}（不该是单精度）")


def test_explicit_and_default_kinds_are_untouched(tmp_path):
    """反向红线：`_SP`(=4) 仍要单精度，`_8`/`_4`/裸字面量都不能被带坏。

    `_SP` 的正确行为恰恰**就是**带 `f` —— 修命名后缀不能把 4 也变成 8。
    """
    src = tmp_path / "kindprobe.f"
    src.write_text(_PROBE_SRC)
    out = tmp_path / "out"
    _transpile(out, src)
    got = _assigns(_only(out, "kindprobe.cpp"))

    assert got.get("c", "").endswith("f"), (
        f"`1.0E-30_SP` 渲染成了 {got.get('c')!r} —— `SP` = KIND(1.0) = 4，"
        "单精度就该带 `f`。把 4 也当双精度是反向错误。")
    assert got.get("d", "").endswith("f"), (
        f"`1.0_SP` 渲染成了 {got.get('d')!r}")
    assert got.get("e", "").endswith("f") is False, (
        f"`1.0_8` 渲染成了 {got.get('e')!r}")
    assert got.get("f", "").endswith("f"), (
        f"`1.0_4` 渲染成了 {got.get('f')!r}")


def test_the_scaling_constants_of_a_named_kind_are_double(tmp_path):
    """同一形状的最小夹具：`TSML` / `TBIG` 必须是**双精度**的机器参数。

    单精度那组（2^-63 / 2^52）就是 `dnrm2` 的 `tsml`/`tbig` 被按单精度折叠
    的结果，它让 `DNRM2` 在 1e-200 量级返回 0，是 SVD 类 driver 早退、
    吃掉 79% 检查缺口的上游。
    """
    src = tmp_path / "kindconst.f90"
    src.write_text(_CONST_SRC)

    out = tmp_path / "out"
    _transpile(out, src)
    cpp = _only(out, "kindconst.cpp").read_text()

    # `tsml = 2**ceiling((minexponent(0._wp)-1)*0.5)` —— 双精度是 2^-511。
    m = re.search(r"tsml\s*=\s*([0-9.eE+-]+)", cpp)
    assert m, "找不到 tsml 的声明"
    tsml = float(m.group(1))
    assert tsml < 1e-100, (
        f"`tsml` = {tsml:g}（期望约 1.49e-154，双精度 2^-511）。\n"
        "  1.08e-19 是**单精度**的 2^-63 —— 说明 `0._wp` 被当成了单精度，\n"
        "  因为 `wp = kind(1.d0)` 没有折叠、`_wp` 也就解析不出 8。\n"
        "  后果：1e-200 这类小量被误判为『大数』、乘单精度 ssml 后平方下溢，\n"
        "  DNRM2 返回 0 → DGEQP3 的 R 全零 → DGESVDQ 垃圾 → DDRVBD 早退。")

    m = re.search(r"tbig\s*=\s*([0-9.eE+-]+)", cpp)
    assert m, "找不到 tbig 的声明"
    tbig = float(m.group(1))
    assert tbig > 1e100, (
        f"`tbig` = {tbig:g}（期望约 2e146，双精度 2^486）。\n"
        "  4.5e15 是单精度的 2^52。")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
