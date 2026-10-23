"""跨文件的模块 PARAMETER 必须内联成字面量 —— 含 MODEL 查询的那些也不能例外。

本文件原本读 Reference-LAPACK 语料（`benchmarks/lapack/SRC/la_constants.f90`
+ `SRC/slassq.f90`）。现在改为**内联最小复现**：fixture 与语料同形，且修好后
生成的输出与语料**逐字一致**（同一条 `constexpr f2c_r4 ssbig = ...`、同一条
`if (ax > 4503599627370496.0) { ... ax * 1.3234889800848443e-23 ... }`）。

复现的形状（语料 `la_constants.f90` 的 Blue 缩放常数 + 它的消费者 `slassq.f90`）：

    module LA_CONSTANTS
      integer, parameter :: sp = kind(1.e0)
      real(sp), parameter :: szero = 0.0_sp
      real(sp), parameter :: ssbig = real(radix(0._sp), sp)**( - ceiling( &
          (maxexponent(0._sp) + digits(0._sp) - 1) * 0.5_sp))

    subroutine SLASSQ( n, x, incx, scale, sumsq )
      use LA_CONSTANTS, &
         only: wp=>sp, zero=>szero, &
               sbig=>ssbig, ssml=>sssml, tbig=>stbig, tsml=>stsml

PARAMETER 没有链接符号（Fortran 在每个使用点内联它），所以跨文件时必须把值
内联过去。缺陷版在消费者里发出来的是**裸名字**：

    slassq.cpp:39: error: 'ssbig' was not declared in this scope

同一批里 `zero`/`one`（纯字面量初始化式）是好的，差别在初始化式：

    real(sp), parameter :: szero = 0.0_sp                  ← 纯字面量，能折叠
    real(sp), parameter :: ssbig = real(radix(0._sp), sp)**( - ceiling( &
        (maxexponent(0._sp) + digits(0._sp) - 1) * 0.5_sp)) ← 含 MODEL 查询

`module_use_pass` 的 `_hir_param_init_to_cpp` 渲染不出来就 `continue` 掉，
于是这个常数**既不进** `external_module_use`（消费者不知道该内联什么），
**也不进**任何 include 决策的判据 —— 无声无息地消失。

渲染不出来的原因是 MODEL 查询的**实参没有 `cpp_type`**：本 pass 跑在表达式
类型解析之前，`0._sp` 的 `cpp_type` 还是 None，而 `_model_inquiry_value`
只认 `arg.cpp_type`。修法是把**声明的类型**贯通到值通道，让它在实参是字面量
时兜底（字面量的 kind 就是声明的 kind）。

本文件断言两件不同的事：
1. **端到端**：消费者导入的常数必须内联成字面量（不是裸名字），生成的 C++
   能编译。
2. **不许瞎猜**：类型判不出时必须保持"未解析"，不能替它答一个模型 ——
   `DIGITS` 对 REAL 是 24、对 INTEGER 是 31，答错是**静默的错值**。

**迁移(2026-10-02)**: 「含 MODEL 查询的常数在消费侧内联」那一条已迁
`tests/e2e_multi/module_param_model_inquiry_inlined/`(声明侧+消费侧+驱动, 裸名
未声明即构建失败)。另两条查 Python 内部(`_run_pipeline_and_report` 的 ctx、模型
查询的取值函数), 属 unit。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 最小复现的声明侧：语料 `la_constants.f90` 里 `slassq.f90` 实际导入的那几个
# 常数（`sp`、`szero`、以及 Blue 缩放常数 stsml/stbig/sssml/ssbig）。
# MODEL 查询（radix/digits/maxexponent/minexponent）的实参 `0._sp` 是字面量，
# 它的模型只能来自声明的类型 —— 这正是缺陷构造。
MODULE = """\
module LA_CONSTANTS
  implicit none
  integer, parameter :: sp = kind(1.e0)
  real(sp), parameter :: szero = 0.0_sp
  real(sp), parameter :: sone = 1.0_sp
  real(sp), parameter :: stsml = real(radix(0._sp), sp)**ceiling( &
      (minexponent(0._sp) - 1) * 0.5_sp)
  real(sp), parameter :: stbig = real(radix(0._sp), sp)**floor( &
      (maxexponent(0._sp) - digits(0._sp) + 1) * 0.5_sp)
  real(sp), parameter :: sssml = real(radix(0._sp), sp)**( - floor( &
      (minexponent(0._sp) - digits(0._sp)) * 0.5_sp))
  real(sp), parameter :: ssbig = real(radix(0._sp), sp)**( - ceiling( &
      (maxexponent(0._sp) + digits(0._sp) - 1) * 0.5_sp))
