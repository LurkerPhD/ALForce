! CODEGEN_CHECK
! 反向红线: **非** rename 的导入仍受遮蔽规则约束 —— 单元里同名的本地声明胜出
! (F2018 11.3.2)。别名不受遮蔽 (它只存在于 ONLY 列表里, 见
! ../renamed_value_alias_resolves_to_the_imported_entity), 但**普通**导入受。
!
! 两条断言都是结果判据: 本地声明带的初值 9.0e0 必须出现在单元里, 而导入那个
! 实体的值 (f2c_c16{0.0, 0.0}) 不得成为赋值右端。修复若靠"看到重名就一律用
! 导入", 第一句会红; 若靠"彻底取消遮蔽规则", 第二句会红。
!
! 注意 NOT f2c_c16{0.0, 0.0} 不能用作断言: 模块自己的 mc.cpp 里就有
! `static f2c_c16 zzero = f2c_c16{0.0, 0.0};` (合并核对会误伤) ——
! 所以第二句锚在赋值语句 `c = ` 上。
! CHECK: HAS f2c_c16 zzero = f2c_c16{9.0e0, 9.0e0};
! CHECK: NOT c = f2c_c16{0.0, 0.0}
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
