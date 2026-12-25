! gap_matmul_section_scalar_expr.f90 — 来源: 035-dftbplus/src/dftbp/dftb/hybridxc.F90 (addCamHamiltonianNeighbour_kpts_mic / _ct)
! 生产周期: hybridxc  失败: DIFF (app/dftb+/hybrid/periodic/GaAs-kpts-neigh-mic: orbital_charges / mermin_energy / dipole_moments / scaled_dipole 失配)
! 根因: src/alforce/lowering/bound_array.py:1580-1609 (_materialize_rank_sensitive_arg)
!       仅对裸切片节点补 `.to_arr_ranked<rk>()`，未覆盖 `section * scalar` 这类二元表达式；
!       生成 `f2c::matmul(a, b(1:n,1:n) * s)` 时右操作数是 `_ew_bin<_ew_sec<double,2>, _ew_scl<double>, 2>`，
!       命中 src/alforce/runtime/array_intrinsics_v2.h:2842 兜底重载并调用 `.to_arr()`
!       展平为 rank-1 `arr<double,1>`，静默分派到 `_matmul_mv`（矩阵乘向量），
!       仅写出第 1 列而第 2..n 列保持原值。
! Fortran:   PASS (4 配置编译+运行，stderr 为空)
! alforce:   FAIL (运行期数值错误)

module m_mm_sec_scl
  implicit none
  integer, parameter :: dp = selected_real_kind(15, 307)
contains
  subroutine run_mm(a, b_full, n, s, out_mat)
    real(dp), intent(in) :: a(:,:)
    real(dp), intent(in) :: b_full(:,:)
    integer, intent(in) :: n
    real(dp), intent(in) :: s
    real(dp), intent(out) :: out_mat(:,:)
    real(dp) :: b(size(b_full, 1), size(b_full, 2))
    real(dp) :: res(size(a, 1), size(b_full, 2))

    b = b_full
    res = 0.0_dp
    res(1:n, 1:n) = matmul(a, b(1:n, 1:n) * s)
    out_mat(1:n, 1:n) = res(1:n, 1:n)
  end subroutine run_mm
end module m_mm_sec_scl

program gap_matmul_section_scalar_expr
  use m_mm_sec_scl
  implicit none
  integer, parameter :: m = 4, n = 3
  real(dp), allocatable :: a(:,:), b(:,:), out_mat(:,:)
  real(dp) :: expected(n, n), err
  real(dp), parameter :: s = 0.25_dp
  integer :: i, j

  allocate(a(n, n), b(m, m), out_mat(n, n))
  b = 0.0_dp
  do j = 1, n
    do i = 1, n
      a(i, j) = real(i + 2 * j, dp) * 0.5_dp
      b(i, j) = real(3 * i - j + 1, dp) * 0.25_dp
    end do
  end do

  expected = 0.0_dp
  do j = 1, n
    do i = 1, n
      expected(i, j) = sum(a(i, 1:n) * (b(1:n, j) * s))
    end do
  end do

  out_mat = 0.0_dp
  call run_mm(a, b, n, s, out_mat)

  err = maxval(abs(out_mat - expected))
  if (err > 1.0e-12_dp) then
    print '(A,ES12.4)', 'FAIL err=', err
    do i = 1, n
      print '(3F14.8)', out_mat(i, 1:n)
    end do
    stop 1
  end if
  print '(A)', 'PASS'
  deallocate(a, b, out_mat)
end program gap_matmul_section_scalar_expr
