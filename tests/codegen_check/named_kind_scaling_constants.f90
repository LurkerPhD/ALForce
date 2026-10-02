! CODEGEN_CHECK
! 命名 KIND 下的机器参数常量必须是**双精度**算出来的值。
!
! 语料事实: BLAS/SRC/dnrm2.f90:90 —— `wp = kind(1.d0)` 没折叠时这些常量按单精度
! 算, tsml 从 1.49e-154 变成 1.08e-19(2^-63)。判据钉住**具体数值**: 它们是
! 编译期常量, 值就是那个值; 单精度版是 1.0842021724855044e-19 / 4.5e15。
!
! (两个配置下 wp 都等于 8 —— `kind(1.d0)` 不受 --real8 影响 —— 故无 qual。)
! CHECK: HAS tsml = 1.4916681462400413e-154;
! CHECK: HAS tbig = 1.997919072202235e+146;
subroutine kindconst( a )
   implicit none
   integer, parameter :: wp = kind(1.d0)
   real(wp), parameter :: tsml = real(radix(0._wp), wp)**ceiling( &
       (minexponent(0._wp) - 1) * 0.5_wp)
   real(wp), parameter :: tbig = real(radix(0._wp), wp)**floor( &
       (maxexponent(0._wp) - digits(0._wp) + 1) * 0.5_wp)
   real(wp) :: a
   a = a + tsml + tbig
end subroutine kindconst
