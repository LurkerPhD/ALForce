! 驱动: 调用 u, 并把三个结果都印出来 —— 别名 PARAMETER 若没被内联成被导入的
! 那个实体, 要么编不过(裸 `zzero` 未声明), 要么取错值。
program p
  use MC, only: wp=>dp
  implicit none
  complex(wp) :: f, g, c, s, r
  f = (1.0_wp, 0.0_wp)
  g = (0.0_wp, 0.0_wp)
  call u(f, g, c, s, r)
  print *, c
  print *, s
  print *, r
end program p
