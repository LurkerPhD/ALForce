! 驱动: 给 SLASSQ 一组会让它走 tbig/tsml 分支的输入, 三个结果都印出来。
program p
  implicit none
  real :: x(3), scale, sumsq
  x(1) = 3.0e30
  x(2) = 1.0e-30
  x(3) = 1.0
  scale = 1.0
  sumsq = 1.0
  call SLASSQ(3, x, 1, scale, sumsq)
  print *, scale
  print *, sumsq
end program p
