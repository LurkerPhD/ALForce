! gap_scalar_ptr_array_mul — 派生类型的 ALLOCATABLE 标量组件与定长数组成员相乘时，
! 生成代码里该标量仍是描述符 `f2c::scalar_ptr<double>`，既未解引用也未匹配
! `array_v2.h` 中仅接受算术/复数标量的 `operator*` 重载 → BUILD_FAIL。
!
! 来源: build_dftbplus/f2c_log/baseline.log (035-dftbplus 混合基线构建 [81/372])
!   * benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/extfields.F90 (预处理后 extfields.f90):
!       type :: TEField
!         real(dp), allocatable :: EFieldStrength
!         real(dp) :: EfieldVector(3)
!         real(dp) :: EField(3)
!       end type TEField
!       subroutine addUpExternalField(..., eField, ...)
!         type(TEfield), intent(inout), allocatable :: eField
!         if (allocated(eField)) then
!           if (allocated(eField%EFieldStrength)) then
!             eField%Efield(:) = eField%EFieldStrength * eField%EfieldVector
!   * 生成代码 build_dftbplus/curr/cpp_candidates/src/dftbp/dftb/extfields.cpp:116:
!       efield->efield(f2c::sec::all) = efield->efieldstrength * efield->efieldvector;
!   * g++ 报错:
!       error: no match for 'operator*' (operand types are
!         'f2c::scalar_ptr<double>' and
!         'f2c::array<double, 1, f2c::ext<3, 1>, f2c::own>' {aka 'f2c::farrs<double, 3, 1>'})
!
! 根因: `f2c::scalar_ptr<double>` 不是 `std::is_arithmetic_v` 类型，模板实参推导
!   `F2C_EW_OPERATOR(*, 2)` (array_v2.h:7315-7331) 与 `_to_arr_scalar_ok`
!   (array_v2.h:4374-4383) 时不会触发隐式转换 `operator const T&()`，
!   且 `farrs<double, 3, 1>` 不继承自 `f2c::arr<T, N>`，导致无匹配 `operator*`。
!   同时代码生成端未在数组-标量二元运算中解引用 `scalar_ptr`。
!
! 判别轴: `real(8), allocatable` 标量描述符乘以定长数组 `real(8) :: vec(3)` 并赋给切片。
! Fortran:   PASS (gfortran/ifort x i4/i8 均退出 0、stdout 含 PASS、stderr 为空)
! alforce:   FAIL (BUILD_FAIL — no match for 'operator*' for scalar_ptr<double> * farrs<double, 3, 1>)

module gap_scalar_ptr_array_mul_m
  implicit none

  type :: field_t
    real(8), allocatable :: strength
    real(8) :: vec(3)
    real(8) :: field(3)
  end type field_t

contains

  subroutine compute_field(f)
    type(field_t), intent(inout), allocatable :: f

    if (allocated(f)) then
      if (allocated(f%strength)) then
        f%field(:) = f%strength * f%vec
      end if
    end if
  end subroutine compute_field

end module gap_scalar_ptr_array_mul_m

program gap_scalar_ptr_array_mul
  use gap_scalar_ptr_array_mul_m, only : field_t, compute_field
  implicit none

  type(field_t), allocatable :: f

  allocate(f)
  f%strength = 2.5d0
  f%vec = [1.0d0, -2.0d0, 4.0d0]
  f%field = 0.0d0

  call compute_field(f)

  if (f%field(1) == 2.5d0 .and. f%field(2) == -5.0d0 .and. f%field(3) == 10.0d0) then
    print *, 'PASS'
  else
    print *, 'FAIL', f%field
    stop 1
  end if
end program gap_scalar_ptr_array_mul
