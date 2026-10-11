"""`func_def_file` 对同名多定义必须**保留全部**，不能压成一个。

``func_def_file`` 原先把"这个名字定义在哪些文件"压成**一个**答案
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

**留 unit（2026-10-11 迁移）**: R26 的形状那条（``EXTERNAL DISNAN`` 的调用方
include 到 ``disnan.h`` 而非 ``la_xisnan.h``，并且那个 TU 编得过）已迁
``tests/e2e_multi/external_disnan_reaches_the_top_level_proc`` —— 三个文件
（顶层 disnan.f + 模块 la_xisnan.F90 + 只写 EXTERNAL 的 caller）+ 一个驱动，
convert+build+run 与 gfortran 对拍；其文本判据在
``tests/codegen_check_multi/external_name_gets_the_external_header``。

留在这里的是**表示本身**：``ctx.func_def_file`` 的 Python 对象断言 ——
"同名多定义保留全部、并且区分谁是模块子程序"是生成文本表达不了的。
"""

from __future__ import annotations

from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[2]


def test_func_def_file_keeps_every_defining_file():
    """表示本身：同名多定义必须**全部保留**，不能压成一个。

    这是根因 —— 压缩成一个是"两个文件定义它"无法表达的原因。消费方各有判据
    （反查 include 的排除本文件、前向声明只看存在性），所以集合是它们的共同
    前提；压成一个之后，任何消费方都没得选。

    每个定义点还要带上"它是不是模块 CONTAINS 子程序"：模块子程序的连接名是
    `__la_xisnan_MOD_disnan`，与 `EXTERNAL DISNAN` 要的 `disnan_` 是**两个
    符号**，消费方靠这一位把张冠李戴排除掉。
    """
    sys.path.insert(0, str(ROOT))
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
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
