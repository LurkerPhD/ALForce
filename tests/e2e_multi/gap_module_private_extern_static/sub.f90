! gap_module_private_extern_static — converted unit.
!
! Source: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90
!   SUBROUTINE LINK0
!     USE MODEL_STUF, ONLY : ... (多处)
!     INTEGER(LONG) :: I,J       (第 107 行, DO 循环下标)
! 生成的 LINK0.cpp 在 -fno-automatic 下把 I/J 提升为文件级
!   static f2c_i4 i = {}; static f2c_i4 j = {};
! 而 include 的 MODEL_STUF.h 泄漏 PRIVATE 成员:
!   extern f2c_integer i; extern f2c_integer j;
! → 冲突。
!
! NEEDS_FNO_AUTOMATIC
subroutine gap_sub
  use gap_priv_mod, only : k, set_k
  implicit none
  integer :: i
  integer :: j
  i = 10
  j = 5
  call set_k
  k = i + j
  if (k == 15) then
    write(6,'(a)') 'PASS'
  else
    write(6,'(a)') 'FAIL'
  endif
end subroutine gap_sub
