! gap_proc_ptr_component_pass_object — 过程指针分量的「传对象」语义被丢弃:
! 分量声明没有 NOPASS 时, 接口的第一个哑元就是 passed-object dummy
! (F2018 R741 + 7.5.1.1), `o%p(a)` 必须把 `o` 作为第一个实参传出。
! 生成端只发写了实参: 对象缺失 ⇒ 每个实参左移一格。
!
! 判别轴 = 「调用经分量」这件事本身不是判据(ARM 4 / NOPASS 分量今天就是对的),
! 只有「该调用是否注入 passed-object」这一条能让本用例变红。
!
! 来源: benchmark/016-json-fortran json_value_module.F90:308
!   procedure(parser_func),pointer :: parse_value => parse_value_recursive
!   json_value_module.F90:10063
!   call json%parse_value(unit=iunit, str=CK_'', value=p)
! 生成端发成
!   (*reinterpret_cast<void(*)(void*,void*,void*,void*)>(json.parse_value))
!       (&iunit, str, target_object(p), 0)
! 于是 parse_value_recursive 的 class(json_core) 哑元 = &iunit(栈),
! 它把异常抛进一段不是调用者 json 的内存: 真正的 json 从未被推进,
! json_parse_end 于第 1 个字符处报 "Unexpected character found after
! parsing value. {" —— jf_test_01 / jf_test_03;
! jf_test_20 走 json_parse_string 同一条错调用, 直接 SIGSEGV。
!
! Fortran:   PASS (gfortran 编译+运行, 打印 OK)
! alforce:   FAIL (SIGSEGV 或 PPC_PASSED_OBJECT_CHECK: BAD)

module gppcpo_m
  implicit none

  type :: t
     integer :: state = 0
     ! 无 NOPASS: 接口首哑元是 passed-object dummy
     procedure(work_iface), pointer :: work => work_impl
     ! 对照臂: NOPASS 分量 —— 今天已经正确, 对象本来就不该传
     procedure(info_iface), pointer, nopass :: info => info_impl
  end type t

  abstract interface
     subroutine work_iface(self, name, val)
       import :: t
       class(t), intent(inout)      :: self
       character(len=*), intent(in) :: name
       integer, intent(in)          :: val
     end subroutine work_iface

     subroutine info_iface(name, val)
       character(len=*), intent(in) :: name
       integer, intent(out)         :: val
     end subroutine info_iface
  end interface

contains

  subroutine work_impl(self, name, val)
    class(t), intent(inout)      :: self
    character(len=*), intent(in) :: name
    integer, intent(in)          :: val
    self%state = self%state + val
    print '(A,I0,A,A,A,I0)', 'work: state=', self%state, &
         ' name=[', trim(name), '] val=', val
  end subroutine work_impl

  subroutine other_impl(self, name, val)
    class(t), intent(inout)      :: self
    character(len=*), intent(in) :: name
    integer, intent(in)          :: val
    self%state = self%state + 1000 + val
    print '(A,I0,A,A,A,I0)', 'other: state=', self%state, &
         ' name=[', trim(name), '] val=', val
  end subroutine other_impl

  subroutine info_impl(name, val)
    character(len=*), intent(in) :: name
    integer, intent(out)         :: val
    val = 2 * len_trim(name)
    print '(A,I0)', 'info: val=', val
  end subroutine info_impl

end module gppcpo_m


program gap_proc_ptr_component_pass_object
  use gppcpo_m
  implicit none
  type(t)  :: o, q
  integer  :: v
  integer  :: bad

  bad = 0

  ! ARM 1: 位置实参经 PASS 分量 —— 对象必须作为第一个实参传出
  o%state = 1
  call o%work('abc', 41)
  if (o%state /= 42) bad = bad + 1

  ! ARM 2: 同一分量, 关键字实参(corpus 的写法:
  !        `call json%parse_value(unit=..., str=..., value=p)`)
  o%state = 100
  call o%work(name='de', val=7)
  if (o%state /= 107) bad = bad + 1

  ! ARM 3: 运行期改过地址 —— 调用必须走对象持有的那个地址,
  !        而不是声明里的默认初值(分量调用是间接调用)
  q%state = 5
  q%work => other_impl
  call q%work('x', 2)
  if (q%state /= 1007) bad = bad + 1

  ! ARM 4(对照): NOPASS 分量 —— 对象不传, 今天已正确
  v = 0
  call o%info('abcd', v)
  if (v /= 8) bad = bad + 1

  if (bad == 0) then
     print *, 'PPC_PASSED_OBJECT_CHECK: OK'
  else
     print *, 'PPC_PASSED_OBJECT_CHECK: BAD count=', bad
  end if
end program gap_proc_ptr_component_pass_object
