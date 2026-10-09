! gap_generic_dispatch_nonvalue_actual_variant.f90 — 来源: benchmark/016-json-fortran
!   json-fortran/test/jf_test_12.F90        (call json%get(me=root, path='array data.data', &
!                                            array_callback=get_3D_from_array))
!
! 与主案例 gap_generic_dispatch_nonvalue_actual.f90 同一根因 —— 泛型派发的
! 判别实参是一个【过程名】, 而「过程」在派发里没有一种可比较的身份
! (实参侧 f2c_i4 / 形参侧 'void' / 设计符侧 CppPointerType(void*) 的
!  identity 是 None)。本变体只改【引用写法】: 用生产里的 KEYWORD 写法
! (me= / path= / array_callback= —— jf_test_12:150 的原样形状), 主案例用
! 位置实参。
!
! 为什么两种写法各留一个案例: 过程实参的关联有两条路径 ——
!   * 位置关联走 _params_match 的 slots 下标;
!   * keyword 关联走 src/hir/keyword_args.py 的 associate_actuals
!     (dda7323b "gap_type_bound_generic_keyword_order" 引入)。
! 一个只在位置路径上把过程实参接上的修法, 会让生产里真正失败的 keyword
! 写法 (本变体) 继续留在 cpp_type=None。两个案例一起才把这条修法拦下来。
!
! 注意失败的不是【keyword 顺序】: 本案例的 keyword 顺序 (path, cb) 与 dummy
! 顺序一致, 仍然失败 —— 失败的是过程实参的身份 (对照
! tests/e2e_single/gap_type_bound_generic_keyword_order.f90: 那个案例的实参
! 都有值类型, 只错在顺序)。
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 有 PASS 自检, stderr 为空)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_gnda_kw_mod
  implicit none
  private
  public :: run

  abstract interface
    subroutine cb_iface(i, count)
      implicit none
      integer, intent(in) :: i, count
    end subroutine cb_iface
  end interface

  type, public :: holder
    integer :: n = 0
  contains
    procedure, pass(me) :: put_scalar
    procedure, pass(me) :: put_cb
    generic, public :: put => put_scalar, put_cb
  end type holder

  integer :: hits = 0

contains

  subroutine put_scalar(me, v, found)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v
    logical, intent(out), optional :: found
    if (present(found)) found = .true.
    me%n = v
  end subroutine put_scalar

  subroutine put_cb(me, path, cb, found)
    class(holder), intent(inout) :: me
    character(len=*), intent(in) :: path
    procedure(cb_iface) :: cb
    logical, intent(out), optional :: found
    if (present(found)) found = .true.
    me%n = len(path)
    call cb(1, 2)
  end subroutine put_cb

  subroutine my_cb(i, count)
    implicit none
    integer, intent(in) :: i, count
    hits = hits + i + count
  end subroutine my_cb

  subroutine run()
    type(holder) :: h
    ! Production's exact shape: the procedure actual is written by KEYWORD.
    call h%put(path='abc', cb=my_cb)
    print '(A,I0)', 'N=', h%n
    print '(A,I0)', 'HITS=', hits
    if (h%n == 3 .and. hits == 3) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      stop 1
    end if
  end subroutine run

end module gap_gnda_kw_mod

program gap_generic_dispatch_nonvalue_actual_variant
  use gap_gnda_kw_mod
  implicit none
  call run()
end program gap_generic_dispatch_nonvalue_actual_variant
