"""维度界里的括号不许被 C++ 优先级吃掉（`NMAX*(NMAX+MAXRHS)`）。

语料事实（edd 门禁 TEST 5，Reference-LAPACK all-C++）：

* `TESTING/LIN/dchkab.cpp:82` 生成 `f2c::arr<f2c_r4> swork(nmax * nmax + maxrhs);`
  而源码（`dchkab.f:113`）是 `REAL SWORK(NMAX*(NMAX+MAXRHS))`。
  NMAX=132、MAXRHS=16 → Fortran 要 132*148 = **19536** 个 REAL
  (78144 字节)，C++ 只给了 132*132+16 = **17440** (69760 字节)。
  于是 `dlag2s_` 写 `swork` 越界 —— valgrind：

      Invalid write of size 4 at dlag2s_  (by dsgesv_ <- ddrvab_)
      Address 0x4e9b310 is 0 bytes after a block of size 69,760

  堆被写坏后 `sgetrs_`/`strsm_` 读到垃圾 → `xlintstds` SIGSEGV
  (`dstest` 挂)。同一形状的 `zchkab`/`ZLAG2C` 是 `zctest` 的
  `double free or corruption (out)`。

## 根因：`dim_bound_to_str` 断言了它没验证的前提

`src/hir/dim_expr.py:116-119` 有意不加外括号，理由写在注释里：

    # No outer parens: precedence is C++-identical for the integer
    # arithmetic subset, and every caller wraps the whole bound in
    # parens when it participates in an extent formula.

"逐步同优先级"这句话只在**两侧都是叶子**时成立。递归到
`NMAX*(NMAX+MAXRHS)` 时，右操作数先被渲染成 `"nmax + maxrhs"`（它自己
也是"最外层不加括号"），拼起来就成了 `"nmax * nmax + maxrhs"` —— C++ 按
`*` 优先重新结合，语义变了。**凡是最外层运算符优先级低于任一子树**
**最外层运算符的表达式**都会中招，一元 `-` 同理（`-(A+B)` → `-a + b`）。

本文件断言：
1. **最小复现**：`N*(N+M)` / `(N+M)*N` 两种嵌套都必须保留括号；
2. **反向红线**：本来就无歧义的 `N*M`、`N+M*K` 不许长出多余括号
   （改匹配括号不能靠"一律加括号"糊过去 —— 那会让维度串在两处
   生成的代码之间不一致，R59 那类问题就是这么来的）；
3. **真实语料**：`dchkab.f` 的 `SWORK` 必须是 `nmax * (nmax + maxrhs)`。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

_NESTED_SRC = """\
      PROGRAM DIMPAREN
      INTEGER N, M, K
      PARAMETER ( N = 4, M = 5, K = 3 )
      REAL A( N*(N+M) )
      REAL B( (N+M)*N )
      REAL C( N*M )
      REAL D( N+M*K )
      REAL E( N*(M+K) )
      A( 1 ) = 1.0
      B( 1 ) = A( 1 )
      C( 1 ) = B( 1 )
      D( 1 ) = C( 1 )
      E( 1 ) = D( 1 )
      END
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


def _decls(cpp: Path) -> dict:
    """`{变量名: 括号里的整个维度原文}` —— 只看声明行。

    容器名收 `arr` 与 `array` 两种拼写：本文件的**主语是维度串**，不是容器
    的名字。只认一种拼写会让红线落在「容器改过名」上，而不是落在括号上 ——
    在 `f45e524a^`（该修复的父提交）实测：那里发射 `f2c::arr<f2c_r4>
    swork(nmax * nmax + maxrhs);`，括号确实丢了，但只认 `array` 的正则
    一个都没匹配上，报的是「维度是 None」，与它要守的缺陷无关。
    """
    out = {}
    for m in re.finditer(
            r"f2c::(?:array|arr)<\s*[\w:]+(?:\s*,\s*\d+)?\s*>\s+(\w+)\s*\((.*?)\)\s*;",
            cpp.read_text()):
        out[m.group(1)] = m.group(2).strip()
    return out


