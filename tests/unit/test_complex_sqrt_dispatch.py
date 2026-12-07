"""泛型 `SQRT` 的支配排名是**类型**的事实 —— 由权威函数自身钉住。

语料事实（eddQ 的 benchmark 挂起，`ced`/`csep` 不终止）：

`chseqr` 在同一个 2×2 复数矩阵上

```
参考:     info=0  W=(1.56916,1.1486) (3.43084,-3.1486)
alforce:  info=2  W=(nan,nan) (nan,nan)
```

`info=2` 是 `clahqr` 迭代次数超限。插桩位移计算，第一次就出现 `u=(-nan,0)`
—— `u` 来自 `clahqr.f:408`

```fortran
U = SQRT( H( I-1, I ) )*SQRT( H( I, I-1 ) )
```

**迁移(2026-10-11)**: 判据面按**断言本身**分两半 ——

* **发射与值**那半边已迁: `SQRT(复数) -> f2c::csqrt` / `SQRT(实数) -> std::sqrt`
  的发射红线在 ``tests/codegen_check/complex_sqrt_takes_the_complex_helper.f``
  (codegen_check 只比对文本); 复数根的值(而非逐分量开方/NaN)由
  ``tests/e2e_single/complex_sqrt_dispatch.f`` 运行对拍 gfortran ——
  打印取 6 位小数, 因为 `f2c::csqrt` 走 `std::sqrt(std::complex<float>)` 与
  gfortran 的全程 float 末位可差 1 ULP, 而缺陷在 6 位下分得很开.
* **支配排名本身**留在这里: 判据是**权威函数** `dominant_type_key` 的返回值,
  不经过任何生成码 —— 它把"哪个操作数支配"写成**类型**的事实, 而不是某次
  发射结果的字典序.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ── 支配排名本身 ────────────────────────────────────────────────────────
# "发射"红线的第一版是**按名字排序**的键列表
# `("f2c_c32", "f2c_c16", "f2c_c8", "f2c_r16", "f2c_r8", "f2c_r4", "int")`
# —— 碰巧排对了，但它把"哪个操作数支配"写成了运行期名字的字典序：任何人
# 按字母序重排（`"f2c_c8" < "f2c_r4"` 仍成立，但 `c16`/`r16` 就不是了）、
# 或新增一个类，都会静默改掉语义。排名是**类型**的事实，应该由类型来定。
# 这里直接钉住权威函数，而不是钉住某次发射结果。

def _t(name, size):
    from alforce.cpp_ir.cpp_types import CppFundamentalType
    return CppFundamentalType(name=name, size=size)


def test_the_dominant_key_rank_is_by_type_not_by_name():
    """复数支配实数（SQRT 靠这条选 `f2c::csqrt`）；同类取更宽。"""
    sys.path.insert(0, str(ROOT))
    from alforce.intrinsics import dominant_type_key

    c8, c16 = _t("f2c_c8", 8), _t("f2c_c16", 16)
    r4, r8, r16 = _t("f2c_r4", 4), _t("f2c_r8", 8), _t("f2c_r16", 16)
    i4 = _t("f2c_i4", 4)

    # 反例：按名字字典序，'f2c_c8' > 'f2c_r4' 也成立，但 'f2c_c8' < 'f2c_r8'
    # —— 所以"名字序"在 (c8, r8) 上会给出错的答案，正是本测试要钉的。
    assert dominant_type_key([c8, r8]) == "f2c_c8", (
        "复数必须支配实数：SQRT 靠这条选复数开方，而不是 std::sqrt")
    assert dominant_type_key([r8, c8]) == "f2c_c8", "操作数顺序不该影响结果"
    assert dominant_type_key([c8, r16]) == "f2c_c8", "复数支配更宽的实数"
    assert dominant_type_key([r4, r8]) == "f2c_r8", "同类取更宽"
    assert dominant_type_key([i4, r4]) == "f2c_r4", "实数支配整数"
    assert dominant_type_key([i4]) == "int", "整数类共用一个键"
    assert dominant_type_key([c16, c8]) == "f2c_c16", "复数同类取更宽"

    # 无可用类型 → None，调用方据此保留扁平表
    assert dominant_type_key([]) is None
    assert dominant_type_key([None, _t("f2c_l4", 4)]) is None, (
        "LOGICAL 不是数值操作数，不贡献键")
    assert dominant_type_key([None]) is None


def test_the_dominant_key_unwraps_an_array_operand():
    """数组操作数按元素类型定键（与 `type_key_of_cpp_type` 一致）。"""
    sys.path.insert(0, str(ROOT))
    from alforce.cpp_ir.cpp_types import CppArrayType
    from alforce.intrinsics import dominant_type_key

    arr_r8 = CppArrayType(element_type=_t("f2c_r8", 8), extents=["10"])
    assert dominant_type_key([arr_r8]) == "f2c_r8"
    assert dominant_type_key([arr_r8, _t("f2c_r4", 4)]) == "f2c_r8"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
