! gap_intrinsic_module_constant_arg_by_ref_variant2 — 判别变体 2:
! 内建模块具名常量必须同时具备非可定义语义 (Role(parameter=True)) 与 ABI 宽度提升。
!
! 判别对象 —— 代理修法 A (仅在 bound_call.py 保留 widened_inner，不修 _solve_stmts.py):
!   若仅修 abi_call 宽度而不为内建模块值常量发布 BoundDeclaration(Role(parameter=True)),
!   operation_plan 仍会把 error_unit 等判为 actual_is_definable=True:
!   1. ELEMENTAL 过程调用 `call elem_record(error_unit, arr)` 在 _call_elemental.py
!      生成 `auto &_f2c_el_s0 = 0;` → C++ 编译失败 (non-const lvalue ref to rvalue);
!   2. 权威修法发布 Role(parameter=True) 后 actual_is_definable=False，生成值副本，
!      ELEMENTAL / 类型绑定过程 / 模块函数全部编译并运行通过。
!
! Fortran: PASS (gfortran/ifort x i4/i8)

module gap_unit_const_v2_mod
  implicit none

  type :: unit_recorder
    integer :: seen = -1
  contains
    procedure :: record => tbp_record
  end type unit_recorder

contains

  subroutine tbp_record(this, iu)
    class(unit_recorder), intent(inout) :: this
    integer, intent(in) :: iu
    this%seen = iu
  end subroutine tbp_record

  elemental subroutine elem_record(iu, out)
    integer, intent(in) :: iu
    integer, intent(out) :: out
    out = iu
  end subroutine elem_record

  integer function fn_echo(iu)
    integer, intent(in) :: iu
    fn_echo = iu
  end function fn_echo

end module gap_unit_const_v2_mod

program gap_intrinsic_module_constant_arg_by_ref_variant2
  use, intrinsic :: iso_fortran_env, only: error_unit, output_unit, input_unit, iostat_end, int32
  use gap_unit_const_v2_mod
  implicit none

  type(unit_recorder) :: rec
  integer :: arr(2)
  integer :: ok

  ok = 0

  ! 1. ELEMENTAL 过程传内建模块常量 (判别代理修法 A)
  arr = -99
  call elem_record(error_unit, arr)
  if (arr(1) == error_unit .and. arr(2) == error_unit) ok = ok + 1

  call elem_record(output_unit, arr)
  if (arr(1) == output_unit .and. arr(2) == output_unit) ok = ok + 1

  ! 2. 类型绑定过程传内建模块常量 (_op_plan_overrides 路径)
  call rec%record(input_unit)
  if (rec%seen == input_unit) ok = ok + 1

  call rec%record(iostat_end)
  if (rec%seen == iostat_end) ok = ok + 1

  ! 3. 模块函数按引用传内建模块常量
  if (fn_echo(int32) == int32 .and. fn_echo(error_unit) == error_unit) ok = ok + 1

  if (ok == 5) then
    write (*, '(A,I0,A)') &
      'gap_intrinsic_module_constant_arg_by_ref_variant2: PASS (', ok, '/5)'
  else
    write (*, '(A,I0,A)') &
      'gap_intrinsic_module_constant_arg_by_ref_variant2: FAIL (', ok, '/5)'
    call exit(1)
  end if

end program gap_intrinsic_module_constant_arg_by_ref_variant2
