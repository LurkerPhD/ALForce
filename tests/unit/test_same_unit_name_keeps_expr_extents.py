"""同名程序单元共存时，**表达式维度**（`X(5*NMAX)`）不许塌成 0。

## 缺陷（edd 门禁 TEST 5，Reference-LAPACK all-C++）

* `TESTING/EIG/schkee.cpp:131` 生成 `f2c::arr<f2c_r4> x(0);`，而源码是
  `X( 5*NMAX )`（`NMAX` = `PARAMETER (NMAX=132)`）。同一语句里的
  `TAUA(NMAX)`/`TAUB(NMAX)` 都是 132 —— **只有含乘法的那个塌了**。
  后果：`sckglm`/`scklse` 拿它当实参后写 `x[0]` → SIGSEGV，8 个测试
  （`glm`/`lse`，s/d/c/z 各两个）。
* `BLAS/TESTING/sblat2.cpp` 生成 `aa(0)`、`xx(0)`、`yy(0)`（源
  `AA(NMAX*NMAX)`、`XX(NMAX*INCMAX)`、`YY(NMAX*INCMAX)`）。`YY` 指针为
  NULL，`smvch_` 解引用 → SIGSEGV，8 个 BLAS 测试器全挂。

## 根因：占位符的"补写"打在了错的对象上

三处叠加，缺一不可：

1. `src/passes/ast_to_hir.py:1746` —— 表达式维度界（`d.upper_expr`，如
   `5*NMAX`）在类型映射层无法表示，于是**有意**写入占位符 `"0"`，注释
   声明"权威值由 DeclResolutionPass 从 HIR 表达式重算"。
2. `src/symbol_table.py:76-79`（`enter_scope`）—— per-unit scope dict 只按
   **单元名**做键，因此两个文件都含 `PROGRAM SCHKEE` 时**共用同一个
   dict**，后者的 `x` 覆盖前者的 `x`（同一 key）。
3. `src/passes/decl_resolution.py:143` 的重算只遍历
   `gs.items_each_scope()` —— 而第一个文件的 `HirSymbol` 已被挤出该 dict，
   成了**孤儿**，永远留着 `"0"`。lowering 读的正是这个孤儿。

于是"谁先进入 scope dict 谁坏"，且**与批处理规模无关**：两个 7 行文件就能
复现。LAPACK 里 32 位版先注册，所以 `schkee.cpp`/`sblat2.cpp` 坏，而
`schkee_64.cpp`/`sblat2_64.cpp` 正确。

这解释了为什么单文件转译永远是对的、为什么"两个不同名的文件一起转译"
是个假对照 —— 单元名不同就不冲突。

## 夹具：语料的最小复现，不读任何语料目录

本文件的 Fortran 源全部内联在下方。夹具的**生成产物与语料逐字同形**：
`PROGRAM` 名取自语料（`SCHKEE`），声明语句是
`TESTING/EIG/schkee.F:1094-1095` 那一句（含 `$` 续行，`X(5*NMAX)` 落在
续行上），转译出的 `X` 声明与语料一样走括号拼写（`f2c::array<T> x(5 * nmax);`）
而纯标识符界走内联拼写（`f2c::ext<132, 1>`）。语料目录不出现在本文件里。

本文件断言：
1. **最小复现**：两个同名 `PROGRAM`，各有一个 `REAL A(2*N)`，两份输出**都**
   必须是 `2 * n`（不是只有后者对）；
2. **语料形状的复现**：同名的两个夹具文件一起转译，两份输出的 `X` 都
   必须是 `5 * nmax`，且同一语句里纯标识符界的邻居必须仍然正确；
3. **反向红线**：纯标识符维度（`B(N)`）在两种情形下都必须保持正确 ——
   不许为了修表达式维度把普通维度改坏。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# `REAL A( 2*N )` —— 表达式界；`REAL B( N )` —— 纯标识符界（对照组）。
_SAME_UNIT_SRC = """\
      PROGRAM DUP
      INTEGER N
      PARAMETER ( N = 4 )
      REAL A( 2*N ), B( N )
      A( 1 ) = {val}
      B( 1 ) = A( 1 )
      END
"""

# 语料形状（`TESTING/EIG/schkee.F:1094-1095`）的最小复现：一条跨 `$` 续行的
# 声明语句，其中只有 `X( 5*NMAX )` 的界是表达式，其余都是纯标识符。
_SCHKEE_SHAPED_SRC = """\
      PROGRAM SCHKEE
      INTEGER            NMAX
      PARAMETER          ( NMAX = 132 )
      REAL               D( NMAX, 12 ), RESULT( 500 ), TAUA( NMAX ),
     $                   TAUB( NMAX ), X( 5*NMAX )
      X( 1 ) = {val}
      TAUA( 1 ) = X( 1 )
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
    """`{变量名: 形状原文}` —— 只看声明行。

    两种拼写都要认:运行时形状发 `f2c::arr<...> a(2 * n);`(形状在括号里),
    编译期形状发 `f2c::arr<..., f2c::ext<2 * n, 1>, f2c::own> a;`(形状在
    模板实参里)。后者是纯性能改写(内联存储,不再每次构造 malloc/free),业务
    代码的写法不变 —— 本文件断言的是形状对不对,所以两种拼写都要取到形状。

    容器名本身也要认两种:`f2c::arr` 与新名 `f2c::array`。本文件断言的是
    **形状值**,不是容器的拼写;把 `arr`/`array` 绑死会让旧修订版上的红
    变成"名字对不上"的假红,而不是"表达式维度塌成 0"的真红。
    """
    out = {}
    text = cpp.read_text()
    for m in re.finditer(
            r"f2c::arr(?:ay)?<\s*[\w:]+(?:\s*,\s*\d+)?\s*>\s+(\w+)\s*"
            r"\((.*?)\)\s*;", text):
        out[m.group(1)] = m.group(2).strip()
    for m in re.finditer(
            r"f2c::arr(?:ay)?<\s*[\w:]+\s*,\s*\d+\s*,\s*f2c::ext<([^>]*)>"
            r"\s*,\s*f2c::own\s*>\s+(\w+)\s*;", text):
        parts = [p.strip() for p in m.group(1).split(",")]
        n = len(parts) // 2
        # 只取前 n 项(后 n 项是下界),与括号拼写取到的东西同义。
        out[m.group(2)] = ", ".join(parts[:n])
    return out


