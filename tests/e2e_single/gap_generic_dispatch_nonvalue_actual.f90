! gap_generic_dispatch_nonvalue_actual.f90 — 来源: benchmark/016-json-fortran
!   json-fortran/test/jf_test_12.F90        (call json%get(me=root, path='array data.data', &
!                                            array_callback=get_3D_from_array))
!   json-fortran/src/json_value_module.F90  (generic,public :: get => json_get_by_path, ...,
!                                            MAYBEWRAP(json_get_array_by_path))
!
! 生产周期: test/jf_test_12.F90  失败: F2C_FAIL -> H008
!   error[H008]: unit 'TEST_12' contains an untyped expression (HirMemberAccess):
!                ExprTypeResolutionPass left cpp_type=None
!
! 根因: 泛型 type-bound 引用按【实参的类型】派发具体过程 (F2018 15.5.2.4)。
!       本案例的判别实参是一个【过程名】(my_cb) —— 它的值是代码地址, 没有
!       Fortran 的「值」类型。实测 (只读插桩 stop_after=expr-type-resolution,
!       未改 src/; 与 tests/unit/test_expr_type_resolution.py::_run 同一 harness):
!
!         实参侧:  HirVariable(my_cb)  cpp_type = f2c_i4   identity='f2c_i4'
!                  ^^^ 过程名被当成「名为 my_cb 的函数的返回值」, 即
!                      implicit INTEGER —— 对一个值是代码地址的东西, 这是
!                      【错的类型】, 不是 None。
!         形参侧:  CalleeSignaturePass 里 put_cb 的 dummy CB
!                  cpp_type = CppFundamentalType('void')   identity='void'
!         而 type_mapping.procedure_designator_cpp_type() (617cdfbe 给
!         procedure 属性引入的表示) 是 CppPointerType(void*), 它的
!         cpp_type_identity 是 **None** (CppPointerType 无 name)。
!
!       ⇒ 「过程」在这条流水线里有三种互不相等的拼写:
!             f2c_i4 (实参侧, 错) / 'void' (形参侧) / None (=void*, 设计符侧)
!         而 cpp_type_identity() 是派发唯一的比较器。put_scalar 的第 1 个
!         形参是 'f2c_i4', 但第 1 个实参是 CHARACTER('abc'); put_cb 的第 3
!         个形参是 'void', 实参是 'f2c_i4'。两个具体都不匹配 -> via.cpp_type
!         留在 None -> H008, 整个文件产不出 .cpp。
!
!   ⇒ 这不是某条分支漏了赋值, 而是「过程哑元/过程实参」在【泛型派发】里没有
!      一种可比较的身份: 实参转发侧与形参声明侧必须落在同一个 identity 上。
!
! 边界 (判别对照, 已实测):
!   把判别用的过程哑元换成 INTEGER (`integer, intent(in) :: cb`, 调用处传
!   整数) -> 同文件其余不动时转换成功 (Generated 1 file(s), 0 error(s))。
!   即失败当且仅当判别实参是【过程名】。
!
! 语义权威: 过程名是过程指示符, 不是数据 (F2018 15.5.2.4 / R1512
!   `procedure(iface) :: cb`)。派发要比较的是这个身份, 而它的表示必须与
!   形参声明侧同源 (src/hir/type_identity.py 的 cpp_type_identity 是那个
!   比较器; src/type_mapping.procedure_designator_cpp_type 是 617cdfbe 为
!   它定下的唯一拼写)。
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 有 PASS 自检, stderr 为空)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_gnda_mod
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

  ! The two specifics differ in the second association: an INTEGER value
  ! versus a PROCEDURE (F2018 15.5.2.4 — `integer` and `procedure(iface)`
  ! are different types).  A trailing OPTIONAL dummy is declared but not
  ! passed, which is how the corpora write these overloads.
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
    ! The discriminator is a PROCEDURE name: only put_cb accepts it.
    call h%put('abc', my_cb)
    print '(A,I0)', 'N=', h%n
    print '(A,I0)', 'HITS=', hits
    if (h%n == 3 .and. hits == 3) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      stop 1
    end if
  end subroutine run

end module gap_gnda_mod

program gap_generic_dispatch_nonvalue_actual
  use gap_gnda_mod
  implicit none
  call run()
end program gap_generic_dispatch_nonvalue_actual
