! 模块定义: 泛型接口 LA_ISNAN 的两个具体过程, 其中一个与 sisnan.f 的
! **顶层** SISNAN 同名 (连接名不同: __la_xisnan_MOD_sisnan vs sisnan_)。
!
! KIND 用**显式字面量**: 本仓的 i8 配置同时打开 REAL8 (runner.py 在 int8 时
! 追加 -DREAL8=ON), 于是默认 REAL 变成 8 字节 —— `real :: x` 的两个具体过程
! 与调用方的 `real :: scale` 全部落到 f2c_r8, 泛型派发**合法地**改选 DISNAN。
! 应在每个配置里唯一, 所以两侧都写 real(4)/real(8)。
!
! 迁移自 tests/unit/test_generic_interface_name_resolves.py (2026-10-11);
! 文本判据在
! tests/codegen_check_multi/generic_interface_resolves_to_its_specific_proc。
module LA_XISNAN
   interface LA_ISNAN
   module procedure SISNAN
   module procedure DISNAN
   end interface
contains
   logical function SISNAN( x )
   real(4) :: x
   SISNAN = x.ne.x
   end function SISNAN
   logical function DISNAN( x )
   real(8) :: x
   DISNAN = x.ne.x
   end function DISNAN
end module LA_XISNAN
