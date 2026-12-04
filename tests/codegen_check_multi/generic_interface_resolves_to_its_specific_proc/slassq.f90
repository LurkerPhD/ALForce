! CODEGEN_CHECK
! `use LA_XISNAN` 的调用方: 泛型名必须解析成具体过程, 且必须 include 对头。
!
! 语料事实 (eddI baseline, SRC/slassq.cpp):
!
!   SRC/slassq.cpp:30:9: error: 'la_isnan' was not declared in this scope
!      30 |     if (la_isnan(scale) || la_isnan(sumsq)) {
!   src/runtime/abi_mangle.h:20:38: error: '__la_xisnan_MOD_sisnan' was not declared
!      88 |   if (amed > 0.0 || F2C_ABI_MODULE(la_xisnan, sisnan)(f2c_arg(amed))) {
!
! 同一个逻辑调用在**同一个文件里**被发射成两种形式 —— 泛型名漏进了生成码。
! 触发条件是文件里还有一个**同名不同类型的兄弟单元** keepscale:
! _get_arg_types 读的是一张按名字合并的扁平表, slassq 自己的 REAL scale
! 被 keepscale 的 INTEGER scale 顶掉, 泛型调用再也匹配不上单精度 SISNAN。
!
! 三条断言:
!   1. 裸泛型名 la_isnan( 一个都不许有 (它就是语料的编译错误本身);
!   2. 调用点是**模块 mangled 名 + 本单元的实际实参** —— 裸的
!      F2C_ABI_MODULE(la_xisnan, sisnan) 会被 la_xisnan.cpp 的定义与
!      la_xisnan.h 的声明满足, 合并核对时是空转的。哑元的 C++ 拼写带尾
!      下划线, 不是本用例的性质: 一切与内建同名的变量都由 decl_resolution
!      统一加 `_`(SCALE 是 F2018 内建), 与 `sum`/`index` 之类的哑元同理 ——
!      所以断言钉的是**这个实参**, 不是它的拼写来源;
!   3. 这个调用名必须由**它 include 的头**声明: la_xisnan.h 恰好被两个 TU
!      include (定义它的 la_xisnan.cpp + 调用它的 slassq.cpp)。若 include
!      决策选了同名的顶层 sisnan.h (sisnan_ 是**另一个符号**), 计数变 1。
! CHECK: NOT la_isnan(
! CHECK: HAS f2c::abi_call(F2C_ABI_MODULE(la_xisnan, sisnan), scale_)
! CHECK: COUNT 2 #include "la_xisnan.h"
subroutine slassq( n, x, incx, scale, sumsq )
   use LA_XISNAN, only: LA_ISNAN
   implicit none
   integer :: n, incx
   real(4) :: x(*), scale, sumsq
! KIND 显式(同 la_xisnan.F90): 本仓的 i8 配置同时打开 REAL8, 默认 REAL 会变
! 8 字节, 于是实参类型与「该匹配哪个具体过程」的对应被配置翻面 —— 这里钉的
! 是泛型名必须解析到具体过程, 不是默认 REAL 的宽度。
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
