! EQUIVALENCE 别名上的 DATA 必须真的写进别名视图。
!
! 判据是与 gfortran 逐值对拍: DATA 只作用在别名上时整条被丢弃,
! 别名视图建好了却没人写数据, 数组全 0 —— 编得过, 只有值能分开。
      PROGRAM P
      DOUBLE PRECISION X(2,4), XA(2,2), XB(2,2)
      EQUIVALENCE (X(1,1),XA(1,1)),(X(1,3),XB(1,1))
      DATA XA/1.D0, 2.D0, 3.D0, 4.D0/
      DATA XB/5.D0, 6.D0, 7.D0, 8.D0/
      WRITE(*,'(4F8.1)') X(1,1), X(2,1), X(1,2), X(2,2)
      WRITE(*,'(4F8.1)') X(1,3), X(2,3), X(1,4), X(2,4)
      END
