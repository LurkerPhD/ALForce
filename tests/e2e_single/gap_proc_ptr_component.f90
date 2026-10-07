! gap_proc_ptr_component — 派生类型的「过程指针分量」整体不被支持：
!   1) 解析：TYPE 块里的 `PROCEDURE(iface), POINTER, NOPASS :: c => null()`
!      落进 `skip_to_eol()`，分量根本不存在；
!   2) 于是 `h%collect` 是未知成员 → ExprTypeResolutionPass 留下
!      cpp_type=None → H008，整个单元转不出来；
!   3) `h%collect => f` 静默丢弃（HirPointerAssignment 的 pointer_name
!      是空串，因为数据引用没有 name）；
!   4) `CALL h%collect()` 被解析成 `CALL h` —— 参数全丢，调用的是结构体地址。
!
! 来源: benchmark/020-test-drive/test-drive/src/testdrive.F90
!   type :: testsuite_type
!     character(len=:), allocatable :: name
!     procedure(collect_interface), pointer, nopass :: collect => null()
!   end type testsuite_type
!   self%collect => collect           ! new_testsuite（从哑元赋值）
!   self%collect => null()            ! destroy_testsuite
!   call test%test(error)             ! run_unittest（经分量调用）
! 以及 test/main.f90 的 `run_selected(testsuites(is)%collect, ...)`。
!
! Fortran:   PASS (prints tag + two PASS)
! alforce:   FAIL (H008 untyped HirMemberAccess)
module gap_ppc_m
  implicit none

  abstract interface
    subroutine cb_iface()
    end subroutine cb_iface
  end interface

  type :: holder_t
    integer :: tag = 0
    procedure(cb_iface), pointer, nopass :: collect => null()
  end type holder_t

contains

  subroutine set_collect(h, f)
    type(holder_t), intent(inout) :: h
    procedure(cb_iface) :: f
    h%collect => f
  end subroutine set_collect

  subroutine invoke(f)
    procedure(cb_iface) :: f
    call f()
  end subroutine invoke

end module gap_ppc_m


subroutine report()
  print *, 'PASS'
end subroutine report


program gap_proc_ptr_component
  use gap_ppc_m
  implicit none
  external :: report
  type(holder_t) :: h
  type(holder_t), allocatable :: hs(:)
  integer :: i
  h%tag = 1
  h%collect => null()
  call set_collect(h, report)
  print *, 'tag', h%tag
  call invoke(h%collect)
  call h%collect()
  h%collect => null()

  ! 阵列元素的分量（corpus 的 `testsuites(is)%collect` 形态）
  allocate(hs(2))
  do i = 1, 2
    hs(i)%tag = i
  end do
  call set_collect(hs(2), report)
  do i = 1, 2
    print *, 'elem', hs(i)%tag
  end do
  call hs(2)%collect()
end program gap_proc_ptr_component
