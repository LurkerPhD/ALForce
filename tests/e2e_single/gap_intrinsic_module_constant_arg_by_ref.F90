! gap_intrinsic_module_constant_arg_by_ref — 标准内建模块常量作实参按引用传递
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   把 ISO_FORTRAN_ENV 的**预连接 I/O 单元具名常量**当作实参传给过程时,
!   生成的 C++ 取的是该常量的地址:
!     F2C_ABI_MODULE(json_file_module, json_file_print_error_message)
!         (&json, &f2c::error_unit);      → error: invalid conversion from
!                                                  'const void*' to 'void*'
!   `f2c::error_unit` / `f2c::output_unit` / `f2c::input_unit` 在运行时是
!     src/runtime/io.h:  constexpr f2c_i4 error_unit = 0;  …
!   即 **constexpr**, 取地址得到 `const void*`, 而 ABI 形参是 `void*`
!   (Fortran 按引用传参)。于是编译不过。
!
!   这是 baseline.log 里 229 条 `invalid conversion from 'const void*' to
!   'void*'` 中的主体: jf_test_01/03/04/05/06/…/17 共 214 条是
!   `&f2c::error_unit` 作 `json_file/json_value_print_error_message` 的
!   io_unit 实参, json_value_module.cpp 另有 11 条。
!
! 根因(语义权威): `src/intrinsics.py` 的 `INTRINSIC_MODULE_CONSTANTS`
!   把 ISO_FORTRAN_ENV 的 ERROR_UNIT / OUTPUT_UNIT / INPUT_UNIT 映射成
!   **运行时常量表达式** `f2c::error_unit` / `f2c::output_unit` /
!   `f2c::input_unit`。这条映射对"取值"是对的 —— 这些是标准的具名常量,
!   值由标准给定(F2018 13.8.2: 0 / 6 / 5)。但一个**常量**在 Fortran 里
!   没有可写存储, 把它按引用传给过程时, 参考编译器为它现造一个可写副本
!   (或按值语义传译), 而 alforce 直接把常量表达式的地址交了出去。语义
!   权威是"该实参是一个常量, 不是一个对象"; 映射表只回答了"它的值怎么拼",
!   没有回答"它能不能被取地址当对象用"。
!
! 判别轴: 该内建模块常量必须**需要取地址**(作为过程的实参, 而不是直接
!   读取它的值)。直接读取(`write(error_unit, ...)`)走的是值路径, 不取
!   地址, 不命中 —— 语料里 json_value_module.F90:2305 的
!   `write(error_unit,'(A)')` 就一直是对的。
!
!   普通 `integer, parameter` 也不命中: 它被如实降级成一个 static 对象,
!   取地址得到 `f2c_i4*` 而非 `const void*`; 内建模块常量的落点不同,
!   所以必须是 USE 进来的内建实体才复现。
!
! 溯源: benchmark/016-json-fortran/json-fortran/test/jf_test_01.F90:56
!   `call json%print_error_message(error_unit)` ——
!   `error_unit` 是 `use, intrinsic :: iso_fortran_env` 的具名常量,
!   `json_file_print_error_message(me, io_unit)` 的 `io_unit` 是
!   `integer, intent(in), optional`, ABI 上按引用传递;
!   同一形态遍布 test/jf_test_*.F90 与 src/json_file_module.F90。
!
! Fortran:  PASS (gfortran i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 生成 `&f2c::error_unit`, `const void*`
!           传给 `void*` 形参)

module gap_unit_const_mod
  implicit none

  integer, save :: seen_unit = -1

contains

  ! 具名常量作为 INTENT(IN) 实参传入 —— 按引用, 于是被取地址。
  subroutine record_unit(iu)
    integer, intent(in) :: iu
    seen_unit = iu
  end subroutine record_unit

end module gap_unit_const_mod

program gap_intrinsic_module_constant_arg_by_ref
  use, intrinsic :: iso_fortran_env, only: error_unit, output_unit, input_unit
  use gap_unit_const_mod
  implicit none

  integer :: ok

  ok = 0

  ! ERROR_UNIT / OUTPUT_UNIT / INPUT_UNIT: 标准预连接 I/O 单元的具名常量,
  ! 值由标准给定(0 / 6 / 5)。
  call record_unit(error_unit)
  if (seen_unit == error_unit) then
    ok = ok + 1
  end if

  call record_unit(output_unit)
  if (seen_unit == output_unit) then
    ok = ok + 1
  end if

  call record_unit(input_unit)
  if (seen_unit == input_unit) then
    ok = ok + 1
  end if

  if (ok == 3) then
    write (*, '(A,I0,A)') &
      'gap_intrinsic_module_constant_arg_by_ref: PASS (', ok, '/3)'
  else
    write (*, '(A,I0,A)') &
      'gap_intrinsic_module_constant_arg_by_ref: FAIL (', ok, '/3)'
    call exit(1)
  end if

end program gap_intrinsic_module_constant_arg_by_ref
