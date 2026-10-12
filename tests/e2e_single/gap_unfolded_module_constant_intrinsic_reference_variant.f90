! gap_unfolded_module_constant_intrinsic_reference_variant
!
! 判别变体: 主案例(gap_unfolded_module_constant_intrinsic_reference)只用了
!   ISO_FORTRAN_ENV 的 `selected_char_kind` 与 `logical_kinds`, 因此一个
!   **按名字特判**的代理修法(在模块常量发出侧认出这两个内建名, 或者干脆写死
!   `size(logical_kinds) == 4`)也能让主案例通过。本变体专门让那种修法失败。
!
! 判别轴(与主案例相同, 但取**另外的实体与另外的形状**):
!   * 另一个字符集名 —— `ASCII`(主案例是 `DEFAULT`), 走的是 `kind_defaults`
!     的字符集表里另一条目;
!   * 另一个 kind 数组的**元素** —— `integer_kinds(2)`(主案例只取
!     `logical_kinds` 的元素, 且是靠 MIN/SIZE 夹出来的);
!   * 同一个数组的另一个下标 —— `logical_kinds(4)`;
!   * 一条**纯算式链** —— `derived` 的式子里没有任何调用, 折不断只因**操作数**
!     折不断(主案例 `max_numeric_str_len` 的教训): 只覆盖"顶层是调用"的修法在
!     这里失败。
!
! 因此: 只有"把这两个内建实体的**值**从标准固定的事实里折出来"这一条语义权威
! 修法能让本变体通过 —— 名字特判/写死常量都会在这里翻车。
!
! 值(两个参考编译器实测一致 —— 判别变体必须在全部四个配置上通过, 所以只取
! 两边一致的事实; `SELECTED_CHAR_KIND('ISO_10646')` 是**处理器相关**的
! (gfortran 4 / ifort -1), 刻意不用):
!   selected_char_kind('ASCII') = 1
!   integer_kinds(2)            = 2
!   logical_kinds(4)            = 8
!   derived = int_kind_bytes*4 - ascii_kind = 2*4 - 1 = 7
!
! Fortran:  PASS (gfortran/ifort 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 常量折不出来时发出未折叠表达式, 其中的
!            `selected_char_kind` / `integer_kinds` / `logical_kinds` 在
!            C++ 里没有符号)

module gap_unfolded_module_constant_intrinsic_reference_variant_mod

    use, intrinsic :: iso_fortran_env
    implicit none
    private

    public :: ascii_kind, int_kind_bytes, logical_kind_4, derived

    ! 局部具名常量 —— 折叠时要先把它折进去, 才看得见残余的调用。
    character(len=*), parameter :: ascii_name = 'ASCII'

    ! 另一个字符集(不是 DEFAULT): 值是该字符集的 kind 号(两个编译器都是 1)。
    integer, parameter :: ascii_kind = selected_char_kind(ascii_name)

    ! kind 数组的元素(不是长度, 也不是 logical_kinds)。
    integer, parameter :: int_kind_bytes = integer_kinds(2)

    ! 同一个数组的另一个下标。
    integer, parameter :: logical_kind_4 = logical_kinds(4)

    ! 纯算式链: 没有调用, 折不断只因操作数折不断。
    integer, parameter :: derived = int_kind_bytes * 4 - ascii_kind

end module gap_unfolded_module_constant_intrinsic_reference_variant_mod


program gap_unfolded_module_constant_intrinsic_reference_variant

    use gap_unfolded_module_constant_intrinsic_reference_variant_mod
    implicit none

    integer :: ok

    ok = 0

    if (ascii_kind == 1) ok = ok + 1
    if (int_kind_bytes == 2) ok = ok + 1
    if (logical_kind_4 == 8) ok = ok + 1
    if (derived == 7) ok = ok + 1

    if (ok == 4) then
        write (*, '(A,I0,A,I0,A,I0,A,I0,A,I0,A)') &
            'gap_unfolded_module_constant_intrinsic_reference_variant: PASS ascii=', &
            ascii_kind, ' ikb=', int_kind_bytes, ' lk4=', logical_kind_4, &
            ' derived=', derived, ' (', ok, '/4)'
    else
        write (*, '(A,I0,A)') &
            'gap_unfolded_module_constant_intrinsic_reference_variant: FAIL (', &
            ok, '/4)'
        call exit(1)
    end if

end program gap_unfolded_module_constant_intrinsic_reference_variant
