! 模块 LA_XISNANX, 不 `USE` 它的调用方也要能 include 到顶层 sisnanx_ 的头。
!
! 两个子程序同名 `SISNANX` 会与顶层 sisnanx.f 里的 `SISNANX` 重名, 但模块内的
! 那个被改名 (连接名 __la_xisnanx_MOD_sisnanx), 与顶层 sisnanx_ 是两个不同的
! 符号 —— 所以链接期不冲突, 冲突只发生在 include 选择上。
!
! `LA_ISNAN` 存在的意义是让 caller 的 `USE ... ONLY: LA_ISNAN` 是一次真实
! 引用 (不是空 USE), 从而判别"该单元 USE 了模块"这件事是否错误地决定了
! EXTERNAL 调用的头。
module LA_XISNANX
contains
   logical function LA_ISNAN( x )
   double precision, intent(in) :: x
   LA_ISNAN = .false.
   end function LA_ISNAN

   logical function SISNANX( x )
   double precision, intent(in) :: x
   SISNANX = .true.
   end function SISNANX
end module LA_XISNANX
