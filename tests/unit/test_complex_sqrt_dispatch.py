"""泛型 `SQRT` 对复数实参必须走复数开方（`f2c::csqrt`），不是 `std::sqrt`。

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

**根因**：`SQRT` 被无条件映射到 `std::sqrt`。而 `f2c_c8` 是
``struct { f2c_r4 r, i; }``（**不是 `std::complex`**），于是
`std::sqrt(复数)` 匹配到算术重载、**逐分量开方**：

```
std::sqrt(-1,1) = (nan, ...)       应为 (0.455090, 1.098684)
std::sqrt(2,3)  = (1.41421, ~0)    应为 (1.674, 0.896)
```

运行期**已有**正确的 `f2c::csqrt`，且 `CSQRT` 早就映射到它 —— 但语料用的是
**泛型 `SQRT`**（Fortran 的 SQRT 是泛型，F2018 16.9.185），没有类型定向。

本文件断言：
1. **发射**：`SQRT(复数)` → `f2c::csqrt`；`SQRT(实数)` 仍是 `std::sqrt`（反向红线）；
2. **语义**：与 gfortran 逐位一致（用 gfortran 自己算期望值，不写死常量）；
3. **同一形状的夹具**（原来转译的是 git-ignored 的
   ``benchmarks/lapack/SRC/clahqr.f``）：`U = SQRT(H(I-1,I))*SQRT(H(I,I-1))`
   转换后发射 `f2c::csqrt`。

> 第 3 条是**回归守卫**：它是本提交修的上一个缺陷（R52）的端到端形状，本提交
> （支配排名按类型而非名字序）前后都成立。本提交的判别性红线是文件末尾
> `dominant_type_key` 的两条断言 —— 那才是"排名是类型的事实"这条性质本身。


**留 unit（2026-10-02 重审）**: 值那一条是**容差**比较(`f2c::csqrt` 走 std::sqrt(complex), 末位可差 1 ULP; alforce 的 0.4550899 反而更接近精确值)。e2e 是**逐字**比较, 容差用例必然 DIFF。另两条查发射的 helper 名与 `import src` 的分派单元。
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 复数与实数并列，两者必须在同一个程序里各自走对的重载。
PROG = """\
      PROGRAM SQRTDISP
      IMPLICIT NONE
      COMPLEX Z, W
      REAL R
      Z = (-1.0, 1.0)
      W = SQRT(Z)
      R = SQRT(4.0)
      PRINT '(A,2F14.7)', 'C', W
      PRINT '(A,F14.7)', 'R', R
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path: Path, text: str, name="s.f"):
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True, exist_ok=True)
    (src / name).write_text(text)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob(f"**/{name.rsplit('.', 1)[0]}.cpp"))
    assert cpp, ("no .cpp emitted:\n" + (r.stdout or "")[-1200:]
                 + (r.stderr or "")[-400:])
    return out, cpp[0]


def test_complex_sqrt_takes_the_complex_helper(tmp_path):
    """发射红线：复数实参 → `f2c::csqrt`；实数仍是 `std::sqrt`。"""
    out, cpp = _convert(tmp_path, PROG)
    text = cpp.read_text()
    assert "f2c::csqrt(z)" in text, (
        "`SQRT(复数)` 必须发 `f2c::csqrt` —— `f2c_c8` 不是 `std::complex`，\n"
        "`std::sqrt` 会逐分量开方并给出 NaN：\n"
        + "\n".join(ln for ln in text.splitlines() if "sqrt" in ln.lower()))
    assert re.search(r"std::sqrt\(\s*4\.0f?\s*\)", text), (
        "反向红线：`SQRT(实数)` 必须仍是 `std::sqrt`：\n"
        + "\n".join(ln for ln in text.splitlines() if "sqrt" in ln.lower()))