def _only(out_dir: Path, name: str) -> Path:
    hits = [p for p in out_dir.rglob(name)]
    assert len(hits) == 1, f"期望恰好一个 {name}，实测 {hits}"
    return hits[0]


def test_a_precedence_lower_bound_keeps_its_parens(tmp_path):
    """红线：子树最外层运算符的优先级低于父结点时必须加括号。

    不加括号 → C++ 重新结合 → 数组开小 → 越界写（`dstest` 挂的真因）。
    """
    src = tmp_path / "dimparen.f"
    src.write_text(_NESTED_SRC)
    out = tmp_path / "out"
    _transpile(out, src)

    got = _decls(_only(out, "dimparen.cpp"))

    assert got.get("a") == "n * (n + m)", (
        f"N*(N+M) 渲染成了 {got.get('a')!r}（期望 'n * (n + m)'）。\n"
        "  少了括号 C++ 会算成 n*n + m —— 数组开小 15840 字节，\n"
        "  写入越界。这就是 dchkab.cpp 的 SWORK。")
    assert got.get("b") == "(n + m) * n", (
        f"(N+M)*N 渲染成了 {got.get('b')!r}（期望 '(n + m) * n'）—— "
        "父结点是 *，左子树是 +，同样会重新结合。")
    assert got.get("e") == "n * (m + k)", (
        f"N*(M+K) 渲染成了 {got.get('e')!r}（期望 'n * (m + k)'）")


def test_an_unambiguous_bound_grows_no_parens(tmp_path):
    """反向红线：无歧义的界不许长出多余括号。

    `*` 与 `*` 之间、`*` 作为 `+` 的子树，C++ 优先级本就一致 —— 多包一层
    不会算错，但会让**同一个维度**在声明处和别处渲染成两个不同的串，
    而维度串是被多处（声明 / 区段 / EQUIVALENCE）独立生成的。
    """
    src = tmp_path / "dimflat.f"
    src.write_text(_NESTED_SRC)
    out = tmp_path / "out"
    _transpile(out, src)

    got = _decls(_only(out, "dimflat.cpp"))

    assert got.get("c") == "n * m", (
        f"N*M 渲染成了 {got.get('c')!r}（期望 'n * m'）—— 两侧都是叶子，"
        "不该加括号。")
    assert got.get("d") == "n + m * k", (
        f"N+M*K 渲染成了 {got.get('d')!r}（期望 'n + m * k'）—— 子树 * 的"
        "优先级**高于**父结点 +，本来就不需要括号。")


_DCHKAB_MIN_SRC = """\
      SUBROUTINE DCHKAB_MIN( NMAX, MAXRHS )
C     SWORK 的维度必须是 nmax*(nmax+maxrhs) —— 括号不能丢。
      INTEGER NMAX, MAXRHS
      REAL    SWORK( NMAX*(NMAX+MAXRHS) )
      SWORK( 1 ) = 0.0
      RETURN
      END
"""


def test_a_bracketed_extent_is_the_full_size(tmp_path):
    """`SWORK(NMAX*(NMAX+MAXRHS))` 的括号不能丢。

    Fortran 的 19536 个 REAL 才是对的；写成 `nmax * nmax + maxrhs`
    只开 17440 个 —— 正好对上 valgrind 报的 69760 字节块。

    夹具是那一条声明本身（原来转译整个 `dchkab.f`），生成的声明与语料版
    **逐字相同**：`f2c::array<f2c_r4> swork(nmax * (nmax + maxrhs));`
    """
    src = tmp_path / "dchkab_min.f"
    src.write_text(_DCHKAB_MIN_SRC)

    out = tmp_path / "out"
    _transpile(out, src)

    got = _decls(_only(out, "dchkab_min.cpp"))

    extent = got.get("swork")
    assert extent == "nmax * (nmax + maxrhs)", (
        f"SWORK 的维度是 {extent!r}（期望 'nmax * (nmax + maxrhs)'）。\n"
        "  源码 `REAL SWORK(NMAX*(NMAX+MAXRHS))`；\n"
        "  少了括号就是 nmax*nmax+maxrhs，开出的数组小了一截。")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
