! gap_module_private_extern_static — module 的 PRIVATE 成员泄漏到生成的
! module 头（extern 声明），而 using unit 在 -fno-automatic 下把同名局部
! 变量提升为文件级 static → `'i' was declared 'extern' and later 'static'`
! 编译冲突。
!
! 来源: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03
!   INTEGER, PRIVATE :: I, J          (module 第 39 行)
! 与 LINK0.f90（SUBROUTINE LINK0 内 INTEGER(LONG) :: I,J）一起转换时：
!   MODEL_STUF.h:  extern f2c_integer i; extern f2c_integer j;
!   LINK0.cpp:     static f2c_i4 i = {}; static f2c_i4 j = {};
!   → LINK0.cpp:93/94: error: 'i' was declared 'extern' and later 'static'
!
! Root cause: 转换 module 时把 PRIVATE 成员也写进 .h 的 extern 声明；
! using unit 的 -fno-automatic 局部变量提升为文件级 static 时与 extern 同名
! 冲突。调用 module 内部过程会触发 sub.cpp include module 头（复现前提）。
!
! NEEDS_FNO_AUTOMATIC 是复现关键：无该标记时 sub 的局部 i/j 留在函数体内
! （遮蔽 extern，无冲突）；有该标记时提升为文件级 static → 冲突。
!
! Fortran:   PASS (prints PASS PASS)
! deepf2c:   FAIL (build: 'i'/'j' was declared 'extern' and later 'static')
module gap_priv_mod
  implicit none
  integer, private :: i = 0
  integer, private :: j = 0
  integer :: k = 0
  save
contains
  subroutine set_k
    k = k + 1
  end subroutine set_k
end module gap_priv_mod
