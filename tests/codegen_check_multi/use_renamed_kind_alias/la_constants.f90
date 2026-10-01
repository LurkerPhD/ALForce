! CODEGEN_CHECK
! 用 ONLY 重命名的 kind 别名必须解引用成模块里的原名, 且值要折出来。
!
! 语料事实(edd 门禁 TEST 5): SRC/la_constants.f90 定义 sp/dp(都经 KIND(字面量)),
! 使用方大量写 `use LA_CONSTANTS, only: wp=>dp`, 于是 wp 的 kind 解析必须
! 走别名再取值。修前 wp 停在默认实数 -> 一批 LAPACK 翻译单元按单精度算。
!
! 两件事缺一不可(只修一件都不够):
!
! 1. **别名**: kind_resolution 必须把 wp 解引用成模块里的原名 dp —— 仓库已有
!    这条真源(ctx.module_rename_map, ModuleUsePass 填、ExprTypeResolutionPass
!    已在读), 只是 kind 解析这条路没接。
! 2. **KIND() 常量折叠**: dp = kind(1.d0) 的值是 HirFunctionCall, 而
!    eval_kind_constant 完全没有 call 分支 -> 拿到符号也求不出值。
!    (注意 args 里是 HirCallArg 包装, 真正的表达式在 .expr。)
!
! 只修 1 会得到 name='dp' -> None: **符号找到了但值求不出**, 仍然是 f2c_r4。
!
! 断言按**哑元槽位**定位, 不按类型名: 模块自己也出现 f2c_r8/f2c_r4, 合并核对
! 时"N 不许出现"会误伤它。_p_a 只属于使用方的 S。
! CHECK: HAS f2c_r8*>(_p_a)
! CHECK: NOT f2c_r4*>(_p_a)
!
! 反向红线: 别名从来不是符号 —— 解引用之后 `wp` 这个名字**不该出现**。
! 若只是把解析失败"跳过"(保持默认宽度), wp 就不会出现在输出里, 上一条也可能
! 因为别的路径而"碰巧"变绿; 这条钉住确实解引用了。
! (原测试还查 `kind(` 不泄漏, 但**不能**移植: 模块自己的输出里有 2 处 kind(,
!  混合核对时会误伤 —— 这正是把源文件分开也换不回来的东西。)
! CHECK: NOT wp
module LA_CONSTANTS
  use iso_fortran_env
  integer, parameter :: sp = kind(1.0)
  integer, parameter :: dp = kind(1.d0)
  real(dp), parameter :: dzero = 0.0_dp
end module LA_CONSTANTS
