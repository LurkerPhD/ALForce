! gap_unfolded_module_constant_intrinsic_reference
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_kinds.F90
!         integer,parameter,public :: CDK = selected_char_kind('DEFAULT')
!         integer,parameter,public :: LK  = logical_kinds(min(3,size(logical_kinds)))
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran round 13):
!   模块作用域的具名常量, 当【常量折叠说不出它的值】时, 被发成一个
!   **非 constexpr 的 static 对象, 且初始化式是未折叠的表达式** ——
!   表达式里的 ISO_FORTRAN_ENV 实体没有 C++ 符号, 于是编译不过:
!
!     static f2c_i4 ck_default = selected_char_kind(("DEFAULT"));
!                  error: 'selected_char_kind' was not declared in this scope
!
!     static f2c_i4 lk_default =
!         F2C_ABI_PROC(logical_kinds)(f2c_arg(f2c::min_int(3,
!             f2c::size<f2c_i4>(logical_kinds))));
!                  error: 'logical_kinds' was not declared in this scope
!                  error: 'logical_kinds_'  was not declared in this scope
!
!   生产原文逐字相同(build_jsonfortran/f2c_log/baseline.log 的
!   cpp_candidates/src/json_kinds.cpp:21-22)。
!
! 归因: 【回归】, 不是潜伏缺陷。a0c39bfe
!   (fix: gap_module_param_unfoldable_initializer) 之前, 这类常量走
!   `is_constexpr_def` 分支; 该提交把"折叠不出值的模块常量"改走新加的
!   "用声明自己的表达式兜底"路径, 而这条路径**不发 constexpr**, 于是
!   初始化式以未折叠表达式的形式落进目标文件 —— 在 a0c39bfe 之前
!   json_kinds.cpp 编译得过(round 11/12 的 4个 FAIL TU 里都没有它),
!   round 13 才第一次出现在 FAIL 列表里([1/114] 就是这个 TU)。
!
! 根因(语义权威): 一个具名常量的【值】由它的声明给出(F2018 19.3.1),
!   而本用例的两个声明都写成**常量表达式**(F2018 10.1.12: 标准内建的
!   转换/查询内建是常量表达式的一部分), 所以它应当像同模块的
!   `real32`/`int32`(= 1/2/4 字面量折叠)一样发成 constexpr 字面量;
!   折叠器目前只覆盖了 kind 选择子的【查询】族, 没有覆盖
!   `SELECTED_CHAR_KIND`(其结果是 kind 号, 由标准按处理器给出), 于是
!   它退化成"发未折叠表达式", 而发出侧又没有为"折叠不出来"留兜底 ——
!   未折叠表达式里的内建模块实体在 C++ 里根本不存在符号。
!
! 判别轴: 常量必须【折叠不出字面量】(折得出来就发字面量, 不命中);
!   且必须落在【模块作用域】(过程单元作用域的常量由另一条路径发出,
!   走的是表达式, 不命中 —— 见 gap_parameter_case_selector_not_constexpr)。
!   两条臂各演示一种折叠不出的形态:
!     * lk_default —— 残量是 ISO_FORTRAN_ENV 的 kind 查询内建;
!     * ck_default —— 残量是同模块局部常量 kind_name 折进去之后留下的
!                     SELECTED_CHAR_KIND 调用(残量在【链】上, 不只是顶层)。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 'selected_char_kind' / 'logical_kinds'
!            was not declared in this scope)

module gap_unfolded_module_constant_intrinsic_reference_mod

    use, intrinsic :: iso_fortran_env
    implicit none
    private

    public :: ck_default, lk_default

    ! 局部具名常量 —— 折叠时要先把它折进去, 才看得见残余的调用。
    character(len=*), parameter :: kind_name = 'DEFAULT'

    ! 处理器相关的 DEFAULT 字符 kind。值为 kind 号(本机 gfortran = 1)。
    integer, parameter :: ck_default = selected_char_kind(kind_name)

    ! 默认 LOGICAL kind: 取本处理器支持的 kind 列表的第 3 项(本机 = 4)。
    integer, parameter :: lk_default = logical_kinds(min(3, size(logical_kinds)))

end module gap_unfolded_module_constant_intrinsic_reference_mod


program gap_unfolded_module_constant_intrinsic_reference

    use gap_unfolded_module_constant_intrinsic_reference_mod
    implicit none

    integer :: ok

    ok = 0

    if (ck_default >= 1) ok = ok + 1
    if (lk_default >= 4) ok = ok + 1

    if (ok == 2) then
        write (*, '(A,I0,A,I0,A,I0,A)') &
            'gap_unfolded_module_constant_intrinsic_reference: PASS ck=', &
            ck_default, ' lk=', lk_default, ' (', ok, '/2)'
    else
        write (*, '(A,I0,A)') &
            'gap_unfolded_module_constant_intrinsic_reference: FAIL (', &
            ok, '/2)'
        call exit(1)
    end if

end program gap_unfolded_module_constant_intrinsic_reference
