! gap_host_scope_shadowed_by_module_scope.f90
!   来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!     - 单元 'RESIZE_STACK' (json_value_clone_func_nonrecursive 的内部过程)
!     - 单元 'CREATE'      (json_add_*_by_path 的内部过程)
!
! 生产周期: src/json_value_module.F90   失败: F2C_FAIL -> H008
!   error[H008]: unit 'RESIZE_STACK' contains an untyped expression (HirBinaryOp):
!                ExprTypeResolutionPass left cpp_type=None
!   error[H008]: unit 'CREATE' contains an untyped expression (HirMemberAccess):
!                ExprTypeResolutionPass left cpp_type=None
!
! 根因: ExprTypeResolutionPass._symbol 的探测顺序是
!   单元作用域 -> 全局(模块)作用域 -> 宿主关联链;
!   而 Fortran 的名字解析要求**宿主关联优先于模块作用域** (F2018 19.3):
!   内部过程里写一个名字, 先看本单元, 再看它的宿主, 最后才是模块。
!   本模块的 abstract interface 哑元把 'p' / 'value' 注册进了**模块作用域**
!   (`json_traverse_callback_func(json,p,finished)` 与
!    `parser_func(json,unit,str,value)`), 于是:
!     * `resize_stack` 里的 `p`(宿主 integer) 被模块的 json_value 指针压掉
!       -> `p + 1_IK` 无类型 (HirBinaryOp);
!     * `create` 里的 `value`(宿主 character) 同理被压掉 -> 泛型 `create_*`
!       派发拿这个错类型的实参比对哑元, 一个候选都不命中
!       -> 成员访问无类型 (HirMemberAccess)。
!   实测插桩(全语料批量)的压掉事件正是这两条:
!     unit=create      name='value' host=CppStringType  module=json_value
!     unit=resize_stack name='p'    host=f2c_i4          module=json_value
!
! 判别对照 (缺任一案例就不指向本根因):
!   1. 把 abstract interface 的哑元改名 (p -> pp, value -> vvv), 模块作用域
!      不再有同名符号 -> 转换成功 (Generated 1 file(s), 0 error(s));
!   2. 不经内部过程(把引用放进宿主本体) -> 也转换成功 (此时单元作用域直接命中)。
!   => 失败当且仅当: 内部过程引用的名字在宿主作用域与模块作用域同时存在,
!      且两者类型不同。
!
! 语义权威: 名字解析的作用域顺序由 Fortran 标准固定(宿主关联优先于模块
!   作用域), 不是符号表的遍历顺序可以决定的。
!
! Fortran:   通过 (编译并运行; 输出 p_steps=1 / stored=hello / SELF-CHECK PASS)
! alforce:   失败 (error[H008] x2 —— 两个内部过程各报一条, 不产 .cpp)

module gap_shadow_mod
  implicit none

  type :: json_value
     integer :: iv = 0
  end type json_value

  type :: box_t
     integer :: n = 0
     character(len=16) :: s = ''
   contains
     procedure :: put_integer
     procedure :: put_char
     generic, public :: put => put_integer, put_char
  end type box_t

  ! 把 'p' / 'value' 注册进模块作用域的 abstract interface (与生产文件同形)
  abstract interface
     subroutine traverse_cb(json, p, finished)
       import :: json_value, box_t
       class(box_t), intent(inout) :: json
       type(json_value), pointer, intent(in) :: p
       logical, intent(out) :: finished
     end subroutine traverse_cb

     subroutine parser_cb(json, value)
       import :: json_value, box_t
       class(box_t), intent(inout) :: json
       type(json_value), pointer :: value
     end subroutine parser_cb
  end interface

contains

  subroutine put_integer(self, val)
    class(box_t), intent(inout) :: self
    integer, intent(in) :: val
    self%n = val
  end subroutine put_integer

  subroutine put_char(self, val)
    class(box_t), intent(inout) :: self
    character(len=*), intent(in) :: val
    self%s = val
  end subroutine put_char

  ! ---- 症状 1: untyped HirBinaryOp (生产: RESIZE_STACK) ----
  subroutine clone_walk(json, n)
    class(box_t), intent(inout) :: json
    integer, intent(in) :: n
    integer :: p          !! 宿主 integer :: p (被模块的 json_value :: p 压掉)
    p = 1
    call step()
    print '(A,I0)', 'p_steps=', p
  contains
    subroutine step()
      if (p + 1 > n) then     ! <== H008 HirBinaryOp
         p = n
      end if
    end subroutine step
  end subroutine clone_walk

  ! ---- 症状 2: untyped HirMemberAccess (生产: CREATE) ----
  subroutine add_by_path(json, value)
    class(box_t), intent(inout) :: json
    character(len=*), intent(in) :: value  !! 宿主 character :: value (被模块压掉)
    call dispatch()
    print '(A,A)', 'stored=', trim(json%s)
  contains
    subroutine dispatch()
      call json%put(value)     ! <== H008 HirMemberAccess (泛型 put 无候选)
    end subroutine dispatch
  end subroutine add_by_path

end module gap_shadow_mod

program gap_host_scope_shadowed_by_module_scope
  use gap_shadow_mod
  implicit none
  type(box_t) :: b
  call clone_walk(b, 3)
  call add_by_path(b, 'hello')
  if (b%s == 'hello' .and. b%n == 0) then
     print *, 'SELF-CHECK PASS'
  else
     print *, 'SELF-CHECK FAIL'
  end if
end program gap_host_scope_shadowed_by_module_scope
