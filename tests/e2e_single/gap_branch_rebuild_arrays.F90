program gap_branch_rebuild_arrays
#ifdef USE_ALT
  integer, parameter :: n = 4
  integer, parameter :: p1(4) = [10, 20, 30, 40]
#else
  integer, parameter :: n = 3
  integer, parameter :: p1(3) = (/ 10, 20, 30 /)
#endif
  integer, parameter :: p_ido(4) = [(i * 2, i = 1, 4)]
  integer, parameter :: p_fill(3) = 7
  integer, parameter :: p_mat(2, 2) = reshape([1, 2, 3, 4], [2, 2])
  integer, parameter :: k_sz = size(p_mat), k_sh = sum(shape(p_mat))
  integer, parameter :: k_lb = lbound(p1, 1), k_ub = ubound(p1, 1)
  integer, parameter :: k_sum = sum(p1), k_el = p_mat(2, 1)

  integer :: a(0:n-1)
  integer :: b(0:2, -1:1)
  integer, dimension(2:4) :: x
  integer :: c
  dimension :: c(3)
  integer :: d
  dimension d(2, 2)
  dimension imp_dim(2)
  integer :: y(2, 2), z(2, 2), w4(4), w3(3), w2(2), idx_i
  integer :: a7(1, 1, 1, 1, 1, 1, 2)
  logical :: mask2(2, 2)
  real :: r1(3), rsqrt(2)
  character(len=4) :: cs(2), cs_adj(2)

  c = 5
  c(1) = 11
  c(2) = c(1) + 1
  d = reshape([1, 2, 3, 4], [2, 2])
  imp_dim = [100, 200]
  a7 = 0
  a7(1, 1, 1, 1, 1, 1, 2) = 9

  do idx_i = 0, n - 1
    a(idx_i) = (idx_i + 1) * 10
  end do
  b = 0
  b(0, -1) = 5
  b(1:2, 0) = [7, 8]
  b(0:2:2, -1:1:2) = reshape([1, 2, 3, 4], [2, 2])

  x = 9
  x(2:3) = [31, 32]
  x(:) = x(:) + 1

  y = reshape([1, -2, 3, -4], [2, 2])
  z = y + 2
  mask2 = (y > 0)

  r1 = [real :: 1, 2, 3]
  rsqrt = sqrt([4.0, 9.0])

  cs = [character(len=4) :: '  ab', 'cdef']
  cs(1)(2:3) = 'XY'
  cs_adj = adjustl(cs)

  w4 = [(idx_i * 3, idx_i = 1, 4)]
  w3 = a([2, 0, 1]) + c([3, 2, 1]) - c([3, 2, 1])
  w2 = reshape([(a(idx_i), idx_i = lbound(a, 1), 1)], [2])

  print *, k_sz, k_sh, k_lb, k_ub, k_sum, k_el
  print *, (a(idx_i), idx_i = 0, ubound(a, 1))
  print *, c, d(2, 1), imp_dim, a7(1, 1, 1, 1, 1, 1, 2)
  print *, b(:, 0), b(2, 1), x
  print *, w4, w3, w2
  print *, (idx_i, idx_i = 1, 3), idx_i
  print *, size(b), size(b, 2), shape(b), lbound(b), ubound(b), rank(b)
  print *, sum(p_mat), sum(p_mat, dim=1), sum(y, mask=mask2)
  print *, product(p_ido), minval(p_ido), maxval(p_ido)
  print *, any(mask2), all(mask2), count(mask2), p_fill
  print *, dot_product([1, 2, 3], [4, 5, 6])
  print *, matmul(p_mat, p_mat), transpose(p_mat)
  print *, merge([1, 2, 3], [10, 20, 30], [.true., .false., .true.])
  print *, pack(y, mask2), unpack([10, 20], [.true., .false., .true.], 0)
  print *, cshift([1, 2, 3, 4], 1), eoshift([1, 2, 3, 4], 1, boundary=99)
  print *, spread([1, 2], 1, 2)
  print *, abs([-1, 2, -3]), r1, rsqrt
  print *, cs(1), cs(2)(1:3), cs_adj(1), cs_adj(2), z
end program gap_branch_rebuild_arrays
