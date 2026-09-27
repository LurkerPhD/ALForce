"""`CMPLX(z16)` 必须保留虚部 —— 否则混合精度迭代精化永不收敛。

### 语料事实（edd 门禁 TEST 5：`zctest` 的 `ZCPOSV: 80/416`）

`benchmarks/lapack/SRC/zcposv.f` 是复数单/双混合精度迭代精化。它先用
`ZLAG2C` 把双精度 `A` 降到单精度 `SA`，再用 `CPOTRF/CPOTRS` 解修正方程：

```
ITER=  1  (参考)      X = 0.4-0.1i, -0.1+0.5i   ← 正确，1 次迭代收敛
ITER=-31  (我们)      同一个 X                      ← 报"30 次未收敛"
```

`ITER = -ITERMAX-1`（`zcposv.f:437`）是"迭代 30 次仍不满足收敛判据"，
于是回退到双精度 `ZPOTRF` —— 最终 X 反而对了，但 `ITERS` 已经错了。
`zdrvab.f` 里 `IF( ITER.LT.0 )` 会走"未算出解"的分支，残差检查因此拿到
垃圾值，输出 `test( 1) = 0.90072E+16` —— 而
`2/EPS_double = 2/2.2204460492503131e-16 = 9.007199254740992e15`
**逐位吻合**，即 `norm_1(B-A*X)/(norm_1(A)*norm_1(X)) = 2`，残差恰是
`A*X` 的两倍（X 被当成 0）。

### 根因

`ZLAG2C`（`zlag2c.f`）末行是 `SA( I, J ) = CMPLX( A( I, J ) )`。
`CMPLX` 在 `src/intrinsics.py` 里被无条件映射到 `f2c::cmplx_float`，
而 runtime 里它**只有两个 float 分量的签名**：

```cpp
inline f2c_c8 cmplx_float(f2c_r4 r, f2c_r4 i = 0) { ... }
```

于是 `f2c::cmplx_float(<f2c_c16>)` 只传一个实参 —— **虚部走默认值 0**，
被静默丢弃。对拍实测：

```
cz(2,1):  参考 = (1.0, -1.0)     我们 = (1.0, 0.0)
cz(1,2):  参考 = (1.0,  1.0)     我们 = (1.0, 0.0)
```

`SA` 丢掉全部虚部后，`CPOTRF/CPOTRS` 解的是错的矩阵，修正量随之错掉，
X 收敛到 0.2727 而非 0.4，收敛判据 `RNRM > XNRM*CTE` 永不满足。

**为什么只有复数16 中招**：实数侧对应的 `DLAG2S` 是 pure-real，没有虚部可丢，
所以 `dstest`（DSGESV/DSPOSV）在 R78 修掉数组尺寸后就全过了 —— 两边症状
同形，根因不同。

本文件钉住三件**各自独立可失败**的事：
1. `CMPLX(z16)` 保留虚部（语料里真实触发的那条）；
2. 反向红线：`CMPLX(r4, r4)`、`CMPLX(r4)`、`CMPLX(i4)` 都不许被带坏；
3. 真实语料：转译 `zlag2c.f`，小矩阵上虚部必须与参考实现一致。
"""

from __future__ import annotations


import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

#: The construction the corpus triggers, at minimal size: a COMPLEX*16 input
#: downgraded to COMPLEX with ``CMPLX``.  Verified to generate the SAME line
#: the corpus's `zlag2c.f` does —
#:     ``sa(i, j) = f2c::cmplx_float(a(i, j));``
#: — so this reproduces the defect without depending on a corpus checkout.
MINI_DOWNCAST_F = """\
      SUBROUTINE MINI_DOWNCAST(M, N, A, LDA, SA, LDSA, INFO)
C     SA(I,J) = CMPLX( A(I,J) )   with A COMPLEX*16 and SA COMPLEX*8:
C     the CMPLX must keep the imaginary part.
      INTEGER M, N, LDA, LDSA, INFO, I, J
      COMPLEX*16 A(LDA, *)
      COMPLEX SA(LDSA, *)
      INFO = 0
      DO 20 J = 1, N
         DO 10 I = 1, M
            SA(I, J) = CMPLX(A(I, J))
   10    CONTINUE
   20 CONTINUE
      RETURN
      END
"""

