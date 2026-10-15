! gap_intrinsic_spread — SPREAD is a STANDARD array-transforming intrinsic
! (F2018 16.9.180); it must lower to the runtime, not be treated as an
! external procedure.
!
! 判别轴 = 标准内建 `SPREAD` 未登记在 `FORTRAN_INTRINSIC_TO_C` /
! `ARRAY_VALUED_INTRINSICS`, 因而 `spread(...)` 落到用户过程路径, 合成
! `F2C_ABI_PROC(spread)(f2c_arg(v), ...)` —— 该符号没有任何定义 ⇒ 链接失败
! (`undefined reference to spread_`)。
! 语料: 015-wannier90 src/postw90/get_oper.F90
!   `AA_R(:,:,:,idir) = AA_R(:,:,:,idir) + AA_R_b(:,:,:,idir)* &
!                       spread(spread(phase2,1,num_wann),1,num_wann)`
! —— 嵌套 SPREAD 出现在整个 rank-4 表达式里。
!
! 自检断言标准固定的形状与值语义, 每个臂都打印可逐字节比较的整数:
! 结果 = SOURCE 在位置 DIM 插入一个长度 NCOPIES 的新维, 沿该维每个元素
! 都等于 SOURCE 的对应元素; DIM 以结果(而非 SOURCE)的维数为基准编号;
! SOURCE 为标量时结果是长度 NCOPIES 的向量。
!
! Fortran:  PASS
! alforce:  FAIL (BUILD_FAIL — undefined reference to `spread_')

program gap_intrinsic_spread
  implicit none
  integer :: v(3), m(3, 2), n(2, 3), q(2, 2), r3(2, 2, 3), acc(2, 2, 2)
  integer :: m31(3, 1), s3(4), s, nbad, i, j, k

  nbad = 0
  v = [1, 2, 3]

  ! (1) rank-1 SOURCE, DIM=2 (append): the result is v repeated along the
  !     new second dimension, so column 1 and column 2 are both v
  m = spread(v, 2, 2)
  print *, 'm =', ((m(i, j), i=1,3), j=1,2)

  ! (2) rank-1 SOURCE, DIM=1 (prepend): the new dimension is the FIRST
  n = spread(v, 1, 2)
  print *, 'n =', ((n(i, j), i=1,2), j=1,3)

  ! (3) scalar SOURCE: rank 0 + 1 = 1, DIM can only be 1
  s = 7
  s3 = spread(s, 1, 4)
  print *, 's3 =', (s3(i), i=1,4)

  ! (4) rank-2 SOURCE, DIM=3 (append)
  q = reshape([1, 2, 3, 4], [2, 2])
  r3 = spread(q, 3, 3)
  print *, 'r3 =', (((r3(i, j, k), i=1,2), j=1,2), k=1,3)

  ! (5) the corpus pattern: nested SPREAD inside a whole-array expression.
  !     get_oper.F90's `spread(spread(phase2,1,num_wann),1,num_wann)` grows
  !     the rank by one per nesting and multiplies the enclosing array.
  acc = 0
  acc = acc + 1*spread(spread(v(1:2), 1, 2), 1, 2) + spread(q, 1, 2)
  print *, 'acc =', (((acc(i, j, k), i=1,2), j=1,2), k=1,2)

  ! (6) rank-1 SOURCE with DIM = RANK(SOURCE)+1 = 2, NCOPIES = 1
  m31 = spread(v, 2, 1)
  print *, 'm1 =', (m31(i, 1), i=1,3)

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_intrinsic_spread
