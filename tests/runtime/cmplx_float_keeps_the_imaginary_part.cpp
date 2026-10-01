// `CMPLX(z16)` 必须保留虚部 —— 否则混合精度迭代精化永不收敛。
//
// ### 语料事实（edd 门禁 TEST 5：`zctest` 的 `ZCPOSV: 80/416`）
//
// `benchmarks/lapack/SRC/zcposv.f` 是复数单/双混合精度迭代精化。它先用
// `ZLAG2C` 把双精度 `A` 降到单精度 `SA`，再用 `CPOTRF/CPOTRS` 解修正方程：
//
//     ITER=  1  (参考)      X = 0.4-0.1i, -0.1+0.5i   ← 正确，1 次迭代收敛
//     ITER=-31  (我们)      同一个 X                      ← 报"30 次未收敛"
//
// `ITER = -ITERMAX-1`（`zcposv.f:437`）是"迭代 30 次仍不满足收敛判据"，
// 于是回退到双精度 `ZPOTRF` —— 最终 X 反而对了，但 `ITERS` 已经错了。
// `zdrvab.f` 里 `IF( ITER.LT.0 )` 会走"未算出解"的分支，残差检查因此拿到
// 垃圾值，输出 `test( 1) = 0.90072E+16` —— 而
// `2/EPS_double = 2/2.2204460492503131e-16 = 9.007199254740992e15`
// **逐位吻合**，即 `norm_1(B-A*X)/(norm_1(A)*norm_1(X)) = 2`，残差恰是
// `A*X` 的两倍（X 被当成 0）。
//
// ### 根因
//
// `ZLAG2C`（`zlag2c.f`）末行是 `SA( I, J ) = CMPLX( A( I, J ) )`。
// `CMPLX` 在 `src/intrinsics.py` 里被无条件映射到 `f2c::cmplx_float`，
// 而 runtime 里它**只有两个 float 分量的签名**：
//
//     inline f2c_c8 cmplx_float(f2c_r4 r, f2c_r4 i = 0) { ... }
//
// 于是 `f2c::cmplx_float(<f2c_c16>)` 只传一个实参 —— **虚部走默认值 0**，
// 被静默丢弃。对拍实测：
//
//     cz(2,1):  参考 = (1.0, -1.0)     我们 = (1.0, 0.0)
//     cz(1,2):  参考 = (1.0,  1.0)     我们 = (1.0, 0.0)
//
// `SA` 丢掉全部虚部后，`CPOTRF/CPOTRS` 解的是错的矩阵，修正量随之错掉，
// X 收敛到 0.2727 而非 0.4，收敛判据 `RNRM > XNRM*CTE` 永不满足。
//
// **为什么只有复数16 中招**：实数侧对应的 `DLAG2S` 是 pure-real，没有虚部可丢，
// 所以 `dstest`（DSGESV/DSPOSV）在 R78 修掉数组尺寸后就全过了 —— 两边症状
// 同形，根因不同。
//
// 迁自 tests/unit/test_complex16_downcast_keeps_imag.py 的前两个测试：
// 原探针自己 spawn g++、自己 chk() 并解析 stdout，这里换成 check.h 直接断言。
#include "runtime/common.h"

#include "check.h"

int main() {
    // ── 1. CMPLX(z16) 必须保留虚部（zlag2c.f 的那条）────────────────
    {
        f2c_c16 z(1.0, -1.0);
        f2c_c8  s = f2c::cmplx_float(z);
        CHECK_EQ((double)s.r, 1.0);
        CHECK_EQ((double)s.i, -1.0);
    }
    {
        f2c_c16 z(1.0, 1.0);
        f2c_c8  s = f2c::cmplx_float(z);
        CHECK_EQ((double)s.r, 1.0);
        CHECK_EQ((double)s.i, 1.0);
    }

    // ── 2. 反向红线：原本正确的几条路径 ──────────────────────────────
    // 补 `f2c_c16` 重载时最容易踩的是**二义性**：`f2c_c8` 若能隐式转成
    // `f2c_c16`，`cmplx_float(c8)` 就会在新老重载间二义 —— 所以这条要钉死。
    {
        f2c_c8 s = f2c::cmplx_float(2.0f, 3.0f);      // CMPLX(r, i)
        CHECK_EQ((double)s.r, 2.0);
        CHECK_EQ((double)s.i, 3.0);
    }
    {
        f2c_c8 s = f2c::cmplx_float(4.0f);            // CMPLX(r) → 虚部 0
        CHECK_EQ((double)s.r, 4.0);
        CHECK_EQ((double)s.i, 0.0);
    }
    {
        f2c_c8 in(5.0f, -6.0f);                       // c8 → c8 必须还是恒等
        f2c_c8 s = f2c::cmplx_float(in);
        CHECK_EQ((double)s.r, 5.0);
        CHECK_EQ((double)s.i, -6.0);
    }

    return rt_check::done();
}
