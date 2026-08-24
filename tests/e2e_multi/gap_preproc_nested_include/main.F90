! gap_preproc_nested_include — #include 的 .inc 文件自身又 #include 另一个
! .inc（嵌套 include）。单层内联会把内层 #include 原样留在预处理文本里，
! 转译后 g++ 把 Fortran .inc 当 C++ 编译 → BUILD_FAIL。
program gap_preproc_nested_include
  call msg_level1()
  call msg_level2()
  print *, 'main reached'
end program gap_preproc_nested_include

#include "level1.F90.inc"
