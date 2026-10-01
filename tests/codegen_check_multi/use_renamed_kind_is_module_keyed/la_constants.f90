! CODEGEN_CHECK
! 一个别名必须携带**它所来自的那个实体**的字宽 —— 按模块键, 不按名字。
!
! 语料事实(edd 门禁 TEST 5): SRC/la_constants.f90 的 dp 是双精度, 而
! LSQ_MYSTRAN.f90:135 也声明了一个全局可见的 dp, 值不同。别名解析若按**名字**
! 取全局表, 拿到的是**另一个模块的** dp —— 声明就停在错的宽度。
!
! 后果是**接口截断**: DLARTG 的 5 个形参按 4 字节编译, 调用方在 XMM 里传
! double, 被调方只读低 32 位 —— 实测 DLARTG(1.0,-1.0,c,s,r) 返回
! c=5.26e-315, s=0, r=0(正确 c=0.7071, s=-0.7071, r=1.4142), r=0 让每次
! Givens 旋转退化, dsteqr 在 d=(2,3,4), e=(1,1,0) 上返回 info=2(不收敛)。
!
! 注意最小的两文件语料(只放 la_constants.f90 + dlartg.f90)**转译正确** ——
! 这不是灵异现象: 两张表冲突时才暴露, 说明缺的是"按模块键"这一半, 而不是
! 别名解引用或 KIND() 折叠(那两条已由 use_renamed_kind_alias 钉住)。
!
! 规则: 别名两侧是互相独立的 —— 局部名决定"我用哪个名字", USE 语句决定
! "这个名字来自哪个模块", 被引用的 PARAMETER 的值只有那个模块自己说了算。
! 所以本目录放一个**同名不同值**的污染模块, 断言必须区分两者。
!
! ⚠️ kind 用**显式字面量**(4 / 8)而不是 `kind(1.e0)` / `kind(1.d0)`:
! i8 构建额外传 `--real8`, 于是默认 REAL 变成 8 字节, `kind(1.e0)` 就等于 8 ——
! 那样"sp 是单精度"这一半断言在 real8 下必然为假(实测:只有 i8 两个配置 DIFF)。
! 显式字面量让断言与默认 REAL 宽度无关。KIND() 折叠由 use_renamed_kind_alias
! 负责, 不在本目录的判定面内。
!
! 断言按**哑元槽位**定位而不是类型名: 模块们自己也声明 real(dp)/real(sp),
! 类型名在合并文本里到处都是, 按类型名判会误伤。两个使用方用**不同哑元名**
! (A8/A4), 使 NOT 断言在混合文本里也唯一 —— 这正是把源文件分开的价值。
! CHECK: HAS f2c_r8*>(_p_a8)
! CHECK: NOT f2c_r4*>(_p_a8)
! CHECK: HAS f2c_r4*>(_p_a4)
! CHECK: NOT f2c_r8*>(_p_a4)
module LA_CONSTANTS
  integer, parameter :: sp = 4
  integer, parameter :: dp = 8
  real(dp), parameter :: dzero = 0.0_8
  real(sp), parameter :: szero = 0.0_4
end module LA_CONSTANTS
