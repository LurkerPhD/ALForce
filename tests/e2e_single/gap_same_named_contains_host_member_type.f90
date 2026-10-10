! gap_same_named_contains_host_member_type.f90
!
! 来源: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
!       全量转换时:
!         error[H008]: unit 'CREATE' contains an untyped expression
!                      (HirMemberAccess): ExprTypeResolutionPass left
!                      cpp_type=None
!
! 复现周期: edd 016-json-fortran, stem src/json_value_module.F90 (F2C_FAIL)
! Fortran:  通过 (编译并运行, exit 0, 自检 PASS)
! alforce:  失败 (error[H008] x1 -> HirMemberAccess, 不产出 .cpp)
!
! 根因 (已插桩实测, 非推断):
!   符号表的宿主关联记录 `_host_unit` 以 `(file_id, 单元名)` 键控, 同名单元只能留
!   一条。同一个文件里两个宿主各自 CONTAINS 一个**同名**子程序时, 先注册的宿主被
!   后注册的覆盖; 而 `host_chain_names(unit_name)` 只拿得到一个名字, 于是两个同名
!   子程序都按**同一个**宿主解析宿主关联。
!
!   实测 (插桩 ExprTypeResolutionPass._member_type):
!     _host_unit = {('f001','host_a'):'m', ('f001','inner'):'host_b',
!                   ('f001','host_b'):'m'}
!     unit='inner' -> host_chain_names('inner') = ['host_b', 'm']
!   即两个 inner 都取到 host_b 的宿主局部 `p`: type(tb)。
!   host_a 的 inner 里对 `p%x` 的成员访问, 便拿 type(tb) 去查成员表, 该类型没有
!   x -> 成员类型留空 -> H008。
!   (生产文件 json_value_module.F90 的 5 个 json_add_*_by_path 各自 CONTAINS 一个
!    名为 create 的内部过程, 每个宿主的局部 value 类型不同; 同名者互相覆盖, 于是
!    unit 'CREATE' 的成员访问无类型。生产里的 `json` 是 class(json_core) 哑元, 本例
!    把它压成宿主的一个局部派生类型变量, 机制不变。)
!
! 判别对照 (修复者用, 三条均已实测):
!   1. 把第二个内部过程改名 (inner -> inner_b) => 转换成功 (0 error);
!   2. 交换两个宿主的声明顺序 => 仍然失败 (证明不是"某个宿主胜出"的偶然);
!   3. 两个宿主的同名局部改成**同一个**类型 (type(ta)) => 转换成功
!      => 病根是"同名宿主局部**同名异型**", 不是同名内部过程本身。
!   结论: 失败当且仅当同文件内两个宿主各有同名 CONTAINS 子程序, 且两个宿主的同名
!   局部变量类型不同。两种声明顺序下总有一侧取到对方的类型, 故与顺序无关。
!
! 与已交付案例的区别 (不是同一个根因, 别当成重复):
!   gap_host_scope_shadowed_by_module_scope 修的是**探测顺序** (宿主关联 vs 模块
!   作用域, commit e2ff2d3d), 其判别对照是"给模块作用域的实体改名"; 本例模块里没有
!   任何同名实体, 改名对照也无效 —— 两个内部过程**同名**才是轴。
!   gap_host_association_same_named_contained_unit (未提交) 用泛型 type-bound 派发
!   间接暴露同一处记录, 目标类型取对了而实参类型取错; 本例的失败就在**成员类型本身**
!   (取到的是兄弟宿主的派生类型), 无需泛型/类型绑定参与。
!
! 语义权威: Fortran 的宿主关联是**单元身份**的函数 (F2018 19.3), 不是名字的函数;
!   按名字键控的宿主记录必然把两个同名子程序混为一谈。

module snchmt_mod
  implicit none
  private
  public :: run_a, run_b

  type :: ta
     integer :: x = 0
  end type ta

  type :: tb
     integer :: y = 0
  end type tb

contains

  ! ---- 宿主 A: 局部 p 是 type(ta) --------------------------------
  subroutine run_a(out)
    integer, intent(out) :: out
    type(ta) :: p
    p%x = 11
    call inner()
    out = p%x
  contains
    subroutine inner()
      ! <== 宿主链取成 host_b 时: p 被当成 type(tb), 无成员 x -> H008
      print '(A,I0)', 'a: p%x=', p%x
    end subroutine inner
  end subroutine run_a

  ! ---- 宿主 B: 同名的 CONTAINS 子程序, 局部 p 是 type(tb) ---------
  subroutine run_b(out)
    integer, intent(out) :: out
    type(tb) :: p
    p%y = 22
    call inner()
    out = p%y
  contains
    subroutine inner()
      ! <== 宿主链取成 host_a 时: p 被当成 type(ta), 无成员 y -> H008
      print '(A,I0)', 'b: p%y=', p%y
    end subroutine inner
  end subroutine run_b

end module snchmt_mod

program gap_same_named_contains_host_member_type
  use snchmt_mod, only: run_a, run_b
  implicit none
  integer :: a, b
  a = 0
  b = 0
  call run_a(a)
  call run_b(b)
  print '(A,I0)', 'a=', a
  print '(A,I0)', 'b=', b
  if (a == 11 .and. b == 22) then
     print '(A)', 'SELF-CHECK PASS'
  else
     print '(A)', 'SELF-CHECK FAIL'
  end if
end program gap_same_named_contains_host_member_type
