C CODEGEN_CHECK
C 命名 KIND 后缀必须解析成数值 kind —— 否则 `REAL(WP)` 按错宽度发射。
C
C 语料事实: BLAS/SRC/dnrm2.f90:90 用 `integer, parameter :: wp = kind(1.d0)`
C 再写 `real(wp), parameter :: tsml = real(radix(0._wp), wp)**...`。wp 没被折叠时
C 机器参数按**单精度**算, tsml 从 2^-511 变成 2^-63, 1e-200 这类小量被误判成
C "大数" —— SVD 类 driver 因此早退, 占检查缺口 79%。
C
C 判据落在**字面量的后缀**上 (双精度不带 `f`, 单精度带), 这是幅宽在生成码里的
C 可读形态。a/b 用 `kind(1.d0)`; e/f 用显式 `1.0_8` / `1.0_4` —— 它们在两个
C 配置下都成立。c/d 用 `kind(1.0)`, 而 i8 配置带 `--real8`(默认 REAL 变 8),
C 那里 c/d 会变成不带后缀的双精度, 故那两条只能 [I4]。
C CHECK: HAS a = 1.0E-200;
C CHECK: HAS b = 1.0;
C CHECK[I4]: HAS c = 1.0E-30f;
C CHECK[I4]: HAS d = 1.0f;
C CHECK: HAS e = 1.0;
C CHECK: HAS f = 1.0f;
      SUBROUTINE KINDPROBE(A, B, C, D, E, F)
      INTEGER, PARAMETER :: WP = KIND(1.D0)
      INTEGER, PARAMETER :: SP = KIND(1.0)
      REAL(WP) :: A, B
      REAL(SP) :: C, D
      REAL     :: E, F
      A = 1.0E-200_WP
      B = 1.0_WP
      C = 1.0E-30_SP
      D = 1.0_SP
      E = 1.0_8
      F = 1.0_4
      END
