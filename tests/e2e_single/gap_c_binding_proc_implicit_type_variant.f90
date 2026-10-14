! gap_c_binding_proc_implicit_type_variant — 判别变体(强化测试,非弱化)。
!
! 主案例 gap_c_binding_proc_implicit_type 判的是**声明端**: c_loc/c_associated
! 只经 `USE, INTRINSIC :: ISO_C_BINDING` 可见, 转换单元内没有定义, 于是被按
! 名字隐式类型合成 extern 声明(f2c_r4) ⇒ 编不过。**只按名字特判 c_loc/c_associated
! 的代理修法**(把它塞进 forward_decls 的特判分支, 只修声明的返回类型/形参个数)
! 在主案例上就会**链接失败**: `undefined reference to 'c_loc_' / 'c_associated_'`
! —— 声明齐了却没有任何定义。所以主案例已经排除了"纯声明特判"这一类代理。
!
! 本变体排除的是**另一条更隐蔽的代理**: 把两个过程真的实现进 runtime, 但用最
! 直白的 `c_loc(T&& v) { return &v; }` 来回答"X 在哪儿"。这条代理**能通过主案例**
! (主案例只断言 `c_associated(start)` 为真, 取到哪个地址都非空)。它错在: 对
! `CHARACTER(LEN=*), TARGET` 哑元(生成的 C++ 里是一个 `f2c::fstring_view` 视图
! 对象)与可分配 CHARACTER(fortran_char, 数据在堆上), `&对象` 不是**数据**的地址。
!
! 判别轴 = **同一个 CHARACTER 数据, 从调用方的 `c_loc(cstr)` 与从被调方的
! `c_loc(str)`(哑元是同一段字节的视图)取到的地址必须相等**。两者必须是数据地址:
!   * 正确实现(runtime 按 "对象 DESIGNATE 什么" 回答: pointer 取值、有 data() 的
!     容器取 data()、否则取对象地址)⇒ 两侧都是那段字符数据 ⇒ `c_associated` 为真;
!   * 天真的 `&v` 代理 ⇒ 两侧分别是栈上的 fortran_char 对象与 fstring_view 视图
!     ⇒ 不等 ⇒ 打印 FAIL。
! 这仍是**同一个权威**(c_loc 的 designation 语义, src/runtime/common.h)的判别,
! 不是另一族缺陷。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! 正确修复:  PASS
! 天真 &v 代理: FAIL (打印 FAIL 1)

module gap_cbv_m
  use, intrinsic :: iso_c_binding, only: c_ptr, c_loc, c_associated
  implicit none
contains

  ! want = 调用方对**实际对象**取到的 c_ptr。
  subroutine inner(str, want, nbad)
    character(len=*), intent(in), target :: str
    type(c_ptr), intent(in)              :: want
    integer, intent(out)                 :: nbad
    type(c_ptr) :: here

    nbad = 0
    ! 哑元 str 与实际对象是同一段字符字节的视图 ⇒ 这里取到的地址必须与调用方
    ! 取到的一致。天真的 &v 会取到栈上视图对象的地址。
    here = c_loc(str)
    if (.not. c_associated(here, want)) nbad = nbad + 1
  end subroutine inner

end module gap_cbv_m

program gap_c_binding_proc_implicit_type_variant
  use gap_cbv_m
  use, intrinsic :: iso_c_binding, only: c_loc
  implicit none
  character(len=:), allocatable, target :: cstr
  integer :: nbad

  cstr = 'hello world'
  call inner(cstr, c_loc(cstr), nbad)

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_c_binding_proc_implicit_type_variant
