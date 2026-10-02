! 一维别名 —— 改类不改实例的基线。
!
! 判据是与 gfortran 逐值对拍: DATA 只作用在别名上时整条被丢弃,
! 别名视图建好了却没人写数据, 数组全 0 —— 编得过, 只有值能分开。
      PROGRAM P
      DOUBLE PRECISION V(6), VA(3), VB(3)
      EQUIVALENCE (V(1),VA(1)),(V(4),VB(1))
      DATA VA/1.D0, 2.D0, 3.D0/
      DATA VB/4.D0, 5.D0, 6.D0/
      WRITE(*,'(6F8.1)') V
      END
