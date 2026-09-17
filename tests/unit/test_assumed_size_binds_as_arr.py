"""假定大小哑元绑定为非拥有 ``f2c::arr``，不是裸指针。

``REAL A(LDA,*)`` / ``INTEGER IWORK(*)`` 的最后一维长度未知，C++ 侧原本
按**裸指针**恢复：

    f2c_i4* iwork = static_cast<f2c_i4*>(_p_iwork);

裸指针既没有 ``.slice()`` 也没有 ``operator()``，于是**每一个区段操作**
都成了特例 —— 读、列/行区段、整段写各自需要一条裸存储路径，而每次修复
只覆盖它当初写的那条：

    sgejsv.cpp:150: error: request for member 'slice' in 'iwork', which is of
      non-class type 'f2c_i4*' {aka 'int*'}
        iwork.slice(f2c::range{1, 3}) = 0;      <- sgejsv.f:590 IWORK(1:3) = 0
    sbdsvdx.cpp:413: error: 'z' cannot be used as a function
        z(_lv0, _lv1) = zero;                   <- sbdsvdx.f:775 Z(1:N*2,K+1:NS)=ZERO
    sbdsvdx.cpp:153: error: cannot convert 'f2c::arr<float, 1>' to 'void*'
        i = F2C_ABI_PROC(isamax)(f2c_arg(n), d, ...);   <- ISAMAX(N,D,1)

绑成 ``f2c::arr`` 之后，这些路径**同时**可用，因为 ``arr`` 本来就有这些成员。

**为什么末维填 1 就够（不变量，不是权宜）**：寻址永远不读末维 extent。

* ``operator()(i...)``: ``_idx += (is[d]-_lb[d]) * _stride; _stride *= _dims[d];``
  —— 末维的 ``_dims[N-1]`` 乘进 ``_stride`` 之后循环就结束了，无人再读。
* ``slice(range)``: 只用区段自身的 ``s``/``e`` 与 ``_lb[0]``，不读 ``_dims``。
* ``_slice_variadic_impl``: ``stride_src[d] = acc`` 在 ``acc *= _dims[d]``
  **之前**，故 ``_dims[N-1]`` 只影响一个不存在的 ``stride_src[N]``。

唯一读它的是 ``capacity()``（``∏_dims``），即**整体数组上下文** —— 而
假定大小哑元的整体数组上下文是**非法 Fortran**，gfortran 直接拒绝：

    A = 0     -> "The upper bound in the last dimension must appear in the
                  reference to the assumed size array"
    A(1:N)=0  -> 接受
    B = A     -> 同上（拒绝）

所以 extent 取 1（合法、非零，让 ``capacity()`` 对有意义的用法仍然成立）。

本文件用**真实语料文件**（不是合成夹具）断言：既断言结构（不得出现裸指针
声明），又断言**与 gfortran 逐值相同** —— 结构断言只证明"不再是裸指针"，
值断言才证明"区段写对了位置、用对了主维"。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAPACK = ROOT / "benchmarks" / "lapack"

# 语料里覆盖三种形状的文件（都曾被逐条路径补丁分别修过）:
#   sgejsv   rank-1 整段写 (IWORK(1:3)=0) + 一个正常 arr 的对照
#   sbdsvdx  rank-2 区段 (Z(1:N*2,K+1:NS)=ZERO) + ISAMAX 传假定大小哑元
#   slaqz2   整体赋值 H = B(ihi-1:ihi, ihi-2:ihi)（rank-2 目标 ← rank-1 视图）
CORPUS = [
    ("SRC/sgejsv.f", "SRC/sgejsv.f"),
    ("SRC/sbdsvdx.f", "SRC/sbdsvdx.f"),
    ("SRC/slaqz2.f", "SRC/slaqz2.f"),
]


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(not all((LAPACK / s).exists() for s, _ in CORPUS),
                    reason="needs the reference-LAPACK sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_assumed_size_dummies_bind_as_non_owning_arr(tmp_path):
    """假定大小哑元必须是 f2c::arr 视图，且生成代码可编译。"""
    src = tmp_path / "src"
    for rel, dest in CORPUS:
        dst = src / dest
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(LAPACK / rel, dst)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    assert list(out.glob("**/*.cpp")), (
        "no .cpp emitted:\n" + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])

    for stem in ("sgejsv", "sbdsvdx", "slaqz2"):
        cpp = next(out.glob(f"**/{stem}.cpp"))
        text = cpp.read_text()

        # 结构：不得再出现"假定大小哑元是裸指针"的 deref。
        # 该形态是 ``T* name = static_cast<T*>(_p_name);``，只针对哑元
        # （局部变量也用 static_cast，但源是别的），所以按 _p_ 限定。
        bare = [ln.strip() for ln in text.splitlines()
                if re.search(r'\w+\*\s+\w+\s*=\s*static_cast<\w+\*>\(_p_\w+\)', ln)]
        assert not bare, (
            f"{stem}: 假定大小哑元仍被恢复成裸指针 —— 它没有 .slice()/"
            "operator()，会让每个区段操作都成为特例：\n  "
            + "\n  ".join(bare))

        # 行为：能编译（裸指针形态在这三个文件上正是编译错）
        rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
                   "-I", str(ROOT / "src"), str(cpp)])
        assert rc.returncode == 0, (
            f"{stem}: 生成的 C++ 未通过编译：\n" + rc.stderr[:2500])


# ── 值断言：区段写必须落在正确的列（用声明的主维，不是区段长度）──────────
VALUE_SRC = """\
      PROGRAM V
      INTEGER :: I, J
      REAL    :: Z(6, 4)
      DO J = 1, 4
         DO I = 1, 6
            Z(I, J) = -1.0
         END DO
      END DO
      CALL SETZ( Z, 6, 3, 2, 4 )
      WRITE(*,'(24F6.1)') ((Z(I,J), I = 1, 6), J = 1, 4)
      END PROGRAM V

      SUBROUTINE SETZ( Z, LDZ, N, K, NS )
      INTEGER :: LDZ, N, K, NS
      REAL    :: Z(LDZ, *)
      REAL    :: S(4)
      S(1:4) = -1.0
      Z( 1:N*2, K+1:NS ) = 0.0
      S( K+1:NS ) = 7.0
      WRITE(*,'(4F6.1)') S
      END SUBROUTINE SETZ
"""


@pytest.mark.skipif(shutil.which("gfortran") is None, reason="needs gfortran")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_assumed_size_section_write_lands_in_the_right_columns(tmp_path):
    """``Z(1:N*2,K+1:NS)=0`` 与 ``S(K+1:NS)=7`` 必须与 gfortran 逐值相同。

    主维用**声明的 LDZ**（=6），不是区段长度 —— 用区段长度会假定连续步长
    而写进错误的列（R23 量过 42.0/13.0 vs gfortran 的 24.0/34.0）。
    """
    f = tmp_path / "v.f90"
    f.write_text(VALUE_SRC)

    gexe = tmp_path / "vg"
    r = _run(["gfortran", "-o", str(gexe), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:800]}"
    want = _run([str(gexe)]).stdout.split()

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])

    exe = tmp_path / "vcpp"
    rc = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
               "-I", str(ROOT / "src"), "-o", str(exe)] + [str(c) for c in cpp])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译：\n" + rc.stderr[:2000])

    got = _run([str(exe)]).stdout.split()
    assert got == want, (
        f"值不一致：gfortran\n  {want}\n生成代码\n  {got}\n"
        "—— 主维或区段边界用错了")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
