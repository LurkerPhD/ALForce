! CODEGEN_CHECK
! 反向红线: REAL 的归约**不许**被拖成 INTEGER 内建 —— 那会把浮点运算变成整数。
!
! 姊妹条 integer_reduction_keeps_the_integer_helper.f90 钉的是正向: INTEGER 的
! MAX/MIN 在任意嵌套下都必须选 `max_int`/`min_int`。两条合起来钉死"类型定向
! 派发"这一条性质的两面 —— 只钉一面, 派发退化成按**名字序**选中也会全绿。
!
! 判据是发射的 helper 名: DOUBLE PRECISION 的 MAX -> `f2c::max_double`, 且不得
! 出现整数版。宽度相关: 夹具显式写 `real*8`, 所以在 i4/i8、gfortran/ifort 四个
! 配置里 REAL*8 都是 f2c_r8 —— 断言不带限定。
! CHECK: HAS max_double
! CHECK: NOT max_int
subroutine t( x, y, r )
  implicit none
  real*8   x, y, r
  r = MAX( x, y )
end subroutine
