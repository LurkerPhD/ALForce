! gap_char_dummy_len_slot_in_expr_call_variant
!
! 判别变体: 与 gap_char_dummy_len_slot_in_expr_call 同根因, 但把悬空哑元放在
! **第一个实参**位置、并同时存在一个**定长** CHARACTER 哑元, 用于拦下按
! "悬空哑元总是最后一个实参 / 所有哑元都是 allocatable" 形状写死的代理修法。
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!   subroutine json_get_path(json,p,path,found,use_alt_array_tokens,path_sep)
!     character(kind=CK,len=:),allocatable,intent(out) :: path
!     character(kind=CK,len=1),intent(in),optional :: path_sep  ! ← 定长 len=1
!     contains
!       subroutine add_to_path(str,path_sep)
!         ...
!         path = str//path_sep//path
!         !      ^^^            ^^^^ 两个都是**表达式形式调用**的 CHARACTER 实参:
!         !      str 是假定长度哑元, path 是延迟长度 allocatable 哑元
!
! 生产原文的生成结果:
!   cpp_candidates/src/json_value_module.cpp:5367/5371/5374 —— 同一个
!   `_f2c_len_path_safe' was not declared in this scope'`。
!   同形的还有 :7546/7549 (`_f2c_len_line_safe`)、:8615
!   (`_f2c_len_string_safe`)、json_string_utilities.cpp:668
!   (`_f2c_len_str_safe`)。
!
! 本变体与主案例的差别(判别轴的另一面):
!   * 悬空的是**第一个**实参(主案例是第二个) —— 与位置无关;
!   * 同时传一个**定长** `character(len=1)` 哑元(它走 `char_len > 0` 分支发
!     字面量 `1`, 一切正常) —— 证明只有**延迟/假定长度**的那一个哑元悬空。
!
! 说明: 延迟长度哑元写 `intent(inout)` 而非生产里的 `intent(out)`, 并在读取前
!   先赋值 —— `intent(out)` 的哑元在入口处无定义, 把它当实参传出去是未定义
!   行为(实测 4 个配置全部 SIGSEGV), 那样的案例不合法。属性不是本根因的
!   判别轴(见主案例的判别轴说明), 语序与定长兄弟才是。

module gap_char_len_slot_variant_mod
  implicit none
contains

  function join2(a,b) result(r)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=:), allocatable :: r
    r = trim(a)//'/'//trim(b)
  end function join2

  subroutine build_name(name, sep)
    character(len=:), allocatable, intent(inout) :: name  !! 延迟长度哑元(悬空)
    character(len=1), intent(in) :: sep                   !! 定长哑元(正常)
    name = 'base'                 ! 先赋值, 保证后续读取有定义
    name = join2(name, sep)       ! 悬空哑元在**第一个**实参位
  end subroutine build_name

end module gap_char_len_slot_variant_mod

program gap_char_dummy_len_slot_in_expr_call_variant
  use gap_char_len_slot_variant_mod
  implicit none
  character(len=:), allocatable :: n
  call build_name(n, '|')
  write(*,'(a)') n
  write(*,'(a,i0)') 'len=', len(n)
end program gap_char_dummy_len_slot_in_expr_call_variant
