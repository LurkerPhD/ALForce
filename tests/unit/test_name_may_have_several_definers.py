"""一个名字可以由多个文件定义，消费方必须各取所需。

``func_def_file`` 把"这个名字定义在哪些文件"压成**一个**答案
（``{name: file_id}``，后写覆盖先写）。它自己的注释就写着这一点：

    ``func_def_file`` answers "which file defines this name" with ONE file
    (first wins), so it cannot express "two files define it".

压成一个是**不必要的**，而且是本轮 69% 语料错误的根源 —— 四个族、约 537 条，
全都是同一个压缩造成的：

* **R26（280 条）** ``SRC/disnan.f`` 定义了**顶层外部** ``DISNAN``，
  ``SRC/la_xisnan.F90`` 的 ``MODULE LA_XISNAN`` 里有一个**模块子程序**
  ``DISNAN``。``dgebal.f`` 写 ``EXTERNAL DISNAN``（**没有** USE）→ 要的是
  ``disnan_``，但 include 解析到了 ``la_xisnan.h``（只声明
  ``__la_xisnan_MOD_disnan``）。调用的符号与声明的符号是两个名字。
* **R27（184 条）** 9 个文件各定义 ``SUBROUTINE ALAERH_64``（假定长度哑元）。
* **R28（57 条）** ``ILAENV2STAGE`` / ``IPARMQ`` 在 ``SRC/`` 与 ``TESTING/``
  **各自都有顶层定义**，属于**不同 CMake 目标**。
* **R34（2 条）** ``stgsyl.f`` 的 ``INTEGER LDE`` 哑元，被 ``dblat3.f`` 的
  ``LOGICAL FUNCTION LDE`` 顶替。

**为什么"顶层优先"不够**：它对 R26 有效（顶层 vs 模块子程序，有天然优先序），
但对 **R28 无效** —— 那里两个候选**都是顶层**，任选一个都是错的。所以表示必须
能容纳"多个定义"，让消费方按**自己的判据**选。

本文件断言两件不同的事：
1. **R26 的形状**：`EXTERNAL DISNAN` 的调用方 include 到 ``disnan.h``
   （声明 ``F2C_ABI_PROC(disnan)``），而不是 ``la_xisnan.h``。
2. **表示本身**：`func_def_file` 对同名多定义**保留全部**，不是一个。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAPACK = ROOT / "benchmarks" / "lapack"


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(
    not (LAPACK / "SRC" / "disnan.f").exists()
    or not (LAPACK / "SRC" / "la_xisnan.F90").exists(),
    reason="needs the reference-LAPACK sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_external_disnan_gets_the_external_header(tmp_path):
    """``EXTERNAL DISNAN`` 的调用方必须 include 声明 ``disnan_`` 的头。

    真实语料（不是合成夹具）：``dgebal.f`` 只写 ``EXTERNAL DISNAN``，没有
    ``USE LA_XISNAN``，所以它调用的是**顶层外部** ``disnan_``。若 include 到了
    模块的 ``la_xisnan.h``，那个 TU 里就没有 ``disnan_`` 的声明。
    """
    src = tmp_path / "src"
    (src / "SRC").mkdir(parents=True)
    (src / "TESTING" / "LIN").mkdir(parents=True)
    # 只搬这个 fixture 需要的：调用方 + 两个同名定义者 + 它真正依赖的
    # （xerbla 用 TESTING/LIN 那份，正是语料里 dgebal 要的那个）。
    for rel in ("SRC/dgebal.f", "SRC/disnan.f", "SRC/la_xisnan.F90",
                "SRC/dnrm2.f", "SRC/dscal.f", "SRC/dswap.f", "SRC/idamax.f",
                "SRC/dlamch.f", "SRC/lsame.f",
                "TESTING/LIN/xerbla.f"):
        p = LAPACK / rel
        if p.exists():
            dst = src / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(p, dst)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/dgebal.cpp"))
    assert cpp, ("no dgebal.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    text = cpp[0].read_text()

    incs = [ln for ln in text.splitlines() if ln.startswith("#include")]
    assert any("la_xisnan.h" not in ln and "/disnan.h" in ln
               or ln.strip() == '#include "disnan.h"' for ln in incs), (
        "调用的符号是顶层外部 `disnan_`，所以要 include 声明它的 disnan.h；"
        "la_xisnan.h 只声明模块形式 `__la_xisnan_MOD_disnan`，两者是不同符号。"
        "实际 include:\n  " + "\n  ".join(incs))
    assert not any("la_xisnan.h" in ln for ln in incs), (
        "dgebal 没有 USE LA_XISNAN，include 模块头是张冠李戴：\n  "
        + "\n  ".join(incs))

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译 —— 这正是语料的 `disnan_ was not declared`：\n"
        + rc.stderr[:2500])


def test_func_def_file_keeps_every_defining_file():
    """表示本身：同名多定义必须**全部保留**，不能压成一个。

    这是根因 —— 压缩成一个是"两个文件定义它"无法表达的原因。消费方各有判据
    （反查 include 的排除本文件、前向声明只看存在性），所以集合是它们的共同
    前提；压成一个之后，任何消费方都没得选。

    每个定义点还要带上"它是不是模块 CONTAINS 子程序"：模块子程序的连接名是
    `__la_xisnan_MOD_disnan`，与 `EXTERNAL DISNAN` 要的 `disnan_` 是**两个
    符号**，消费方靠这一位把张冠李戴排除掉。
    """
    from src.hir.nodes import HirUnit, HirUnitKind
    from src.passes.cross_file_map import CrossFileMapPass
    from src.passes.infrastructure import PassContext

    def unit(name, fid, src_file, kind=HirUnitKind.FUNCTION, contains=()):
        return HirUnit(kind=kind, name=name, file_id=fid,
                       source_file=src_file, body=[], contains=list(contains))

    root = "/p"
    # 顶层外部
    ext = unit("disnan", "disnan.f", f"{root}/SRC/disnan.f")
    # 模块 + 它的同名模块子程序
    child = unit("disnan", "la_xisnan.F90", f"{root}/SRC/la_xisnan.F90")
    mod = unit("la_xisnan", "la_xisnan.F90", f"{root}/SRC/la_xisnan.F90",
               kind=HirUnitKind.MODULE, contains=[child])

    ctx = PassContext()
    ctx.hir_units = [ext, mod]
    ctx.tree_roots = [root]
    CrossFileMapPass().run(ctx, {})

    sites = ctx.func_def_file["disnan"]
    got = {(d.file_id, d.module_child) for d in sites}
    assert got == {("disnan.f", False), ("la_xisnan.F90", True)}, (
        "`disnan` 由两个文件定义（顶层外部 + 模块子程序），两个都必须保留，"
        "并且必须区分谁是模块子程序 —— 消费方要按自己的判据选"
        "（dgebal 的 EXTERNAL 要前者）。"
        f"实际: {sorted(got)!r}")
    assert len({d.file_id for d in sites}) == 2, (
        "两个不同的文件都要在集合里，不能被同一个 file_id 覆盖掉")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
