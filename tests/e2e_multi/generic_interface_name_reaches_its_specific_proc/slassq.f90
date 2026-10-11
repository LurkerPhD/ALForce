! `use LA_XISNAN` 的调用方: 泛型名必须解析成具体过程, 且必须 include 对头。
!
! 语料事实 (eddI baseline, SRC/slassq.cpp):
!
!   SRC/slassq.cpp:30:9: error: 'la_isnan' was not declared in this scope
!      30 |     if (la_isnan(scale) || la_isnan(sumsq)) {
!   src/runtime/abi_mangle.h:20:38: error: '__la_xisnan_MOD_sisnan' was not declared
!
! 同一个逻辑调用在**同一个文件里**被发射成两种形式 —— 泛型名漏进了生成码。
! 触发条件是文件里还有一个**同名不同类型的兄弟单元** keepscale:
! _get_arg_types 读的是一张按名字合并的扁平表, slassq 自己的 REAL scale
! 被 keepscale 的 INTEGER scale 顶掉, 泛型调用再也匹配不上单精度 SISNAN。
!
! 迁移自 tests/unit/test_generic_interface_name_resolves.py (2026-10-11);
! 文本判据在
! tests/codegen_check_multi/generic_interface_resolves_to_its_specific_proc。
! 这里保留**编译判据**: 泛型名漏进生成码就是编译错误本身。
subroutine slassq( n, x, incx, scale, sumsq )
   use LA_XISNAN, only: LA_ISNAN
   implicit none
   integer :: n, incx
   real(4) :: x(*), scale, sumsq
! KIND 显式(同 la_xisnan.F90): 本仓的 i8 配置同时打开 REAL8, 默认 REAL 会变
! 8 字节, 于是实参类型与「该匹配哪个具体过程」的对应被配置翻面。
   if( la_isnan( scale ) .or. la_isnan( sumsq ) ) then
      scale = 0.0
      sumsq = 1.0
   end if
end subroutine slassq

subroutine keepscale( scale )
   implicit none
   integer :: scale
   scale = scale + 1
end subroutine keepscale