end module LA_CONSTANTS
"""

# 最小复现的消费侧：语料 `slassq.f90` 的 `only:` 重命名子句 + 使用这四个
# 常数的循环体（去掉 LA_XISNAN 等与本构造无关的依赖）。
CONSUMER = """\
subroutine SLASSQ( n, x, incx, scale, sumsq )
   use LA_CONSTANTS, &
      only: wp=>sp, zero=>szero, one=>sone, &
            sbig=>ssbig, ssml=>sssml, tbig=>stbig, tsml=>stsml
   implicit none
   integer :: incx, n
   real(wp) :: scale, sumsq
   real(wp) :: x(*)
   integer :: i, ix
   logical :: notbig
   real(wp) :: abig, amed, asml, ax
   notbig = .true.
   asml = zero
   amed = zero
   abig = zero
   ix = 1
   if( incx < 0 ) ix = 1 - (n-1)*incx
   do i = 1, n
      ax = abs(x(ix))
      if (ax > tbig) then
         abig = abig + (ax*sbig)**2
         notbig = .false.
      else if (ax < tsml) then
         if (notbig) asml = asml + (ax*ssml)**2
      else
         amed = amed + ax**2
      end if
      ix = ix + incx
   end do
   if( sumsq > zero ) then
      ax = scale*sqrt( sumsq )
      if (ax > tbig) then
         if (scale > one) then
            scale = scale * sbig
            abig = abig + scale * (scale * sumsq)
         else
            abig = abig + scale * (scale * (sbig * (sbig * sumsq)))
         end if
      else if (ax < tsml) then
         if (notbig) then
            if (scale < one) then
               scale = scale * ssml
               asml = asml + scale * (scale * sumsq)
            else
               asml = asml + scale * (scale * (ssml * (ssml * sumsq)))
            end if
         end if
      else
         amed = amed + scale * (scale * sumsq)
      end if
   end if
   scale = scale * sqrt( abig + amed + asml )
   return
end subroutine SLASSQ
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


def _fixture(tmp_path):
    """把最小复现写进 tmp_path/src，返回该目录（声明侧 + 消费侧各一个文件）。"""
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "la_constants.f90").write_text(MODULE)
    (src / "slassq.f90").write_text(CONSUMER)
    return src


def _convert(tmp_path):
    src = _fixture(tmp_path)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    return out, r
def test_the_imported_constant_set_keeps_every_constant(tmp_path):
    """机理那条：`external_module_use` 要记下**全部**被导入的常数。

    只有进了这张表，消费者才知道该内联什么、include 决策才有判据。

    **表里记的是消费者的本地名**，不是声明处的原名：消费侧写的是
    ``sbig=>ssbig``，lowering 在调用点看到的是 `sbig`，所以这张表必须以
    `sbig` 为键 —— 原名归 `module_rename_owner` 管。断言原名会永远失败
    （实际记的是 `sbig/ssml/tbig/tsml`），那是测试写错了对象，不是缺陷。
    """
    sys.path.insert(0, str(ROOT))
    src = _fixture(tmp_path)
    subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "-o", str(tmp_path / "out"),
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
        tree_roots=[str(src)])

    # 消费者的本地别名 —— 表就是按它建的。
    local = ("sbig", "ssml", "tbig", "tsml")
    got = set()
    for (_fid, unit), names in (ctx.external_module_use or {}).items():
        if unit == "slassq":
            got |= set(names)
    missing = [p for p in local if p not in got]
    assert not missing, (
        f"SLASSQ 的 ONLY: 列表里有 {list(local)}（本地名），"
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


@pytest.mark.parametrize("type_name, expected", [
    # F2018 16.9.98: HUGE(X) = r**q - 1 for integer X, r = 2, q = DIGITS.
    ("f2c_i1", 2 ** 7 - 1),
    ("f2c_i2", 2 ** 15 - 1),
    ("f2c_i4", 2 ** 31 - 1),
    ("f2c_i8", 2 ** 63 - 1),
])
def test_huge_of_an_integer_argument_answers_its_own_model(type_name, expected):
    """整数实参的 `HUGE` 必须按**这个实参的**模型答，不能按 C++ 字面量宽度。

    F2018 16.9.98 的实参是 "integer or real"，整数的结果是 `r**q - 1`。
    整数模型表里没有 HUGE 时，调用落到通用渲染器，实参按 C++ 字面量的宽度
    （永远是 32 位 `int`）定型，于是 `integer(8), parameter :: a = huge(0_8)`
    渲染成 `f2c::huge(0)`、打印 2147483647，而 gfortran 答 9223372036854775807。
    """
    from src.param_expr import _model_inquiry_value
    from src.hir.nodes import HirFunctionCall, HirLiteral, HirCallArg
    from src.cpp_ir.cpp_types import CppFundamentalType

    literal = HirLiteral(value=0, lit_type="INTEGER")
    literal.cpp_type = CppFundamentalType(type_name, int(type_name[-1]))
    call = HirFunctionCall(name="huge", args=[HirCallArg(expr=literal)])
    assert _model_inquiry_value("HUGE", call) == expected


def test_huge_of_a_real_argument_keeps_the_real_model():
    """REAL 实参走 REAL 模型：`HUGE(1.0)` 是 `(1 - b**-p) * b**emax`。

    同一张表同时持有两类模型，加整数条目时不能把 REAL 的答案挤掉。
    """
    from src.param_expr import _model_inquiry_value
    from src.hir.nodes import HirFunctionCall, HirLiteral, HirCallArg
    from src.cpp_ir.cpp_types import CppFundamentalType

    literal = HirLiteral(value=1.0, lit_type="REAL")
    literal.cpp_type = CppFundamentalType("f2c_r4", 4)
    call = HirFunctionCall(name="huge", args=[HirCallArg(expr=literal)])
    assert _model_inquiry_value("HUGE", call) == 3.4028234663852886e38


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
