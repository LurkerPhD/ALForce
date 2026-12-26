! Minimal reproduction: DIM-reduction and rank-sensitive transform intrinsics
! applied to lazy elementwise expressions over rank-erased array sections
! (e.g. `sum(a(:, 1:n)**2, dim=1)`, `sum(a(:, 1:n) + 1.0d0, dim=1)`,
! `sum(abs(a(:, 1:n)), dim=2)`, `sum(b(:, 2, 1:n)**2, dim=1)`,
! `transpose(a(:, 1:n)**2)`).
!
! Previously, `_materialize_section_if_needed` only recognized a top-level
! section (`CppSliceRef`), so a lazy `_ew_map` / `_ew_bin` wrapping a
! rank-erased 2D+ section retained `f2c_result_rank_v == dynamic_rank` and
! hit the deleted `f2c::sum(const A&, int)` overload.
program gap_sum_dim_lazy_section_expr
  implicit none
  real(8) :: a(3, 4), b(2, 3, 4), t(2, 3)
  integer :: i, j, k, n

  n = 2
  do j = 1, 4
    do i = 1, 3
      a(i, j) = dble(i - 2 * j)
    end do
  end do
  do k = 1, 4
    do j = 1, 3
      do i = 1, 2
        b(i, j, k) = dble(i + 10 * j - 3 * k)
      end do
    end do
  end do

  print '(2F10.2)', sum(a(:, 1:n)**2, dim=1)
  print '(2F10.2)', sum(a(:, 1:n) + 1.0d0, dim=1)
  print '(3F10.2)', sum(abs(a(:, 1:n)), dim=2)
  print '(2F10.2)', sum(b(:, 2, 1:n)**2, dim=1)
  print '(2F10.2)', maxval(a(:, 1:n)**2, dim=1)
  print '(2L3)', all(a(:, 1:n)**2 > 0.0d0, dim=1)
  t = transpose(a(:, 1:n)**2)
  print '(6F10.2)', t
end program gap_sum_dim_lazy_section_expr