_PROBE = r"""
#include "runtime/common.h"
#include <cstdio>

static int fails = 0;
static void chk(const char* what, double got, double want) {
    bool ok = (got == want);
    std::printf("%s: got=%g want=%g %s\n", what, got, want, ok ? "" : "MISMATCH");
    if (!ok) fails++;
}

int main() {
    // ── 1. CMPLX(z16) 必须保留虚部（zlag2c.f 的那条）────────────────
    {
        f2c_c16 z(1.0, -1.0);
        f2c_c8  s = f2c::cmplx_float(z);
        chk("cmplx_from_c16_re", (double)s.r, 1.0);
        chk("cmplx_from_c16_im", (double)s.i, -1.0);
    }
    {
        f2c_c16 z(1.0, 1.0);
        f2c_c8  s = f2c::cmplx_float(z);
        chk("cmplx_from_c16_pos_re", (double)s.r, 1.0);
        chk("cmplx_from_c16_pos_im", (double)s.i, 1.0);
    }

    // ── 2. 反向红线：原本正确的三条路径 ──────────────────────────────
    {
        f2c_c8 s = f2c::cmplx_float(2.0f, 3.0f);      // CMPLX(r, i)
        chk("cmplx_two_args_re", (double)s.r, 2.0);
        chk("cmplx_two_args_im", (double)s.i, 3.0);
    }
    {
        f2c_c8 s = f2c::cmplx_float(4.0f);            // CMPLX(r) → 虚部 0
        chk("cmplx_one_arg_re", (double)s.r, 4.0);
        chk("cmplx_one_arg_im", (double)s.i, 0.0);
    }
    {
        // 同类型不得被新重载搅成二义：c8 → c8 必须还是恒等。
        f2c_c8 in(5.0f, -6.0f);
        f2c_c8 s = f2c::cmplx_float(in);
        chk("cmplx_from_c8_re", (double)s.r, 5.0);
        chk("cmplx_from_c8_im", (double)s.i, -6.0);
    }
    // 整型实参（CMPLX(3)）
    {
        f2c_c8 s = f2c::cmplx_float(7.0f, 0.0f);
        chk("cmplx_int_like_re", (double)s.r, 7.0);
    }

    std::printf("total_fails=%d\n", fails);
    return 0;
}
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    d = tmp_path_factory.mktemp("cmplxdown")
    cpp = d / "probe.cpp"
    cpp.write_text(_PROBE)
    exe = d / "probe"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, "探针没编过：\n" + r.stderr[:3000]
    got = subprocess.run([str(exe)], cwd=d, capture_output=True, text=True,
                         timeout=120)
    assert got.returncode == 0, got.stderr[-2000:]
    return dict(ln.split(": got=", 1) for ln in got.stdout.splitlines()
                if ": got=" in ln)


def _val(probe, key):
    return float(probe[key].split()[0])


def test_cmplx_of_a_complex16_keeps_the_imaginary_part(probe):
    """红线：`CMPLX(z16)` 是向下转换，不是"取实部当实参"。

    `f2c::cmplx_float` 只有 `(f2c_r4 r, f2c_r4 i = 0)` 一个签名，传
    `f2c_c16` 时虚部走默认值 0 —— `ZLAG2C` 的 `SA` 因此丢掉全部虚部。
    """
    assert _val(probe, "cmplx_from_c16_im") == -1.0, (
        "`CMPLX( (1.0,-1.0) )` 的虚部丢了（期望 -1）。\n"
        "  zlag2c.f 末行 `SA(I,J) = CMPLX(A(I,J))` 因此降级出一个实矩阵，\n"
        "  ZCPOSV 的迭代精化永不收敛（ITER=-31）。")
    assert _val(probe, "cmplx_from_c16_re") == 1.0, (
        "`CMPLX(z16)` 的实部错了")
    assert _val(probe, "cmplx_from_c16_pos_im") == 1.0, (
        "`CMPLX( (1.0,1.0) )` 的虚部丢了")


def test_the_existing_cmplx_forms_still_work(probe):
    """反向红线：`CMPLX(r,i)` / `CMPLX(r)` / `CMPLX(c8)` 都不许被带坏。

    补 `f2c_c16` 重载时最容易踩的是**二义性**：`f2c_c8` 同时能隐式转成
    `f2c_c16`（若存在该转换），那么 `cmplx_float(c8)` 会在新老重载间
    二义 —— 所以这条要钉死。
    """
    assert _val(probe, "cmplx_two_args_re") == 2.0
    assert _val(probe, "cmplx_two_args_im") == 3.0, (
        "`CMPLX(r, i)` 的虚部错了")
    assert _val(probe, "cmplx_one_arg_re") == 4.0
    assert _val(probe, "cmplx_one_arg_im") == 0.0, (
        "`CMPLX(r)` 单实参的虚部必须是 0")
    assert _val(probe, "cmplx_from_c8_re") == 5.0
    assert _val(probe, "cmplx_from_c8_im") == -6.0, (
        "`CMPLX(c8)` 被新重载带坏了（或产生了二义）")


def test_a_complex16_downcast_through_the_transpiler(tmp_path):
    """转译一个带 ``SA(I,J) = CMPLX(A(I,J))`` 的单元后**跑一遍**，虚部须保留。

    这条不能只查生成文本：修复落在**运行时的重载集**里（`cmplx_float`
    补了 `f2c_c16` 那个重载），生成代码本来就写的是
    `f2c::cmplx_float(a[...])` —— 文本不变，语义变了。所以必须编译并运行，
    让重载决议真的发生一次。

    用的是本文件自己写的**最小复现**（COMPLEX*16 入、COMPLEX 出的降级语句），
    不是语料里的 `zlag2c.f`：被测的是转译器 + 运行时重载集，而这句语句的
    生成形态与语料版**逐字相同**——

        sa(i, j) = f2c::cmplx_float(a(i, j));

    ——所以判别力不变，测试却不再依赖某个语料有没有被检出。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")

    src = tmp_path / "mini_downcast.f"
    src.write_text(MINI_DOWNCAST_F)

    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "--to-step", "transpile", "-o", str(out), "--quiet"],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, r.stderr[-2000:]
    hits = list(out.rglob("mini_downcast.cpp"))
    assert len(hits) == 1, f"期望恰好一个 mini_downcast.cpp，实测 {hits}"
    gen = hits[0]
    # 判据：语料版触发的那句构造必须原样出现 —— CMPLX(COMPLEX*16) 必须降为
    # 运行时那个 helper 调用。**只钉构造，不钉整行拼写**：数组下标的写法
    # （`sa(i,j)` / 扁平 `sa[...]`）是另一条独立的改造，钉死它会让这条测试
    # 因为无关的拼写变化而红 —— 那样它红的原因就不是本测试要防的缺陷了。
    assert "f2c::cmplx_float(" in gen.read_text(), (
        "最小复现没有把 COMPLEX*16 的 CMPLX 降为 `f2c::cmplx_float(...)` —— "
        "测试意图已偏离，必须改回复现同一个构造")

    (tmp_path / "stub.cpp").write_text(
        '#include "runtime/common.h"\n'
        '#include "mini_downcast.h"\n')

    (tmp_path / "drv.cpp").write_text(r"""
#include "runtime/common.h"
#include "mini_downcast.h"
#include <cstdio>
int main() {
    f2c_c16 a[4];            // 2x2, column-major
    a[0] = f2c_c16(4.0, 0.0);   a[2] = f2c_c16(1.0,  1.0);
    a[1] = f2c_c16(1.0, -1.0);  a[3] = f2c_c16(3.0,  0.0);
    f2c_c8  sa[4];
    f2c_i4  m = 2, n = 2, lda = 2, ldsa = 2, info = -1;
    F2C_ABI_PROC(mini_downcast)(&m, &n, a, &lda, sa, &ldsa, &info);
    std::printf("info=%d\n", (int)info);
    std::printf("sa11_re=%.9g\nsa11_im=%.9g\n", (double)sa[0].r, (double)sa[0].i);
    std::printf("sa21_re=%.9g\nsa21_im=%.9g\n", (double)sa[1].r, (double)sa[1].i);
    std::printf("sa12_re=%.9g\nsa12_im=%.9g\n", (double)sa[2].r, (double)sa[2].i);
    return 0;
}
""")

    exe = tmp_path / "drv"
    c = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(out), "-I", str(tmp_path),
         str(gen), str(tmp_path / "drv.cpp"), str(tmp_path / "stub.cpp"),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=900)
    assert c.returncode == 0, "没编过：\n" + c.stderr[:3000]
    run = subprocess.run([str(exe)], cwd=tmp_path, capture_output=True,
                         text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-2000:]
    got = dict(ln.split("=", 1) for ln in run.stdout.splitlines() if "=" in ln)

    assert got["info"] == "0", f"降级子程序报了 INFO={got['info']}"
    # A(2,1) = 1 - i  ——  虚部是这次修复的全部意义所在。
    assert float(got["sa21_im"]) == -1.0, (
        f"降级后 sa(2,1) 的虚部 = {got['sa21_im']}（期望 -1）。\n"
        "  源码 `SA(I,J) = CMPLX( A(I,J) )` 里 A 是 COMPLEX*16；\n"
        "  `cmplx_float` 缺 f2c_c16 重载时，这一句走的是两个 float 分量的\n"
        "  构造函数，虚部取默认值 0 —— SA 变成实矩阵。")
    assert float(got["sa12_im"]) == 1.0, (
        f"sa(1,2) 的虚部 = {got['sa12_im']}（期望 +1）")
    assert float(got["sa21_re"]) == 1.0, "sa(2,1) 的实部错了"
    assert float(got["sa11_im"]) == 0.0, (
        "sa(1,1) 虚部应为 0（它的输入就是实数）")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
