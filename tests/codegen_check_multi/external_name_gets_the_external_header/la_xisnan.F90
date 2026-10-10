! CODEGEN_CHECK
! 模块 LA_XISNAN 的 CONTAINS 子程序, 与上面**同名**
! (连接名 __la_xisnan_MOD_disnan —— 两个不同的符号)。
module LA_XISNAN
contains
   logical function DISNAN( x )
   double precision :: x
   DISNAN = x.ne.x
   end function DISNAN
end module LA_XISNAN
