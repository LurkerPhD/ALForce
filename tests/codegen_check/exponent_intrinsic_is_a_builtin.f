C CODEGEN_CHECK
C EXPONENT 是标准内建, 必须内联到运行期, 不能发射成外部过程。
C
C 语料事实 (eddM2 baseline 链接失败, SRC/strsyl3.cpp:243, 源码 strsyl3.f:488):
C
C       INTRINSIC          ABS, EXPONENT, MAX, MIN, REAL
C       BUF = BUF*2.E0**EXPONENT( SCALOC )
C
C 发射成 F2C_ABI_PROC(exponent)(f2c_arg(scaloc)), 于是
C
C       ld: undefined reference to `exponent_'
C
C 根因是内建表不完整: EXPONENT 只在 INTEGER_RETURNING_INTRINSICS(那是"返回
C 什么类型"的表), 不在 FORTRAN_INTRINSIC_TO_C / INTRINSIC_NAMES(那才是
C "这是不是一个内建"的判据), 于是 is_intrinsic=False, 走用户过程调用。
C
C INTRINSIC 属性声明不是原因 —— 受控实测: 去掉声明同样错。
C
C 运行期的语义(frexp 的指数)由 tests/runtime/exponent_intrinsic_matches_gfortran
C 断言; 这里只钉发射形态。
C
C 别在这段说明里拼出下面那两行的前缀: 一个断言的模式是**整行剩下的全部
C 内容**, 在 prose 里写一个例子会造出一条真断言(这个文件第一版就是这样红的)。
C CHECK: HAS f2c::exponent
C CHECK: NOT F2C_ABI_PROC(exponent)
      SUBROUTINE EXPINT( SCALOC, BUF )
      REAL               SCALOC, BUF
      INTRINSIC          ABS, EXPONENT, MAX, MIN, REAL
      BUF = BUF*2.E0**EXPONENT( SCALOC )
      END
