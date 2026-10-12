! gap_optional_pointer_dummy_untyped_variant.f90
!
! 判别变体 — 把正案例(OPTIONAL **标量** POINTER 哑元)的修法钉死在
! "**按设计符绑定的形态**选择 nullify 形式"这条真轴上, 让"用设计符自己的
! cpp_type 判定是不是数组指针"这个代理修法失败。
!
! 代理修法(实测): `_nullify_is_array_pointer(target)` 读
! `target.cpp_type`, 对**标量 OPTIONAL POINTER 哑元**恰好能过正案例, 但对
! **数组 POINTER** 会走错分支 —— POINTER 的 HIR 表达式 cpp_type 是**目标**的
! 语义类型, 所以 `real, pointer :: parr(:)` 的 cpp_type 是 `f2c_r4`
! (实测 probe: expr=CppFundamentalType(f2c_r4) vs sym=CppTemplateType(
! ptr_array<f2c_r4>)), 于是数组指针被当成标量指针, 生成
! `parr = nullptr;` —— 而 `parr` 是 `f2c::ptr_array<f2c_r4>`, 没有
! `operator=(std::nullptr_t)`, 直接编译失败。
!
! 本变体因此覆盖正案例**没有**覆盖的两种绑定形态, 且都在裸名(哑元)上:
!   * 非 OPTIONAL 的数组 POINTER 哑元   (符号表形态)
!   * OPTIONAL 的数组 POINTER 哑元      (就地 (*static_cast<...>(_p_a)) 形态)
! 三者(nullify 目标分别为 scalar_ptr / ptr_array)必须走**同一个**形态判定,
! 修法必须读*存储的声明者*, 而不是设计符的语义类型。
!
! 语义: Fortran 侧 nullify 后 associated 必须为假。

module gap_optptr_var_mod
  implicit none
  private
  public :: clear_elem, clear_arr, clear_opt_arr

contains

  subroutine clear_elem(p)
    !! OPTIONAL 标量 POINTER 哑元 (正案例形态)
    real, pointer, optional :: p
    if (present(p)) nullify(p)
  end subroutine clear_elem

  subroutine clear_arr(a)
    !! 非 OPTIONAL 数组 POINTER 哑元 — 必须 a.nullify()
    real, pointer :: a(:)
    nullify(a)
  end subroutine clear_arr

  subroutine clear_opt_arr(a)
    !! OPTIONAL 数组 POINTER 哑元 — 必须 (*static_cast<ptr_array*>(_p_a)).nullify()
    real, pointer, optional :: a(:)
    if (present(a)) nullify(a)
  end subroutine clear_opt_arr

end module gap_optptr_var_mod


program gap_optional_pointer_dummy_untyped_variant
  use gap_optptr_var_mod, only: clear_elem, clear_arr, clear_opt_arr
  implicit none

  real, pointer              :: s
  real, pointer              :: ap(:)
  real, pointer              :: op(:)
  real, target               :: v(3)
  real, target               :: w(2)
  integer                    :: error_cnt

  error_cnt = 0

  v = [1.0, 2.0, 3.0]
  w = [4.0, 5.0]

  ! ---- OPTIONAL 标量 POINTER 哑元 ----
  s => v(1)
  call clear_elem(s)
  if (associated(s)) then
    print '(A)', 'FAIL: clear_elem'
    error_cnt = error_cnt + 1
  else
    print '(A)', 'PASS: clear_elem'
  end if

  ! ---- 非 OPTIONAL 数组 POINTER 哑元 ----
  ap => v
  print '(A,L1)', 'before: associated(ap)=', associated(ap)
  call clear_arr(ap)
  print '(A,L1)', 'after : associated(ap)=', associated(ap)
  if (associated(ap)) then
    print '(A)', 'FAIL: clear_arr'
    error_cnt = error_cnt + 1
  else
    print '(A)', 'PASS: clear_arr'
  end if

  ! ---- OPTIONAL 数组 POINTER 哑元 ----
  op => w
  print '(A,L1)', 'before: associated(op)=', associated(op)
  call clear_opt_arr(op)
  print '(A,L1)', 'after : associated(op)=', associated(op)
  if (associated(op)) then
    print '(A)', 'FAIL: clear_opt_arr'
    error_cnt = error_cnt + 1
  else
    print '(A)', 'PASS: clear_opt_arr'
  end if

  ! ---- 哑元缺席时不得触碰 ----
  call clear_opt_arr()
  print '(A)', 'PASS: absent dummy is a no-op'

  print '(A,I0)', 'error_cnt=', error_cnt
  if (error_cnt == 0) print '(A)', 'PASS'

end program gap_optional_pointer_dummy_untyped_variant
