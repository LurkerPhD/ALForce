! gap_intrinsic_module_entities.F90 — 来源: benchmark/016-json-fortran
!   json-fortran/src/json_kinds.F90           (iso_fortran_env: logical_kinds)
!   json-fortran/src/json_string_utilities.F90 (iso_c_binding: c_null_char)
!   json-fortran/src/json_value_module.F90     (iso_fortran_env: iostat_end)
!
! 生产周期: 上述三个 src 文件  失败: F2C_FAIL -> H007 (+ H008)
!
! 根因: 标准内建模块 (ISO_FORTRAN_ENV / ISO_C_BINDING) 的实体是【标准】固定的,
!       不由 Fortran 源码声明, 因此作用域符号表里没有它们 —— 参考编译器则一律
!       提供。H007 「每个变量引用都要在符号表里解析」因此把这些名字判成致命
!       错误, 整个 module 转不出来; H008 同样落在这些名字上。
!
!   016 用到的实体:
!     * 具名常量 (值由标准给定)  IOSTAT_END = -1, C_NULL_CHAR = 空字符
!
!   (kind 数组 LOGICAL_KINDS 是同一根因的第三类实体 —— 它的【长度与元素值】
!    必须折叠出来, 否则 json_kinds 求默认 LOGICAL kind 时会静默退回默认宽度。
!    那一条的落点在符号/kind 解析层, 由一个 unit 测试覆盖, 见
!    tests/unit/test_intrinsic_module_kind_arrays.py; 本 e2e 只覆盖具名常量
!    与 kind 选择子。)
!
! Fortran:   通过 (编译并运行，输出 OK=T END=-1)
! alforce:   失败 (error[H007]: unit '...' references variable 'c_null_char'
!                   / 'iostat_end' which resolves to no symbol in the scoped
!                   symbol table, 并伴随 error[H008])

module gap_intrinsic_module_entities_mod
  use, intrinsic :: iso_fortran_env, only: output_unit, iostat_end, int32
  use, intrinsic :: iso_c_binding,   only: c_char, c_null_char
  implicit none
  private
  public :: report

  integer, parameter :: IK = int32

contains

  subroutine report()
    character(kind=c_char, len=:), allocatable :: s
    logical :: ok
    integer(IK) :: eof_code
    s = c_null_char // 'x'
    ok = (s(1:1) == c_null_char)
    eof_code = iostat_end
    write(output_unit, '(A,L1,A,I0)') 'OK=', ok, ' END=', eof_code
  end subroutine report

end module gap_intrinsic_module_entities_mod

program gap_intrinsic_module_entities
  use gap_intrinsic_module_entities_mod
  implicit none
  call report()
end program gap_intrinsic_module_entities
