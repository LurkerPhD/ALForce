! 驱动: 调用 SLASSQ 并把 SCALE/SUMSQ 打印出来, 于是"泛型名没解析"既是构建
! 失败(裸 la_isnan 未声明), 也是一次可对拍的实际运算。
!
! SCALE/SUMSQ 不是 NaN, 所以两个 la_isnan 都是 .FALSE.; 循环把三个元素的平方
! 累进 AMED, 出循环时 SCALE=1.0 落入 amed 分支, 结果 SCALE≈sqrt(15)。
program pdrive
  implicit none
  real(4) :: x(3), scale, sumsq
  x(1) = 1.0
  x(2) = 2.0
  x(3) = 3.0
  scale = 1.0
  sumsq = 1.0
  call slassq(3, x, 1, scale, sumsq)
  write(*, '(A,F8.3)') 'scale=', scale
  write(*, '(A,F8.3)') 'sumsq=', sumsq
end program pdrive
