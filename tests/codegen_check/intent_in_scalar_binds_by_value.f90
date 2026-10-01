! CODEGEN_CHECK
! INTENT(IN) 标量哑元必须**按值**绑定, 不是按引用。
!
! ABI 把每个标量哑元都当 void* 传, deref 块再恢复出一个带类型的别名。当那个
! 别名是**引用**时, 编译器必须每条语句重新载入它 —— 因为经别的哑元做的写可能
! 别名到调用方内存, 而本项目强制 -fno-strict-aliasing, 它不许假设相反。
! 实测(tests/perf/perf_elem_dummy_update.f): 引用形态 81 条指令含 7 次这样的
! 重载, 按值 43 条含 2 次, 0.22s -> 0.11s(那个复现 6.70x -> 1.11x)。
!
! 按值对 INTENT(IN) 哑元安全是**标准**保证的, 不是扫 body 扫出来的:
! Fortran 禁止把 INTENT(IN) 实参传给可定义的哑元(F2018 15.5.2.4), 所以被调方
! 够得到的任何东西都写不到它。这就是本文件不枚举写路径的原因 —— 早先两次
! 枚举(先扫 &x/x.data(), 再连调用实参一起扫)打挂了全部 485 个 MYSTRAN deck。
! 判据是**声明的契约**, 所以没有微妙可错的地方。
!
! integer 那条带宽度限定: 默认 INTEGER 在 i8 构建里是 f2c_i8, 不限定就会
! 让本文件只在 i4 下成立。real(8) 那几条与宽度无关, 不带限定。
!
! 反向红线(INOUT / 无 INTENT 必须保持引用)一并断言 —— 只测正向的话,
! "全都按值" 这种把写丢掉的实现也能过。
! CHECK: HAS const f2c_r8 a = *static_cast<f2c_r8*>(_p_a)
! CHECK: NOT f2c_r8& a = *static_cast<f2c_r8*>(_p_a)
! CHECK: HAS const f2c_r8 s = *static_cast<f2c_r8*>(_p_s)
! CHECK: NOT f2c_r8& s = *static_cast<f2c_r8*>(_p_s)
! CHECK: HAS f2c_r8& m = *static_cast<f2c_r8*>(_p_m)
! CHECK[I4]: HAS const f2c_i4 k = *static_cast<f2c_i4*>(_p_k)
! CHECK[I8]: HAS const f2c_i8 k = *static_cast<f2c_i8*>(_p_k)
! CHECK[I4]: HAS f2c_i4& n = *static_cast<f2c_i4*>(_p_n)
! CHECK[I8]: HAS f2c_i8& n = *static_cast<f2c_i8*>(_p_n)
! CHECK[I4]: NOT f2c_i4& k = *static_cast<f2c_i4*>(_p_k)
! CHECK[I8]: NOT f2c_i8& k = *static_cast<f2c_i8*>(_p_k)

subroutine mixed(a, k, m, n)
  real(8), intent(in)    :: a
  integer, intent(in)    :: k
  real(8), intent(inout) :: m
  integer                :: n
  integer :: i
  n = k
  do i = 1, n
    m = m + a * k
  enddo
end subroutine

subroutine forwarded(s, t)
  real(8), intent(in) :: s
  real(8) :: t
  call sink(s)
  t = s
end subroutine

subroutine sink(u)
  real(8) :: u
  u = u + 1.0d0
end subroutine
