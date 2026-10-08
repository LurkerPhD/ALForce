! gap_intrinsic_conversion_actual.F90 — 来源: benchmark/016-json-fortran
!   json-fortran/src/json_value_module.F90  (json_core%update / %add_by_path)
!   json-fortran/test/jf_test_16.F90        (call json%print(p,int(output_unit,IK)))
!
! 生产周期: json_value_module.F90 / jf_test_*.F90  失败: F2C_FAIL -> H008
!
! 根因: 泛型 type-bound 引用按【实参的类型】派发具体过程 (F2018 15.5.2.4),
!       而一个类型转换内建 (INT/REAL/DBLE) 的实参类型只由它自己的 KIND 选择子
!       决定 (F2018 16.9.100 / 16.9.161), 与运行期无关。ExprTypeResolutionPass
!       把内建调用的 cpp_type 一律留 None (H008 豁免), 于是当选择子决定宽度、
!       区分两个具体过程的就是这个宽度时, 匹配无从进行:
!
!   016 的形状:
!       generic,public :: put => put_scalar(...IK), put_real32(...RK)
!       call json%update(p, to_unicode(path), real(val,RK), found)
!       call json%print(p, int(output_unit, IK))
!
!   上面两个实参分别由 REAL(...,RK)=r8 与 INT(...,IK)=i4 决定 —— 少了这个
!   类型, 只有一个具体的泛型就匹配不到候选 -> me%print / me%update 留在
!   cpp_type=None -> error[H008]。
!
! Fortran:   通过 (编译并运行，输出 N=42)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_intrinsic_conversion_actual_mod
  use,intrinsic :: iso_fortran_env
  implicit none
  private
  public :: run

  integer, parameter :: IK = int32

  type, public :: holder
     integer :: n = 0
   contains
     procedure, pass(me) :: put_one
     procedure, pass(me) :: put_two
     generic, public :: put => put_one, put_two
  end type holder

contains

  subroutine put_one(me, v)
    class(holder), intent(inout) :: me
    integer(IK), intent(in) :: v
    me%n = v
  end subroutine put_one

  subroutine put_two(me, v, iunit)
    class(holder), intent(inout) :: me
    integer(IK), intent(in) :: v, iunit
    me%n = v * iunit
  end subroutine put_two

  subroutine run()
    type(holder) :: h
    ! The two actuals' types are fixed by their own KIND selectors: the
    ! reference below resolves to put_two only if int(...,INT32) is INTEGER.
    call h%put(7_IK, int(output_unit, IK))
    print '(A,I0)', 'N=', h%n
  end subroutine run

end module gap_intrinsic_conversion_actual_mod

program gap_intrinsic_conversion_actual
  use gap_intrinsic_conversion_actual_mod
  implicit none
  call run()
end program gap_intrinsic_conversion_actual