@pytest.mark.skipif(shutil.which("gfortran") is None, reason="needs gfortran")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_complex_sqrt_value_matches_gfortran(tmp_path):
    """语义红线：`SQRT((-1,1))` 必须是**复数根** `(0.455..., 1.098...)`。

    比较是**容差**比较，不是逐位比较：`f2c::csqrt` 走
    `std::sqrt(std::complex<float>)`，libstdc++ 内部经 `hypot`/double 计算
    再舍入回 float；gfortran 全程 float。两者都对，末位可差 1 ULP
    （此处 alforce 的 `0.4550899` 反而更接近精确值 `0.45508986...`，
    gfortran 的 `0.4550898` 是 float 算法的舍入）。**逐位相等不是本测试
    的诉求**，缺陷（NaN / 分量级开方）在容差下依然会被抓住 —— 分量级
    开方给出的实部是 `sqrt(2)=1.414`，与 `0.455` 相差甚远。
    """
    f = tmp_path / "s.f"
    f.write_text(PROG)
    ref = tmp_path / "ref"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:800]}"
    want = _run([str(ref)])
    assert want.returncode == 0 and want.stdout.strip(), want.stderr[:400]

    out, cpp = _convert(tmp_path, PROG)
    gen = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(ROOT / "src"), str(cpp), "-o", str(gen), "-lpthread"])
    assert r.returncode == 0, r.stderr[:1500]
    got = _run([str(gen)], cwd=str(tmp_path))
    assert got.returncode == 0, got.stderr[:400]

    def nums(s):
        # 行标签 'C'/'R' 与数值混在一起，按行取数值部分
        return {ln.split()[0]: [float(v) for v in ln.split()[1:]]
                for ln in s.strip().splitlines()}

    g, w = nums(got.stdout), nums(want.stdout)
    assert set(g) == set(w) == {"C", "R"}, (got.stdout, want.stdout)

    # 直接抓住原缺陷：分量级开方 / NaN。
    assert all(math.isfinite(v) for v in g["C"]), (
        f"复数开方给出了非有限值 {g['C']} —— "
        "`std::sqrt` 对 `f2c_c8` 匹配到了算术重载（逐分量开方）。")

    # 正确值约为 (0.455, 1.099)，且应与 gfortran 一致到 float 精度。
    assert g["C"][0] == pytest.approx(w["C"][0], rel=1e-6, abs=1e-7), (
        f"复数开方实部不对：alforce {g['C'][0]} vs gfortran {w['C'][0]}"
        f"（分量级开方会给 {math.sqrt(2.0):.7f}）")
    assert g["C"][1] == pytest.approx(w["C"][1], rel=1e-6, abs=1e-7), (
        f"复数开方虚部不对：alforce {g['C'][1]} vs gfortran {w['C'][1]}"
        "（分量级开方会给 0）")

    # 反向红线：实数开方不受影响。
    assert g["R"] == pytest.approx(w["R"], rel=1e-6), (g["R"], w["R"])


# `clahqr.f:408` 的位移表达式，最小化到只留触发性质的那一行。
_CSQ_SRC = """\
      SUBROUTINE CSQ( H, U )
      COMPLEX            H( 2, 2 ), U
      U = SQRT( H( 1, 2 ) )*SQRT( H( 2, 1 ) )
      END
"""


def test_a_complex_sqrt_dispatch_unit_uses_the_complex_helper(tmp_path):
    """同一形状的夹具：`U = SQRT(H(I-1,I))*SQRT(H(I,I-1))` 必须走复数开方。

    修复前（R52）`U` 首轮即 NaN，复数 QR 迭代永不收敛、`ced` 挂起。
    """
    out, cpp = _convert(tmp_path, _CSQ_SRC, name="csq.f")
    text = cpp.read_text()
    assert "f2c::csqrt" in text, (
        "复数开方必须用 `f2c::csqrt`（修复前 `U` 首轮即 NaN，\n"
        "复数 QR 迭代永不收敛、`ced` 挂起）：\n"
        + "\n".join(ln for ln in text.splitlines() if "sqrt" in ln.lower())[:600])


# ── 支配排名本身 ────────────────────────────────────────────────────────
# 上面"发射"红线的第一版是**按名字排序**的键列表
# `("f2c_c32", "f2c_c16", "f2c_c8", "f2c_r16", "f2c_r8", "f2c_r4", "int")`
# —— 碰巧排对了，但它把"哪个操作数支配"写成了运行期名字的字典序：任何人
# 按字母序重排（`"f2c_c8" < "f2c_r4"` 仍成立，但 `c16`/`r16` 就不是了）、
# 或新增一个类，都会静默改掉语义。排名是**类型**的事实，应该由类型来定。
# 这里直接钉住权威函数，而不是钉住某次发射结果。

def _t(name, size):
    from src.cpp_ir.cpp_types import CppFundamentalType
    return CppFundamentalType(name=name, size=size)


def test_the_dominant_key_rank_is_by_type_not_by_name():
    """复数支配实数（SQRT 靠这条选 `f2c::csqrt`）；同类取更宽。"""
    sys.path.insert(0, str(ROOT))
    from src.intrinsics import dominant_type_key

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
    from src.cpp_ir.cpp_types import CppArrayType
    from src.intrinsics import dominant_type_key

    arr_r8 = CppArrayType(element_type=_t("f2c_r8", 8), extents=["10"])
    assert dominant_type_key([arr_r8]) == "f2c_r8"
    assert dominant_type_key([arr_r8, _t("f2c_r4", 4)]) == "f2c_r8"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
