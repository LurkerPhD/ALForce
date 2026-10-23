! gap_deferred_char_alloc_scalar_source — `allocate(character(:), allocatable
! :: a(:), source=scalar)` must give the array the SOURCE's length parameter
! as its element length, as well as its shape.
!
! F2018 9.7.1.2: the allocation object takes the shape of the source-expr and,
! for a CHARACTER object, its type parameters.  The two facts are independent:
! the array's ELEMENT COUNT comes from the ALLOCATE's own shape, and its
! ELEMENT LENGTH comes from the SOURCE.  A source that is a SCALAR still
! supplies the length — only the SHAPE cannot come from it (a scalar has no
! shape, so the bounds written in the ALLOCATE are used).
!
! 判别轴 = source 是**标量**(`'def'`), 不是数组值。sizing 走 ALLOCATE 自带的
! 边界, 而 element LEN 只能来自 source。生成端把"element length 来自 operand"
! 的判据挂在了"operand 是 shaped array"上, 于是标量 source 一条 `resize_each`
! 都没得到: 数组建出来了 (size 对), 但每个元素宽度是 0, 打印出来是空串。
! 断言分别打印 LEN 和内容, 两个事实分开看, 不靠格式化的前导空白。
!
! Fortran:   PASS (gfortran, all four configs)
! alforce:   FAIL (DIFF — 元素长度 0, 打印空串)

program gap_deferred_char_alloc_scalar_source
  implicit none
  character(:), allocatable :: a(:)      ! F2018 9.7.1.2 — the whole point
  character(:), allocatable :: b(:)
  character(:), allocatable :: c(:)
  character(:), allocatable :: s(:)
  integer :: n

  n = 2

  ! (1) explicit extent, SCALAR source.  Shapes from the bound, LEN from 'def'.
  allocate(a(2), source='def')
  print '(i0,1x,i0,1x,a,a,a)', size(a), len(a(1)), '[', a(1), ']'

  ! (2) bound-pair form: `lo:hi` carries the shape, the source carries LEN.
  allocate(b(1:n), source='xy')
  print '(i0,1x,i0,1x,a,a,a)', size(b), len(b(2)), '[', b(2), ']'

  ! (3) control — a SHAPED source states both.  This one already works; it
  !     guards against a fix that helps (1)/(2) by breaking the array path.
  allocate(c(2), source=['mn','pq'])
  print '(i0,1x,i0,1x,a,a,a)', size(c), len(c(2)), '[', c(2), ']'

  ! (4) a scalar VARIABLE source, so the length is a run-time value rather
  !     than a literal — a fix that folds the literal only would miss this.
  block
    character(len=4) :: w
    w = 'wxyz'
    allocate(s(3), source=w)
    print '(i0,1x,i0,1x,a,a,a)', size(s), len(s(3)), '[', s(3), ']'
  end block

end program gap_deferred_char_alloc_scalar_source
