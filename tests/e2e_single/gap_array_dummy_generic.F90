! gap_array_dummy_generic.F90 — 来源: benchmark/016-json-fortran
!   json-fortran/src/json_value_module.F90  (json_core%get / %add)
!   json-fortran/src/json_file_module.F90   (json_file%get_*_vec)
!
! 生产周期: json_file_module.F90 / json_value_module.F90  失败: F2C_FAIL -> H008
!
! 根因: 泛型的具体过程匹配里,「数组」没有身份。cpp_type_identity() 对没有
!       name 的类型一律回 None —— 而数组类型正是没有 name 的那一类
!       (CppArrayType 只带 element_type/extents)。数组形参与数组实参因此
!       都判成「不可比较」,按形参声明写下的形参下标 0 位就永远不相等:
!
!   016 的形状 (json_value_module.F90):
!       generic,public :: get => json_get_by_path, &
!                                 json_get_integer, &        <- 标量
!                                 json_get_integer_vec, &    <- 数组
!                                 ...
!       call me%core%get(me%p, path, vec, found, default)   <- vec 是数组
!
!   「数组」与「其元素」是不同类型 (F2018 15.5.2.4 p2 只排除 POINTER/
!   ALLOCATABLE 属性,不排除 rank),所以数组的身份 = 元素身份 + rank。
!   两个只差 rank 的具体过程 (integer 与 integer,dimension(:)) 必须能分辨。
!
! Fortran:   通过 (编译并运行，输出 N=1)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_array_dummy_generic_mod
  implicit none
  private
  public :: run

  type, public :: holder
     integer :: n = 0
   contains
     procedure, pass(me) :: put_scalar
     procedure, pass(me) :: put_vector
     generic, public :: put => put_scalar, put_vector
  end type holder

contains

  subroutine put_scalar(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v
    me%n = v
  end subroutine put_scalar

  subroutine put_vector(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v(:)
    me%n = v(1)
  end subroutine put_vector

  subroutine run()
    type(holder) :: h
    integer :: a(3)
    a = [1, 2, 3]
    call h%put(a)
    print '(A,I0)', 'N=', h%n
  end subroutine run

end module gap_array_dummy_generic_mod

program gap_array_dummy_generic
  use gap_array_dummy_generic_mod
  implicit none
  call run()
end program gap_array_dummy_generic
