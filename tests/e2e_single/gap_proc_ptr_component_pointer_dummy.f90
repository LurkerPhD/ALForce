! gap_proc_ptr_component_pointer_dummy — 经过程指针分量的调用, 其「被调者声明」
! 是分量自己声明的那个接口 (F2018 R741: PROCEDURE(iface)), 于是每个哑元的属性
! 对该调用同样有约束力。生成端完全按「未知被调者」处理, 于是接口里
! `type(node), pointer` 的哑元收到的是 TARGET 而不是 DESCRIPTOR OBJECT
! (F2018 15.5.2.4) —— 被调者把 pointee 当描述符解引用, `associated(v)` 为假。
!
! 判别轴 = 「经分量调用」这一共同机制不是判据:
!   ARM 2(对照) 是同一声明、同样属性的一次【直接】调用, 今天就是对的,
!   把「pointer 哑元」这一共同点从判据里排除; 只有「调用点经分量、
!   因而被调者声明来自接口」这一条能让本用例变红。
!
! 参考编译器的判据(gfortran -fdump-tree-original, 同一份源码):
!   call p%fill(n)  ⇒  p.fill (&class.3, &n);      <- 指针变量自身的地址
!   alforce 发成     p.fill (&p, f2c::target_object(n));
!
! 来源: benchmark/016-json-fortran json_value_module.F90:308 + :10063
!   procedure(parser_func),pointer :: parse_value => parse_value_recursive
!   call json%parse_value(unit=iunit, str=CK_'', value=p)
!   parser_func 的 `value` 是 `type(json_value),pointer` ⇒ 生成端发
!   f2c::target_object(p), parse_value_recursive 的 value 引用到 pointee 首字节,
!   `associated(value)` 随即报 "Error in parse_value: value pointer not associated."
!   (jf_test_01/03 修好 passed-object 之后暴露出来的第二层; jf_test_20 的
!   pointer 分量路径同源)。
!
! Fortran:   PASS (gfortran 编译+运行, 打印 OK)
! alforce:   FAIL (PPC_PTR_DUMMY_CHECK: BAD null)

module gppcpv_m
  implicit none

  type :: node
     integer :: tag = 0
  end type node

  type :: parser
     procedure(set_iface), pointer :: fill => fill_impl
  end type parser

  abstract interface
     subroutine set_iface(self, v)
       import :: parser, node
       class(parser), intent(inout)       :: self
       type(node), pointer, intent(inout) :: v
     end subroutine set_iface
  end interface

contains

  ! 被分量指向的过程
  subroutine fill_impl(self, v)
    class(parser), intent(inout)       :: self
    type(node), pointer, intent(inout) :: v
    if (.not. associated(v)) then
       print *, 'PPC_PTR_DUMMY_CHECK: BAD null'
    else
       v%tag = v%tag + 1
       print '(A,I0)', 'PPC_PTR_DUMMY_CHECK: OK tag=', v%tag
    end if
  end subroutine fill_impl

  ! 同一接口的一份直接调用(对照臂): 被调者声明同样来自接口,
  ! 但调用点是 `PROCEDURE(iface), pointer` 【哑元】而非分量 —— 今天已正确
  subroutine call_direct(f, self, v)
    procedure(set_iface), pointer, intent(in) :: f
    class(parser), intent(inout)              :: self
    type(node), pointer, intent(inout)        :: v
    call f(self, v)
  end subroutine call_direct

end module gppcpv_m


program gap_proc_ptr_component_pointer_dummy
  use gppcpv_m
  implicit none
  type(parser) :: p
  type(node), pointer :: n
  integer :: bad

  bad = 0

  ! ARM 1(判据): 经分量的调用 —— 指针哑元必须收到描述符对象
  p%fill => fill_impl
  allocate(n)
  n%tag = 41
  call p%fill(n)
  if (n%tag /= 42) then
     bad = bad + 1
  end if

  ! ARM 2(对照): 同一接口经 `procedure(iface), pointer` 哑元调用, 今天已正确
  n%tag = 41
  call call_direct(p%fill, p, n)
  if (n%tag /= 42) then
     bad = bad + 1
  end if

  deallocate(n)

  if (bad == 0) then
     print *, 'PPC_PTR_DUMMY_CHECK: ALL OK'
  else
     print *, 'PPC_PTR_DUMMY_CHECK: BAD count=', bad
  end if
end program gap_proc_ptr_component_pointer_dummy
