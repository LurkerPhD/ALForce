! CODEGEN_CHECK
! INTEGER 的 MAX/MIN 在**任意嵌套**下都必须是 INTEGER 内建 (`f2c::max_int`/`min_int`),
! 不许被拖到浮点版 (`max_double`/`min_double`) —— 那会把整数运算变成浮点,
! 大整数下静默丢精度。
!
! 三种嵌套: 平铺 / 穿过算术再嵌一层 / 直接嵌套。判据是发射的 helper 名。
! (并列的另一条 `test_a_real_reduction_is_not_dragged_to_integer` 是反向红线:
!  REAL 的归约不许被拖成 INTEGER, 在 tests/unit 里查同一张表, 留 unit。)
! CHECK: HAS f2c::max_int(m, n)
! CHECK: HAS f2c::min_int(m, n)
! CHECK: NOT max_double
! CHECK: NOT min_double
subroutine t( m, n, k, mwrsdd, mlrwrk )
  implicit none
  integer  m, n, k, mwrsdd, mlrwrk
  mwrsdd = 2*MIN(m,n)*MIN(m,n)+2*MIN(m,n)+MAX(m,n)
  mlrwrk = MAX( mlrwrk, n + MAX( 5*MIN(m,n)*MIN(m,n)+7*MIN(m,n), &
       2*MAX(m,n)*MIN(m,n) + 2*MIN(m,n)*MIN(m,n) + MIN(m,n) ) )
  k = MAX( MAX(m,n), MAX(n,m) )
end subroutine
