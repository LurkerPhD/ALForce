! gap_generic_array_constructor_actual.f90 — 来源: benchmark/016-json-fortran
!   json-fortran/test/jf_test_24.F90:71
!     call json%add_by_path(p,'a.array(2).cvec_trim', ['1 ','2 ','3 '], found, &
!                           ilen=[1_ik,1_ik,1_ik])
!   json-fortran/src/json_value_module.F90
!     generic,public :: add_by_path => json_add_member_by_path, &
!                       json_add_integer_by_path, ..., &
!                       json_add_string_vec_by_path, ...
!   json_add_string_vec_by_path 的形参: (VALUE CHARACTER(:), ..., ILEN INTEGER(:))
!
! 生产周期: test/jf_test_24.F90  失败: F2C_FAIL -> H008
!   error[H008]: unit 'TEST_24' contains an untyped expression (HirMemberAccess):
!                ExprTypeResolutionPass left cpp_type=None
!
! 根因: 泛型 type-bound 引用按【实参的类型】派发具体过程 (F2018 15.5.2.4),
!       而一个【数组构造器】实参被赋成了它【元素】的类型 —— 秩丢了。
!       实测 (只读插桩 stop_after=expr-type-resolution, 未改 src/):
!
!         call o%add([1,2,3], scale=2)
!             实参侧:  HirArrayConstructor([1,2,3])  cpp_type = f2c_i4
!                      ^^^ 秩 1 的数组表达式, 却被当成标量 INTEGER
!             形参侧:  add_vec 的 dummy V  cpp_type = CppArrayType(f2c_i4, 1)
!                      B._ident(实参) = 'f2c_i4'   vs   B._ident(形参) = 'f2c_i4[1]'
!         ⇒ _params_match 判否, 没有具体过程匹配, via.cpp_type 留在 None
!           -> H008, 整个文件产不出 .cpp。
!
!       判别对照 (同文件其余一字不动, 只换实参写法, 已实测):
!         实参是【真数组变量】 (integer :: v(3); v = [1,2,3]; call o%add(v, scale=2))
!             -> Generated 1 file(s), 0 error(s) —— 转换通过
!         实参是【数组构造器】 (call o%add([1,2,3], scale=2))
!             -> error[H008], no .cpp produced —— 失败
!         即失败当且仅当实参是数组构造器。
!
!       同一根因还有第二种症状 (静默选错具体过程, 同样实测):
!         若存在【同元素类型的标量具体】(arity 相同), 构造器被当成的元素类型
!         恰好匹配它, 派发会静默选中标量过程 —— 本案例不取该形状, 因为它
!         转换"成功"却跑出错误结果, 不如 H008 直接。
!
! 语义权威: 数组构造器是【数组】表达式 (F2018 7.5.4.4 / R769), 秩是泛型判别
!   特征的一部分 (F2018 15.5.2.4 只把 POINTER/ALLOCATABLE 属性排除在判别之外,
!   不排除 rank)。因此实参侧的拼写必须是「元素身份 + 秩」, 与形参声明侧
!   (CppArrayType) 同源 —— src/hir/type_identity.py 的 cpp_type_identity 是
!   那个比较器, ExprTypeResolutionPass._first_element_type 是给它喂标量的地方。
!   (注: KB「刀盾」没有直接收录该条款的译文, 上述依据为标准条款 + 参考编译器
!    实测: 本案例 gfortran/ifort 下均编译通过、运行输出 N=12。)
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 打印 N=12 与 PASS, stderr 为空)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_gac_actual_mod
  implicit none
  private
  public :: run

  type, public :: holder
    integer :: n = 0
  contains
    procedure, pass(me) :: add_scalar
    procedure, pass(me) :: add_vector
    generic, public :: add => add_scalar, add_vector
  end type holder

contains

  ! The two specifics differ only in the RANK of the second dummy (F2018
  ! 15.5.2.4 — `integer` and `integer, dimension(:)` are different types).
  ! `scale` is a trailing OPTIONAL dummy so the array constructor call below
  ! cannot fall back on the scalar specific by arity.
  subroutine add_scalar(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v
    me%n = me%n - v
  end subroutine add_scalar

  subroutine add_vector(me, v, scale)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v(:)
    integer, intent(in), optional :: scale
    integer :: factor
    factor = 1
    if (present(scale)) factor = scale
    me%n = me%n + factor * sum(v)
  end subroutine add_vector

  subroutine run()
    type(holder) :: h
    ! The second actual is an ARRAY CONSTRUCTOR: rank 1, element INTEGER.
    ! Fortran selects add_vector (rank 1), so n = 2 * (1+2+3) = 12.
    call h%add([1, 2, 3], scale=2)
    print '(A,I0)', 'N=', h%n
    if (h%n == 12) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      stop 1
    end if
  end subroutine run

end module gap_gac_actual_mod

program gap_generic_array_constructor_actual
  use gap_gac_actual_mod
  implicit none
  call run()
end program gap_generic_array_constructor_actual
