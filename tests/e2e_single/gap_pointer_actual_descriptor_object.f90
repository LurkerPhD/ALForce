! gap_pointer_actual_descriptor_object — 「表达式形式的类型绑定调用」的写实参
! 从不经过 CallABIClassifierPass (该 pass 只认 HirCall / HirFunctionCall 两种
! 节点, 而 `x = o%f(a)` 是一个带 indices 的 HirMemberAccess), 于是实参没有
! ABI 类。表达式形式的下沉于是落到「按名字查符号」的那条分支上, 一个
! `type(t), pointer` 具名局部实参被发成 `f2c_arg(x.data())` —— 那个临时量的
! 地址 (栈), 而不是它指向的对象。
!
! 权威: F2018 15.5.2.4 —— 实参交出哪个对象由 DUMMY 的声明决定。值哑元
! (非 POINTER/ALLOCATABLE) 收到的是 TARGET (src/runtime/f2c_scalar_ptr.h 的
! f2c::target_object), 不是描述符对象。alforce 发的是 `f2c_arg(x.data())`,
! 被调者把那个栈槽当成对象首字节读, 于是 `nd%tag` 是垃圾。
!
! 判别轴 = 「实参是指针」这一共同点不是判据:
!   ARM 2(对照) 同一个实参、同一个哑元, 只是写成 CALL 语句形式, 今天就是对的
!     —— 语句形式是一个 HirCall, 分类器给它的实参盖了 ABI 类;
!   ARM 3(对照) 同一个表达式形式、同一个哑元, 实参是非指针局部变量, 今天也对;
!   ARM 4(对照) 分量指示符作实参 + 语句形式, 今天也对。
!   只有「表达式形式的类型绑定调用的写实参从未被分类」这一条能同时解释
!   ARM 1 红而 ARM 2/3/4 绿: 把「实参是指针」「被调者经绑定到达」两个共同点
!   从判据里排除。
!
! 来源: benchmark/016-json-fortran json_value_module.F90:5845
!   if (json%name_equal(child,name)) then     (JSON_VALUE_GET_CHILD_BY_NAME)
!   name_equal 的 `p` 是 `type(json_value), intent(in)`, `child` 是
!   `type(json_value), pointer` 局部变量 ⇒ 生成端发 f2c_arg(child.data()),
!   被调者 `const json_value p = *static_cast<json_value*>(_p_p)` 从栈上拷
!   104 字节 ⇒ 每个子节点都报 "child variable x was not found"
!   (jf_test_01), json_value_get_child_by_name 取不到指针 ⇒ jf_test_20 SIGSEGV。
!
! Fortran:   PASS (gfortran 编译+运行, 打印 PTR_ACTUAL_CHECK: OK)
! alforce:   FAIL (ARM 1 的哑元读到栈垃圾 ⇒ PTR_ACTUAL_CHECK: BAD n=1)

module gpad_m
  implicit none
  integer, parameter :: gpad_want = 4242

  type :: node
     integer :: tag = 0
  end type node

  type :: box
     type(node), pointer :: head => null()
  end type box

  type :: walker
     integer :: hits = 0
   contains
     procedure :: matches
     procedure :: read_stmt
  end type walker

contains

  ! 值哑元 (既非 POINTER 也非 ALLOCATABLE) —— 表达式形式的绑定函数调用
  ! (ARM 1 / ARM 3)。它必须收到 TARGET。
  logical function matches(self, nd, want)
    class(walker), intent(inout) :: self
    type(node), intent(in) :: nd
    integer, intent(in) :: want
    self%hits = self%hits + 1
    matches = (nd%tag == want)
  end function matches

  ! 同一个哑元、同一个实参形状, 只是写成语句形式的绑定子程序 (ARM 2 / ARM 4)
  subroutine read_stmt(self, nd, got)
    class(walker), intent(inout) :: self
    type(node), intent(in) :: nd
    integer, intent(out) :: got
    got = nd%tag
  end subroutine read_stmt

end module gpad_m

program gap_pointer_actual_descriptor_object
  use gpad_m
  implicit none
  type(walker) :: w
  type(box)    :: b
  type(node), pointer :: child
  type(node)   :: plain
  integer :: got, bad

  bad = 0
  allocate(child)
  child%tag = gpad_want
  b%head => child
  plain%tag = gpad_want

  ! ARM 1 —— 具名局部 pointer 实参, 表达式形式的类型绑定调用 (红)
  if (w%matches(child, gpad_want)) then
     print '(A,I0)', 'ARM1 expr pointer actual   : ', child%tag
  else
     print '(A)', 'ARM1 expr pointer actual   : BAD'
     bad = bad + 1
  end if

  ! ARM 2 —— 同一个实参、同一个哑元, 语句形式 (对照: 今天已对)
  got = 0
  call w%read_stmt(child, got)
  if (got == gpad_want) then
     print '(A,I0)', 'ARM2 stmt pointer actual   : ', got
  else
     print '(A,I0)', 'ARM2 stmt pointer actual   : BAD got=', got
     bad = bad + 1
  end if

  ! ARM 3 —— 非指针实参, 同一个表达式形式 (对照: 今天已对)
  if (w%matches(plain, gpad_want)) then
     print '(A,I0)', 'ARM3 expr value actual     : ', plain%tag
  else
     print '(A)', 'ARM3 expr value actual     : BAD'
     bad = bad + 1
  end if

  ! ARM 4 —— 分量指示符作实参 + 语句形式 (对照: 今天已对)
  got = 0
  call w%read_stmt(b%head, got)
  if (got == gpad_want) then
     print '(A,I0)', 'ARM4 stmt component actual : ', got
  else
     print '(A,I0)', 'ARM4 stmt component actual : BAD got=', got
     bad = bad + 1
  end if

  if (bad /= 0) then
     print '(A,I0)', 'PTR_ACTUAL_CHECK: BAD n=', bad
  else
     print '(A)', 'PTR_ACTUAL_CHECK: OK'
  end if
end program gap_pointer_actual_descriptor_object
