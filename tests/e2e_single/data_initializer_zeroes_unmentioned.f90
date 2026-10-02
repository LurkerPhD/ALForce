! DATA 语义是 Fortran 定义的, 与任何 flag 无关: 值表按列主序填充, **未提及**的元素
! 保持零。判据是程序输出 (默认模式, 不带 -finit-local-zero): v = 7 8 0 0 ...
!
! (并列的几条查生成码文本/汇编, 判的是 --finit-local-zero 这个 flag 的形态, 留 unit。)
program pd
  integer :: v(6)
  data v / 7, 8, 4*0 /
  write(*, '(6I3)') v
end program pd
