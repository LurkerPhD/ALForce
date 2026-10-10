! CODEGEN_CHECK
! USE-rename 的别名不能被同名符号遮蔽掉 —— 它必须解析到**被导入的那个**实体。
!
! 语料事实 (eddK census, SRC/zlartg.cpp:38, 源码 zlartg.f90:117,148):
! 模块 la_constants.f90 同时定义 czero = complex(sp) 与 zzero = complex(dp)
! (同名不同 kind), 使用方写
!
!     use LA_CONSTANTS, only: ..., czero=>zzero, ...        ! 117
!     if( g == czero ) then                                 ! 148
!
! 发射成**裸标识符** zzero (模块原名), 既无声明也不可见:
!   error: 'zzero' was not declared in this scope; did you mean 'bzero'?
! 触发条件是 only: 子句 (受控差分实测: 无 only 时正确内联成 f2c_c16{...})。
!
! 断言锚在**使用点**上, 而不是裸的 f2c_c16{0.0, 0.0}: 模块自己的 mc.cpp 里
! 就有 `static f2c_c16 zzero = f2c_c16{0.0, 0.0};` —— 合并核对时只写类型名/值
! 会**被它满足**。`g == ` 这个前缀只在比较点出现。
! (实测: `g == f2c_c16{0.0, 0.0}` 只出现在 u.cpp, 计数 1; `g == zzero` 计数 0;
!  裸 `zzero` 在 mc.cpp 计数 1, 故不可用作 NOT。)
!
! 并列的「多别名 ONLY 列表整单元编得过」已由
! tests/e2e_multi/use_rename_alias_is_not_shadowed 覆盖 (同一个 MC 模块,
! 同一份多别名 u.f90, 由驱动调用并逐值对拍)。
! 反向红线 (**非**别名的导入仍受遮蔽规则约束) 在
! ../non_renamed_import_still_obeys_the_shadow_rule。
! CHECK: HAS g == f2c_c16{0.0, 0.0}
! CHECK: NOT g == zzero
module MC
   integer, parameter :: sp = kind(1.0e0)
   integer, parameter :: dp = kind(1.0d0)
   real(sp),    parameter :: rzero = 0.0_sp
   real(dp),    parameter :: dzero = 0.0_dp
   real(dp),    parameter :: done  = 1.0_dp
   real(dp),    parameter :: dtwo  = 2.0_dp
   complex(sp), parameter :: czero = (0.0_sp, 0.0_sp)
   complex(dp), parameter :: zzero = (0.0_dp, 0.0_dp)
   real(dp),    parameter :: dsafmin = 2.2250738585072014e-308_dp
   real(dp),    parameter :: dsafmax = 8.988465674311579e+307_dp
end module MC
