! gap_keyword_dummy_name_unescaped_in_extent_variant — 判别变体
!
! 判别轴: 主体算例 (gap_keyword_dummy_name_unescaped_in_extent) 用的哑元名是
!   C++ 关键字 `default`; 本变体换成与 **Fortran 内建同名** 的 `size`, 并且把
!   转发写成 **表达式形态的函数调用** (而非 CALL 语句)。
!
! 该变体专门让下列"代理修法"失败, 从而证明修复键在语义权威上:
!   * 只对 `default` 这个名字特判 —— 这里根本不含 `default`;
!   * 只把 `.data()` 换成 `.base()` 而仍用 Fortran 原名拼 extent —— 本变体
!     声明的标识符是 `size_` (内建同名, ABI 边界改名), 原名拼不出声明;
!   * 只修 CALL 语句那条路径 —— 本变体的转发点在**表达式**(函数调用)里,
!     走的是 `_collect_assumed_shape_dims` 这条独立实现。
!
! 两条轴 (C++ 关键字 / Fortran 内建同名) 由**同一个**权威回答: 符号表的
! `cpp_name` 列 (DeclResolutionPass 写入)。任何只覆盖其中一条轴的修法都是给
! 实例打特判。
!
! Fortran:  PASS (gfortran/ifort, i4/i8)
! alforce:  修复前 —— 生成 `size.extent(0)` 而体内绑的是 `size_` (BUILD_FAIL);
!           修复后 —— `size_.extent(0)`, 编译并运行 PASS。

module gap_esc2_mod
  implicit none
contains

  ! 被转发到的那一端: 接受假定形状数组。
  integer function total(a)
    integer, dimension(:), intent(in) :: a
    total = a(1) + a(2) + a(3)
  end function total

  ! 转发端: `size` 与内建 SIZE 同名 ⇒ ABI 边界改名为 `size_`。
  subroutine forwarder(size, out)
    integer, dimension(:), intent(in) :: size
    integer, intent(out) :: out
    out = total(size)          ! 表达式形态调用, 假定形状数组实参
  end subroutine forwarder

end module gap_esc2_mod

program gap_keyword_dummy_name_unescaped_in_extent_variant
  use gap_esc2_mod
  implicit none
  integer :: v(3)
  integer :: r

  v = [5, 6, 7]
  call forwarder(v, r)

  if (r == 18) then
    write(*,'(A,I0,A)') &
      'gap_keyword_dummy_name_unescaped_in_extent_variant: PASS (', r, ')'
  else
    write(*,'(A,I0,A)') &
      'gap_keyword_dummy_name_unescaped_in_extent_variant: FAIL (', r, ')'
    call exit(1)
  end if
end program gap_keyword_dummy_name_unescaped_in_extent_variant
