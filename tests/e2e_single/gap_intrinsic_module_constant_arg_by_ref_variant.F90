! gap_intrinsic_module_constant_arg_by_ref_variant — 判别变体:
! ISO_FORTRAN_ENV 的预连接 I/O 单元具名常量是**整数常量**, 不是运行时对象。
!
! 与主算例 gap_intrinsic_module_constant_arg_by_ref 同一根因, 换判别轴:
! 主算例钉的是"作实参时不能交地址"(i4 配置下 `&f2c::error_unit` 是
! `const void*` → BUILD_FAIL); 本变体钉的是同一错误模型的另一半 —— 把常量
! 建模成一个 C++ 运行时对象后, 类型层就得替它**猜一个 Fortran 类型**, 而它
! 猜成了 REAL(`expr_type_resolution.py`:
! `CppFundamentalType(F2C_REAL_CTOR, real_width)`)。类型一错, 之后的整数
! 运算就变成实数运算: `MAX(ERROR_UNIT, INPUT_UNIT) / 2` 应得 2, 却得 2.5。
!
! 判别对象 —— 显然的代理修法:
!   "保留 `f2c::error_unit` 这个运行时引用, 只在取地址处加 const_cast",
!   即生成 `record_unit(const_cast<void*>(static_cast<const void*>(
!       &f2c::error_unit)))`。
!   代理修法在 i4 下能让主算例通过(4 字节对象, 被调方正好读 4 字节), 但**本
!   变体仍然 FAIL**: 常量还是 REAL 类型, 除法还是实数除法。
!   要让本变体通过, 常量必须回到**它的值** —— 类型与取值都由权威表给出,
!   即 `src/intrinsics.py` 的 `INTRINSIC_MODULE_CONSTANT_VALUES`。
!
! 判别矩阵(实测):
!   未修            -> BUILD_FAIL (`&f2c::error_unit` 是 const void*)
!   代理修法(保引用+剥const) -> DIFF/FAIL  (`max(error_unit,input_unit)/2` = 2.5 ≠ 2.0)
!   权威修法(值+类型) -> PASS      (`max_int(0,5)/2` = 2 -> 2.0)
!
! Fortran: PASS (gfortran/ifort × i4/i8 编译并运行, 打印自检结果, exit 0)

module gap_unit_const_variant_mod
  implicit none

  integer, save :: seen_unit = -1

contains

  subroutine record_unit(iu)
    integer, intent(in) :: iu
    seen_unit = iu
  end subroutine record_unit

end module gap_unit_const_variant_mod

program gap_intrinsic_module_constant_arg_by_ref_variant
  use, intrinsic :: iso_fortran_env, only: output_unit, error_unit, input_unit
  use gap_unit_const_variant_mod
  implicit none

  real    :: rq
  integer :: ok

  ok = 0

  ! 轴一(与主算例同): 按引用传入 —— 被调方读到的必须是常量的值 INPUT_UNIT=5。
  call record_unit(input_unit)
  if (seen_unit == 5) then
    ok = ok + 1
  end if

  ! 轴二: 常量是 INTEGER, 所以 `MAX(...)/2` 是**整数**除法: 5/2 = 2。
  ! 若常量被当成 REAL, MAX 得 5.0, 除以 2 得 2.5 —— 这个判别不依赖输出格式。
  rq = max(error_unit, input_unit) / 2
  if (rq == 2.0) then
    ok = ok + 1
  end if

  ! 反向红线: MIN(5,6)=5 仍是 INTEGER, 5/4 = 1 (实数则 1.25)。
  rq = min(input_unit, output_unit) / 4
  if (rq == 1.0) then
    ok = ok + 1
  end if

  if (ok == 3) then
    write (*, '(A,I0,A)') &
      'gap_intrinsic_module_constant_arg_by_ref_variant: PASS (', ok, '/3)'
  else
    write (*, '(A,I0,A)') &
      'gap_intrinsic_module_constant_arg_by_ref_variant: FAIL (', ok, '/3)'
    call exit(1)
  end if

end program gap_intrinsic_module_constant_arg_by_ref_variant
