"""同名单元不能互相顶替标注结果。

`CharLenPass` 已经**逐个单元**扫出了"哪些哑元是 `CHARACTER*(*)`"，但它随即把
这个信息丢进一张**按裸名字索引**的表
（``ctx.assumed_char_params = {名字: [参数下标]}``），再由名字回头去找单元标注：

    for func_name, param_indexes in result.items():
        for hu in h_units:
            if _mark_unit(hu, func_name, param_indexes):
                break        # ← 第一个同名单元中标，其余永远不标

于是**只有第一个同名单元**的哑元被标成 assumed-char，其余全部退化成定长。

语料里这直接毁了 9 个文件：LAPACK 的 `_64` 镜像把 `TESTING/LIN/alaerh.f`
复制到 10 个 `xlintst*_64_sources/` 目录，10 份 `SUBROUTINE ALAERH_64` 同名同体。
只有第一份（`xlintstc_64_sources`）被标注，另外 9 份的 `SUBNAM`/`OPTS` 变成定长
`f2c::fstring<0>`，签名里给它们留的隐藏长度槽名字也就退回占位名
（`_f2c_len__extra_14`），而函数体里仍然引用 `_f2c_len_subnam_safe`：

    alaerh_64.cpp:73: error: '_f2c_len_subnam_safe' was not declared in this scope
    F2C_ABI_PROC(lsamen_64)(f2c_arg(f2c_i8(5)), ..., _f2c_len_subnam_safe, 5)

共 144 条（16 × 9 个文件）—— 失败的正好是 10 份里的 9 份，就是 `break` 的
形状。这与 `func_def_file`（R26/R28）是同一类错误：**把"每个单元各自的答案"
压成"按名字查的一个答案"**。
"""

from __future__ import annotations

import pytest

from src.hir.nodes import (
    HirUnit, HirUnitKind, HirParam, HirDeclaration, HirVariable,
)
from src.passes.char_len import CharLenPass
from src.passes.infrastructure import PassContext
from src.cpp_ir.cpp_types import CppStringType


def _unit(name, file_id):
    """一个 ``alaerh`` 形状的单元：两个 CHARACTER*(*) 哑元。"""
    params = [
        HirParam(name="PATH", cpp_type=CppStringType(length=3)),
        HirParam(name="SUBNAM", cpp_type=CppStringType(length=0)),
        HirParam(name="OPTS", cpp_type=CppStringType(length=0)),
    ]
    # CHARACTER*(*) 在 HIR 里是 HirDeclaration.length == -1
    decl = HirDeclaration(
        var_type="CHARACTER", length=-1,
        variables=[HirVariable(name="SUBNAM"), HirVariable(name="OPTS")])
    return HirUnit(kind=HirUnitKind.SUBROUTINE, name=name, file_id=file_id,
                   params=params, body=[decl], contains=[])


def test_every_same_named_unit_is_marked_not_just_the_first():
    """10 份同名同体，10 份都要被标注 —— 不是只有第一个。

    LAPACK 的 `_64` 镜像就是这样：`alaerh.f` 被复制到 10 个
    `xlintst*_64_sources/`，10 个单元名字相同。按名字回查 + 首个命中即停，
    等于把"每个单元自己的扫描结果"扔掉了。
    """
    ids = [f"xlintst{c}_64" for c in "cdsz"]
    units = [_unit("alaerh_64", fid) for fid in ids]
    ctx = PassContext()
    ctx.hir_units = units
    ctx.global_symbols = ctx.global_symbols  # 已由 PassContext 提供

    CharLenPass().run(ctx, {})

    unmarked = [u.file_id for u in units
                if not any(p.is_assumed_char for p in u.params)]
    assert not unmarked, (
        "每个同名单元都是**独立**扫出来的，标注只能落在它自己身上；"
        "按名字回查 + 首个命中即停，会让其余同名单元退化成定长，"
        "于是它们引用的隐藏长度槽从未被声明"
        "（alaerh_64.cpp: '_f2c_len_subnam_safe' was not declared）。"
        f"未被标注的: {unmarked}")
    for u in units:
        marked = {p.name for p in u.params if p.is_assumed_char}
        assert marked == {"SUBNAM", "OPTS"}, (
            f"{u.file_id}: 标注的参数应来自它自己的声明，实际 {marked}")


def test_the_map_still_reports_each_unit_it_scanned():
    """``assumed_char_params`` 仍要如实记录扫到的单元（它是 produced 字段）。"""
    units = [_unit("alaerh_64", "a"), _unit("alaerh_64", "b")]
    ctx = PassContext()
    ctx.hir_units = units
    CharLenPass().run(ctx, {})
    assert ctx.assumed_char_params.get("alaerh_64") == [1, 2], (
        f"实际: {ctx.assumed_char_params!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
