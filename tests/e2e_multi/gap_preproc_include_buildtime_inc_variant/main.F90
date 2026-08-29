! gap_preproc_include_buildtime_inc_variant — 判别变体：把 buildtime 生成的
! .inc 尖括号 #include 放在两个 SUBROUTINE 之间（非文件末尾），并把文件名 /
! 目录改为 OTHERGEN.inc / incgen/（非 GEN.F90.inc / geninc/）。任何「只丢弃
! 文件末尾 include」或「特判 GEN.F90.inc / geninc 名」的代理修法都会在这里
! 透传 #include <OTHERGEN.inc> 进生成的 C++，g++ 读到 Fortran 语法的
! OTHERGEN.inc 即 CPP_BUILD_FAIL；根因修复（丢弃所有转换时刻不可解析的
! include 指令，任意位置、任意文件名）必须 PASS。
SUBROUTINE FIRST_PART
   WRITE(*,'(A)') 'first'
END SUBROUTINE FIRST_PART

#include <OTHERGEN.inc>

SUBROUTINE SECOND_PART
   WRITE(*,'(A)') 'second'
END SUBROUTINE SECOND_PART