def _only(out_dir: Path, name: str) -> Path:
    hits = [p for p in out_dir.rglob(name)]
    assert len(hits) == 1, f"期望恰好一个 {name}，实测 {hits}"
    return hits[0]


def test_same_unit_name_in_two_files_keeps_expression_extents(tmp_path):
    """红线：两个文件同名单元时，**两份**输出的表达式维度都必须是真的。

    只有后注册的那份是对的、先注册的那份塌成 0 —— 那正是语料里的症状。
    """
    a = tmp_path / "a.f"
    b = tmp_path / "b.f"
    a.write_text(_SAME_UNIT_SRC.format(val="1.0"))
    b.write_text(_SAME_UNIT_SRC.format(val="2.0"))

    out = tmp_path / "out"
    _transpile(out, a, b)

    got_a = _decls(_only(out, "a.cpp"))
    got_b = _decls(_only(out, "b.cpp"))

    for label, got in (("a.cpp", got_a), ("b.cpp", got_b)):
        assert got.get("a") == "2 * n", (
            f"{label} 的表达式维度塌成了 {got.get('a')!r}（期望 '2 * n'）。\n"
            "  表达式维度界在 ast_to_hir 里先写成占位符 \"0\"，靠\n"
            "  DeclResolutionPass 重算；同名单元共用 scope dict 时，\n"
            "  先注册的那个 HirSymbol 会成为孤儿，永远留 0。")
        # 反向红线：纯标识符维度是走另一条分支拿到真值的，不许被带坏。
        assert got.get("b") in ("4", "n"), (
            f"{label} 的纯标识符维度被改坏了:{got.get('b')!r}")
        # B(N) 的 N 是 PARAMETER,形状编译期可知 ⇒ 现在发内联存储拼写
        # (`f2c::ext<4, 1>`);两种拼写都合法,断言落在「值是 4」上。


def test_schkee_shaped_twins_both_get_the_real_extent(tmp_path):
    """语料形状的复现：同名的两个夹具文件都必须得到 `5 * nmax`。

    源是 `TESTING/EIG/schkee.F:1094-1095` 那一句的最小复现（`PROGRAM SCHKEE`
    两份共存），产物形状与语料一致。
    """
    plain = tmp_path / "schkee.f"
    twin = tmp_path / "schkee_64.f"
    plain.write_text(_SCHKEE_SHAPED_SRC.format(val="1.0"))
    twin.write_text(_SCHKEE_SHAPED_SRC.format(val="2.0"))

    out = tmp_path / "out"
    _transpile(out, plain, twin)

    for name in ("schkee.cpp", "schkee_64.cpp"):
        got = _decls(_only(out, name))
        assert got.get("x") == "5 * nmax", (
            f"{name} 的 X 维度是 {got.get('x')!r}（期望 '5 * nmax'）。\n"
            "  源码：REAL D(NMAX,12), RESULT(500), TAUA(NMAX),\n"
            "        TAUB(NMAX), X(5*NMAX) —— 只有含乘法的那个塌了。")
        # 同一声明语句里的纯标识符维度必须仍然正确（这正是语料里
        # "同样的邻居都是对的、只有复合界坏了" 的判别点）。
        assert got.get("d") == "132, 12", f"{name} 的 D: {got.get('d')!r}"
        assert got.get("taua") == "132", f"{name} 的 TAUA: {got.get('taua')!r}"
        assert got.get("taub") == "132", f"{name} 的 TAUB: {got.get('taub')!r}"
        assert got.get("result") == "500", f"{name} 的 RESULT: {got.get('result')!r}"


def test_differently_named_units_are_unaffected(tmp_path):
    """反向红线：单元名不同时（无冲突）两份输出都必须正确。

    这是"修复不能靠猜"的对照 —— 单元名不同本来就不会共用 scope dict。
    """
    a = tmp_path / "a.f"
    b = tmp_path / "b.f"
    a.write_text(_SAME_UNIT_SRC.format(val="1.0"))
    b.write_text(_SAME_UNIT_SRC.format(val="2.0").replace("DUP", "OTHER"))

    out = tmp_path / "out"
    _transpile(out, a, b)

    for label, got in (("a.cpp", _decls(_only(out, "a.cpp"))),
                       ("b.cpp", _decls(_only(out, "b.cpp")))):
        assert got.get("a") == "2 * n", f"{label}: {got.get('a')!r}"
        assert got.get("b") in ("4", "n"), f"{label}: {got.get('b')!r}"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
