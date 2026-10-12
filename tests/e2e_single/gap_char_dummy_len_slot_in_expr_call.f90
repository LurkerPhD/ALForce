! gap_char_dummy_len_slot_in_expr_call
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   subroutine json_get_path(json,p,path,found,use_alt_array_tokens,path_sep)
!     character(kind=CK,len=:),allocatable,intent(out) :: path
!     ...
!     contains
!       subroutine add_to_path(str,path_sep)
!         character(kind=CK,len=*),intent(in) :: str
!         ...
!         path = str//path_sep//path      ! ← path 是宿主哑元, 且本行是
!         ...                             !   // 拼接展开成 ucs4_join_default()
!       end subroutine add_to_path        !   函数调用 (表达式形式)
!
! 生产原文的生成结果(build_jsonfortran/f2c_log/baseline.log,
! cpp_candidates/src/json_value_module.cpp:5367/5371/5374):
!
!   void F2C_ABI_MODULE(json_value_module, json_get_path)(void* _p_json, ...,
!           void* _p_path, ..., f2c_i4 _f2c_len_path, ...) {
!       f2c::fortran_char& path = *static_cast<f2c::fortran_char*>(_p_path);
!       ...
!       F2C_ABI_MODULE(json_string_utilities, ucs4_join_default)(path.data(), ...,
!               ..., _f2c_len_str_safe, _f2c_len_path_safe);
!                                                              ^^^^^^^^^^^^^^^^
!       error: '_f2c_len_path_safe' was not declared in this scope;
!              did you mean '_f2c_len_str_safe'?
!
! 失败模式: BUILD_FAIL(整批全 C++ 的 sweep)。同一 .cpp 里还有
!   `_f2c_len_line_safe` / `_f2c_len_string_safe` / `_f2c_len_str_out_safe`
!   等 6+ 处同形错误, 都是"某个 CHARACTER 哑元的 resolved-length 局部量
!   没有在函数体里声明"。
!
! 归因: 【潜伏缺陷逐步解除遮蔽, 不是回归】。
!   `_f2c_len_<name>_safe` 这条通道一直只由**语句形式**(CALL)的调用点建立:
!   调用点需要一个可寻址的 length 实参时, 会把该哑元的 `_f2c_len_<name>_safe`
!   局部量发进当前函数体。整批全 C++ 的 sweep 把 json_value_module / json_file_module
!   第一次真正编起来(reconverted 的产物此前从未编译过), 于是这条只在
!   "表达式形式调用"下才露头的缺口才暴露出来。
!
! 根因(语义权威):
!   `src/lowering/expr_hir.py::_collect_hidden_char_len` 的第三个分支 —— 实参是
!   **本单元的 CHARACTER 哑元**、且其宽度不是编译期常量 —— 直接取
!   `hidden_len_safe_name(_safe_actual)`(`src/abi/calling.py`, 单一权威),
!   即 `_f2c_len_<name>_safe`。该名字按定义只由**被调用方自己的 deref 块**
!   (caller 侧即 `CALL` 语句调用点)声明; 表达式形式(函数值)调用从不建立它,
!   于是函数体里凭空引用一个未声明的名字。语义权威是**该哑元所在单元的签名/
!   deref 构造**, 而不是"历史上是哪种调用形态先用到它"。
!
! 判别轴(已实测, 每条都做过对照):
!   * 定长哑元(`character(len=3)`)不失败 —— 走 `char_len > 0` 分支发字面量 `3`;
!   * 假定长度且**非** allocatable 的哑元(`character(len=*)`)、以及
!     `character(len=:),allocatable` 哑元, 只要作为**整值实参**传给一个
!     CHARACTER 函数就失败; 作为 `CALL` 语句实参则一切正常(走另一条通道);
!   * 同一形状在宿主体内(`p2`)与 CONTAINS 子过程内(`p9`)都失败;
!   * 单个单元的 `program ... contains` 形态(`p10`)不失败 —— 那里的
!     `_f2c_len_str_safe` 恰好由别处建立, 所以案例必须用 MODULE 过程。

module gap_char_len_slot_mod
  implicit none
contains

  ! CHARACTER 值函数: 让调用点走"表达式形式", 从而命中悬空的 len 槽。
  function join_str(a,b) result(r)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=:), allocatable :: r
    r = trim(a)//'/'//trim(b)
  end function join_str

  subroutine make_path(path, prefix)
    character(len=:), allocatable, intent(inout) :: path   !! 延迟长度哑元
    character(len=*), intent(in) :: prefix                !! 假定长度哑元
    path = join_str(prefix, path)
  end subroutine make_path

end module gap_char_len_slot_mod

program gap_char_dummy_len_slot_in_expr_call
  use gap_char_len_slot_mod
  implicit none
  character(len=:), allocatable :: p
  p = 'base'
  call make_path(p, 'pre')
  write(*,'(a)') p
  write(*,'(a,i0)') 'len=', len(p)
end program gap_char_dummy_len_slot_in_expr_call
