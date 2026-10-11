! gap_keyword_dummy_name_unescaped_in_extent — 哑元被改名后, 体内仍用原名
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   src/json_file_module.cpp 里把**假定形状数组哑元当作实参转发**给另一个
!   过程时, 生成的实参临时描述符 (_f2c_desc_N) 的**长度表达式**用了哑元的
!   Fortran 原名, 而该哑元在 ABI 边界上已经被改名。最集中的例子是哑元
!   `default`:
!     f2c::array<f2c_i4,1,f2c::abi>& default_ = *static_cast<...>(_p_default_);
!     auto _f2c_desc_2 = f2c::array<...>::from_contiguous(
!         (*static_cast<f2c::array<f2c_i4>*>(_p_default_)).data(),
!         {static_cast<ptrdiff_t>(default.extent(0))},   // ← 应为 default_
!         {static_cast<ptrdiff_t>(1)});
!   声明里是 `default_`(为避开 C++ 关键字 `default`), 表达式里却是 `default`,
!   于是编译不过:
!     error: expression cannot be used as a function                       (36)
!     error: expected primary-expression before 'default'                  (18)
!     error: expected ')' before 'default'                                 (12)
!     error: expected '}' before 'default'                                 (12)
!     error: cannot convert '<brace-enclosed initializer list>'
!            to 'const ptrdiff_t (&)[1]' {aka 'const long int (&)[1]'}    (19)
!   同一形态也出现在 json_value_module.cpp 的 `next_` / `previous_` /
!   `p_var_` / `ival_` 等位置上(凡"哑元名需转义 + 该哑元作为数组实参转发"
!   的组合)。
!
! 根因(语义权威): ABI 边界上的标识符转义(`AbiTarget.mangle` / 参数改名)
!   只施加在**声明与还原**一处, 而**体内引用**这条路径没有走同一个权威 ——
!   计算数组实参描述符的 extent 时直接拼了 Fortran 原名。
!
! 判别轴: 哑元名必须是**需要转义的**(这里是 C++ 关键字 `default`), 且该哑元
!   必须作为**假定形状数组实参**转发(只有这时才会为它现造一个描述符, 并在
!   extent 里引用这个名字)。普通标量引用走的是还原后的 C++ 名, 不命中;
!   名字不需转义时两个字面量恰好相同, 也不命中。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   `json_file_get_integer_vec` 等一整个 get_*_vec 家族 —— 形如
!     call me%core%get(me%p, path, vec, found, default)
!   其中 `integer(IK),dimension(:),intent(in),optional :: default` 被转发。
!
! Fortran:  PASS (gfortran i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 生成的 `default.extent(0)` 未声明)

module gap_escape_core_mod
  implicit none
contains

  ! 被转发到的那一端: 接受假定形状数组 + 可选假定形状数组。
  subroutine take(vec, default)
    integer, dimension(:), intent(out) :: vec
    integer, dimension(:), intent(in), optional :: default
    if (present(default)) then
      vec(1) = default(1)
    else
      vec(1) = 0
    end if
  end subroutine take

end module gap_escape_core_mod

module gap_escape_wrap_mod
  use gap_escape_core_mod
  implicit none
contains

  ! 转发端: `default` 既是哑元名(C++ 关键字, 需转义), 又作为数组实参转发。
  subroutine get_vec(vec, default)
    integer, dimension(:), allocatable, intent(out) :: vec
    integer, dimension(:), intent(in), optional :: default
    allocate(vec(1))
    call take(vec, default)
  end subroutine get_vec

end module gap_escape_wrap_mod

program gap_keyword_dummy_name_unescaped_in_extent
  use gap_escape_wrap_mod
  implicit none
  integer, allocatable :: v(:)
  integer :: d(3)

  d = [7, 8, 9]
  call get_vec(v, d)

  if (v(1) == 7) then
    write(*,'(A,I0,A)') 'gap_keyword_dummy_name_unescaped_in_extent: PASS (', v(1), ')'
  else
    write(*,'(A,I0,A)') 'gap_keyword_dummy_name_unescaped_in_extent: FAIL (', v(1), ')'
    call exit(1)
  end if
end program gap_keyword_dummy_name_unescaped_in_extent
