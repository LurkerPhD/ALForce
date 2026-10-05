! gap_unformatted_write.f90 — 来源: benchmarks/MYSTRAN/Source/UTIL/WRITE_MATRIX_1.f90
!   (SUBROUTINE WRITE_MATRIX_1 将稀疏矩阵以 compressed-row 格式写 unformatted 文件:
!    WRITE(UNT) NTERM / DO I=1,NROWS / DO J=1,NTERM_ROW_I / WRITE(UNT) I,J_MATIN(K),MATIN(K))
! 生产周期: MYSTRAN bisect_logs/012.log  失败: TIMEOUT
!   (vic/10/NAS S30 mitc8 Raasch hook.bdf 60.1s > 60s; 同轮其余 469 deck 全 PASS)
! 根因: src/runtime/write.h 的 unformatted 记录写路径每条记录执行
!   fflush + ftruncate + 2xfseeko + 4xfwrite（均为系统调用），而 gfortran 是
!   缓冲写。实测标定: 100 万条 (INTEGER,INTEGER,REAL*8) unformatted 记录
!   gfortran 0.08s vs alforce C++ 4.18s（~52x 退化，System time 0->2.1s）。
!   MYSTRAN 全程序验证: 纯 Fortran 10.8s PASS vs 含 WRITE_MATRIX_1.cpp 混合版
!   62.3s（System time 0.59s->24.5s）-> 超过 benchmark 60s 阈值。
! Fortran: 通过 (编译并运行, 约 2s 完成, 退出码 0, stdout 输出条数+末值)
! alforce: 失败 (TIMEOUT, C++ 2000 万条 unformatted 写耗时 > 60s)
program gap_unformatted_write
integer :: i, j, n
real(8) :: v
n = 20000000
open(unit=10, file='gap_unf.dat', form='unformatted', status='replace')
do i = 1, n
   j = i
   v = dble(i)
   write(10) i, j, v
enddo
close(10)
write(*,*) 'wrote', n, 'records last v =', v
end program
