"""跨文件的模块 PARAMETER 必须内联成字面量 —— 含 MODEL 查询的那些也不能例外。

语料事实（Reference-LAPACK）：`SRC/la_constants.f90` 的 `MODULE LA_CONSTANTS`
里有一批缩放常数，`SRC/slassq.f90` 等一大批文件这样用它们：

    use LA_CONSTANTS, &
       only: wp=>sp, zero=>szero, one=>sone, &
             sbig=>ssbig, ssml=>sssml, tbig=>stbig, tsml=>stsml

PARAMETER 没有链接符号（Fortran 在每个使用点内联它），所以跨文件时必须把值
内联过去。`slassq.cpp` 里发出来的却是**裸名字**：

    SRC/slassq.cpp:54: error: 'ssbig' was not declared in this scope

同一批里 `zero`/`one`（纯字面量初始化式）是好的，差别在初始化式：

    real(sp), parameter :: szero = 0.0_sp                  ← 纯字面量，能折叠
    real(sp), parameter :: ssbig = real(radix(0._sp), sp)**( - ceiling( &
        (maxexponent(0._sp) + digits(0._sp) - 1) * 0.5_sp)) ← 含 MODEL 查询

`module_use_pass` 的 `_hir_param_init_to_cpp` 渲染不出来就 `continue` 掉，
于是这个常数**既不进** `external_module_use`（消费者不知道该内联什么），
**也不进**任何 include 决策的判据 —— 无声无息地消失。

渲染不出来的原因是 MODEL 查询的**实参没有 `cpp_type`**：本 pass 跑在表达式
类型解析之前，`0._sp` 的 `cpp_type` 还是 None，而 `_model_inquiry_value`
只认 `arg.cpp_type`。

本文件断言两件不同的事：
1. **真实语料**：消费者导入的常数集合必须包含含 MODEL 查询的那几个，
   且生成的 C++ 能编译（内联了值，不是裸名字）。
2. **不许瞎猜**：类型判不出时必须保持"未解析"，不能替它答一个模型 ——
   `DIGITS` 对 REAL 是 24、对 INTEGER 是 31，答错是**静默的错值**。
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

def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path, rels):
    src = tmp_path / "src"
    (src / "SRC").mkdir(parents=True)
    for rel in rels:
        p = LAPACK / rel
        if p.exists():
            shutil.copy(p, src / rel)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    return out, r


@pytest.mark.skipif(not (LAPACK / "SRC" / "la_constants.f90").exists(),
                    reason="needs the reference-LAPACK sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_model_inquiry_parameter_is_inlined_at_the_consumer(tmp_path):
    """`sbig=>ssbig` 这类含 MODEL 查询的常数必须内联成字面量。

    真实语料、端到端：转换 `la_constants.f90` + `slassq.f90` + 依赖，
    断言 `slassq.cpp` 编译通过 —— 裸名字 `ssbig` 就是编译错误本身。
    """
    out, r = _convert(tmp_path, ("SRC/la_constants.f90", "SRC/slassq.f90",
                                 "SRC/la_xisnan.F90", "SRC/sisnan.f90"))
    cpp = list(out.glob("**/slassq.cpp"))
    assert cpp, ("no slassq.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    text = cpp[0].read_text()

    # 裸标识符形式：`ssbig` 出现在表达式里而不是作为 `constexpr ... ssbig = ...`
    bare = [ln.strip() for ln in text.splitlines()
            if re.search(r"(?<![\w.])ssbig(?![\w])", ln)
            and not ln.lstrip().startswith("constexpr")]
    assert not bare, (
        "PARAMETER 没有链接符号，跨文件必须内联成值；生成裸名字 `ssbig` 就是"
        "`slassq.cpp: 'ssbig' was not declared in this scope`：\n  "
        + "\n  ".join(bare))

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译 —— 这正是语料的 `'ssbig' was not declared`：\n"
        + rc.stderr[:2500])


@pytest.mark.skipif(not (LAPACK / "SRC" / "la_constants.f90").exists(),
                    reason="needs the reference-LAPACK sources")
def test_the_imported_constant_set_keeps_every_constant(tmp_path):
    """机理那条：`external_module_use` 要记下**全部**被导入的常数。

    只有进了这张表，消费者才知道该内联什么、include 决策才有判据。

    **表里记的是消费者的本地名**，不是声明处的原名：`slassq.f90` 写的是
    ``sbig=>ssbig``，lowering 在调用点看到的是 `sbig`，所以这张表必须以
    `sbig` 为键 —— 原名归 `module_rename_owner` 管。断言原名会永远失败
    （实际记的是 `sbig/ssml/tbig/tsml`），那是测试写错了对象，不是缺陷。
    """
    import os
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(_stage(tmp_path)), "-o", str(tmp_path / "out"),
         "--to-step", "fallback"], capture_output=True, text=True, timeout=600)

    from src.steps.step6_transpile import _run_pipeline_and_report
    from src.pipeline_utils import read_json
    work = str(tmp_path / "out" / ".f2c_work")
    parse = read_json(work, "parse.json")
    srcs = [f["source_path"] for f in parse.get("files", [])]
    ctx, _dc = _run_pipeline_and_report(
        work_dir=work, output_dir=str(tmp_path / "po"), parse_result=parse,
        source_paths=srcs, int8=False, real8=False, fc="gfortran",
        fno_automatic=False, stop_after="module-use",
        tree_roots=[str(LAPACK)])

    # 消费者的本地别名 —— 表就是按它建的。
    local = ("sbig", "ssml", "tbig", "tsml")
    got = set()
    for (_fid, unit), names in (ctx.external_module_use or {}).items():
        if unit == "slassq":
            got |= set(names)
    missing = [p for p in local if p not in got]
    assert not missing, (
        f"slassq 的 ONLY: 列表里有 {list(local)}（本地名），"
        f"但导入集合里没有 {missing}（实际 {sorted(got)}）。"
        "渲染不出来的常数被 `continue` 掉，于是消费者既不知道该内联什么，"
        "include 决策也看不到它 —— 无声消失。")

    # 本地名必须能反查到原名 —— 内联用的是**声明处**的值，所以那张重命名表
    # 是"本地名 → 声明处名字"的唯一来源（`module_rename_owner` 再给出所属模块）。
    rename = {}
    for (_fid, unit), m in (ctx.module_rename_map or {}).items():
        if unit == "slassq":
            rename.update(m)
    for loc, orig in (("sbig", "ssbig"), ("ssml", "sssml"),
                      ("tbig", "stbig"), ("tsml", "stsml")):
        assert rename.get(loc) == orig, (
            f"本地名 {loc} 必须能反查到原名 {orig}（内联取的是声明处的值）："
            f"实际 {rename.get(loc)!r}")


def _stage(tmp_path):
    src = tmp_path / "src"
    (src / "SRC").mkdir(parents=True, exist_ok=True)
    for rel in ("SRC/la_constants.f90", "SRC/slassq.f90",
                "SRC/la_xisnan.F90", "SRC/sisnan.f90"):
        p = LAPACK / rel
        if p.exists():
            shutil.copy(p, src / rel)
    return src


def test_model_inquiry_must_not_guess_when_the_type_is_unknown():
    """类型判不出时必须返回 None，不能替它答一个模型。

    `RADIX` 对 REAL 和 INTEGER 都是 2，看着"猜了也对"，但 `DIGITS` 是
    24 对 31、`MAXEXPONENT` 是 128 对 2147483647 —— 猜错是**静默的错值**，
    比不折叠更糟。所以约束是：没有证据就不回答。
    """
    from src.param_expr import _model_inquiry_value, _value_of
    from src.hir.nodes import HirFunctionCall, HirLiteral, HirCallArg

    unknown = HirFunctionCall(
        name="digits", args=[HirCallArg(expr=HirLiteral(value="x"))])
    assert _value_of(unknown, None) is None, (
        "实参类型未知时不能替它答一个模型：`digits` 对 REAL 是 24、"
        "对 INTEGER 是 31，答错就是静默的错值")
    assert _model_inquiry_value("DIGITS", unknown) is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
