! gap_duplicate_generic_binding.F90 — 来源: benchmark/016-json-fortran
!   json-fortran/src/json_value_module.F90  (json_core%add_by_path)
!   json-fortran/src/json_file_module.F90   (json_file%add / %update / %rename)
!
! 生产周期: json_file_module.F90 / json_value_module.F90  失败: F2C_FAIL -> H008
!
! 根因: 一个类型里同名的 GENERIC 绑定被条件编译分支声明了不止一次。真实构建
!       只会取其中一支,两支互斥 —— 而 f2c 按裁决【保留全部分支】,于是同一个
!       类型上出现了两个同名 generic 绑定。谁把「两个声明」读成「后一个覆盖
!       前一个」,generic 派发的候选集就少了另一支的全部 specific,调用点匹配
!       不到具体过程,`me%put` 的 HirMemberAccess 留在 cpp_type=None -> H008。
!
!   016 的形状 (json_value_module.F90:470 起):
!       generic,public :: add_by_path => MAYBEWRAP(json_add_member_by_path),&
!                                        MAYBEWRAP(json_add_integer_by_path),& ...
!   #ifdef USE_UCS4
!       generic,public :: add_by_path => json_add_string_by_path_value_ascii,& ...
!   #endif
!   非 UCS4 构建取第一支；保留两支后第二支"覆盖"第一支，
!   `me%core%add_by_path(me%p, path, val, found, was_created)` (整数) 便无候选
!   -> error[H008]: unit 'JSON_FILE_ADD_INTEGER' ... (HirMemberAccess)。
!
! 语义权威: 两个参考编译器对「同名 generic 绑定重复声明」的读法都是【累加
!   specific】(实测 gfortran 与 ifort 均如此 —— 见下方 dup 形状的验证),而不是
!   后者覆盖前者。这正是「每一支与外面组装起来都正确」所要求的口径: 每个分支
!   各自写的是"该构建下完整的 generic 声明"。
!
! Fortran:   通过 (编译并运行，输出 VAL=7)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)
!
! 说明: `#ifdef EXTRA_KIND` 在语料自身的构建里是未定义的,所以参考构建取的是
!   "外面那一支";f2c 保留两支后必须在两支的 specific 并集上派发。

module dup_generic_binding_mod
  implicit none
  private
  public :: run

  type, public :: holder
     integer :: val = 0
   contains
     procedure, pass(me) :: put_int
     generic, public :: put => put_int
#ifdef EXTRA_KIND
     procedure, pass(me) :: put_real
     generic, public :: put => put_real
#endif
  end type holder

contains

  subroutine put_int(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v
    me%val = v
  end subroutine put_int

  subroutine put_real(me, v)
    class(holder), intent(inout) :: me
    real, intent(in) :: v
    me%val = int(v)
  end subroutine put_real

  subroutine run()
    type(holder) :: h
    call h%put(7)
    print '(A,I0)', 'VAL=', h%val
  end subroutine run

end module dup_generic_binding_mod

program gap_duplicate_generic_binding
  use dup_generic_binding_mod
  implicit none
  call run()
end program gap_duplicate_generic_binding
