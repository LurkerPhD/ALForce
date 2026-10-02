! CODEGEN_CHECK
! `KIND=` 是**类型选择子**, 不是操作数: 剔除后调用只剩真正的操作数, 且结果种类
! 由它决定 (漏掉选择子但留着单精度 helper 是 R90 的另一半 —— 编得过、看着对,
! 但声明为 COMPLEX(8) 的 CMPLX 静默丢了半个尾数)。
!
! 语料形状: cgedmd.f90:1012 的 `CMPLX(RWORK(N+i),ZERO,KIND=WP)*W(i,j)`,
! 8 个文件 228 处。`WP` 是 `INTEGER, PARAMETER :: real32`, **没有存储**,
! 发射出来就是未声明 —— 所以 KIND 选择子的名字一个都不许出现在实参里。
!
! 四种拼写同处一个 TU: KIND=wp (PARAMETER) / KIND=8 / KIND=real64 / 无 KIND。
! 逐个断言两件事: ①没有选择子名字漏进去; ②选对了 ctor。
! (实参里的 `0.0f` / `0.0` 后缀是配置相关的: i8 带 `--real8`, 那个 `0.0_wp`
!  虽仍是 4 字节, 字面量却按默认 REAL 拼成 `0.0`。故含第二操作数的三条只 [I4];
!  `(rw(4), zi)` 那条两边同形, 无 qual。)
! CHECK[I4]: HAS f2c::cmplx_float(rw(1), 0.0f)
! CHECK[I4]: HAS f2c::cmplx_double(rw(2), 0.0f)
! CHECK[I4]: HAS f2c::cmplx_double(rw(3), 0.0f)
! CHECK: HAS f2c::cmplx_float(rw(4), zi)
! (`NOT KIND` 本是这条的裸写法, 但头保护宏由文件名派生 —— 文件名一旦含 `kind`,
!  宏 `..._KIND_..._H` 就会命中它。故断言写成两个**具体泄漏形态**: 合法调用的
!  实参表是 `(rw(1), 0.0f)`, 漏了选择子才会多一个参数。)
! CHECK: NOT cmplx_float(rw(1), 0.0f, wp)
! CHECK: NOT cmplx_double(rw(2), 0.0f, 8)
subroutine tall( rw, zi, w )
  use, intrinsic :: iso_fortran_env, only: real32, real64
  implicit none
  integer, parameter :: wp = real32
  real(wp) :: rw(*), w(*)
  real(8)  :: zi
  w(1) = CMPLX(rw(1), 0.0_wp, KIND=wp)     * w(1)
  w(2) = CMPLX(rw(2), 0.0_wp, KIND=8)      * w(2)
  w(3) = CMPLX(rw(3), 0.0_wp, KIND=real64) * w(3)
  w(4) = CMPLX(rw(4), zi)                  * w(4)
end subroutine
