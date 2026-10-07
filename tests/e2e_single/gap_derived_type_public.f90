! gap_derived_type_public — 派生类型定义语句带类型属性列表
! （``TYPE [, type-attr-spec-list] :: name``，F2018 R727）时，alforce 的
! 解析器不识别 TYPE 后的逗号，把整条语句当作变量声明
! ``Declaration var_type='TYPE'`` → type_mapping 报
! ``no C++ type for Fortran base 'TYPE'``（E013），整个单元转换失败。
!
! 来源: benchmark/020-test-drive/test-drive/src/testdrive.F90:409
!   type, public :: color_output
!     type(color_code) :: &
!       reset = color_code(), ...
!   end type color_output
!   type(color_output), protected :: color
!
! Fortran:   PASS (prints PASS)
! alforce:   FAIL (E013: no C++ type for Fortran base 'TYPE')
module gap_derived_type_public_m
  implicit none

  type, public :: gap_holder_t
    integer :: value = 7
  end type gap_holder_t

contains

  subroutine report(o)
    type(gap_holder_t), intent(in) :: o
    if (o%value == 7) then
      print *, 'PASS'
    else
      print *, 'FAIL'
    end if
  end subroutine report

end module gap_derived_type_public_m

program gap_derived_type_public
  use gap_derived_type_public_m, only : gap_holder_t, report
  implicit none
  type(gap_holder_t) :: o
  call report(o)
end program gap_derived_type_public
