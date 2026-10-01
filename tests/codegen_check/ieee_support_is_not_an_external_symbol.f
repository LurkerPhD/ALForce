C CODEGEN_CHECK
C IEEE_SUPPORT_* 是 IEEE_ARITHMETIC 的模块过程, 不能发射成同名外部符号。
C
C 语料事实 (eddM2 baseline 链接失败, 源码 ieeeck.f:80-82): ieeeck.f 经
C `USE, INTRINSIC :: IEEE_ARITHMETIC` 引入这些查询。gfortran 给模块过程
C **mangled** 名 (__ieee_arithmetic_MOD_ieee_support_inf_4), 而 deepf2c 发射
C 裸的 ieee_support_inf_ —— 该符号不存在于任何地方。
C
C 运行期恒为 .TRUE. 那一半由 tests/runtime/ieee_support_is_true_like_gfortran
C 断言; 这里只钉发射形态。
C
C 正反成对: 只有负向断言时, 一个把调用整个删掉的发射器也能通过。
C CHECK: NOT F2C_ABI_PROC(ieee_support)
C CHECK: HAS f2c::ieee_support_inf
C CHECK: HAS f2c::ieee_support_nan
      INTEGER FUNCTION IEEPROBE( ISPEC, ONE )
      USE, INTRINSIC :: IEEE_ARITHMETIC, ONLY:
     &                                     IEEE_SUPPORT_INF,
     &                                     IEEE_SUPPORT_NAN
      IMPLICIT NONE
      INTEGER            ISPEC
      REAL               ONE
      IEEPROBE = 1
      IF ( .NOT.IEEE_SUPPORT_INF(ONE) ) THEN
         IEEPROBE = 0
      END IF
      IF ( .NOT.IEEE_SUPPORT_NAN(ONE) ) THEN
         IEEPROBE = 0
      END IF
      RETURN
      END
