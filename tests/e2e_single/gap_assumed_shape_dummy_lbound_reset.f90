! gap_assumed_shape_dummy_lbound_reset.f90 — 来源: 035-dftbplus/src/dftbp/dftb/hybridxc.F90 (addCamGradientsMatrix_pauli / pauli2components)
! 生产周期: hybridxc  失败: CRASHED (app/dftb+/hybrid/cluster/As: SIGABRT malloc(): corrupted top size)
! 根因: src/alforce/lowering/bound_proc.py:1265-1298 对无显式下界的假定形状哑元
!       `channels(:,:,:)` 置 has_lower=False，直接按引用绑定调用方描述符，
!       保留了调用方 allocate(tmp(n,n,0:3)) 的下界 0；被调方按 Fortran 默认下界 1
!       写入 channels(:,:,1..4) 时，切片 0 未写、切片 1..3 偏移、切片 4 越界写堆。
!       按 Fortran 2018 §15.5.2.4，无显式下界的假定形状哑元在被调方内各维下界
!       恒为 1，且不得修改调用方实参的上下界。
! Fortran:   PASS (4 配置编译+运行，stderr 为空)
! alforce:   FAIL (运行期越界写/下界与值错误)

module m_pauli_lbound
  implicit none
  integer, parameter :: dp = selected_real_kind(15, 307)
contains
  subroutine fill_channels(channels)
    real(dp), intent(out) :: channels(:,:,:)
    integer :: lb, ub
    lb = lbound(channels, 3)
    ub = ubound(channels, 3)
    if (lb /= 1 .or. ub /= 4) then
      print '(A,2I4)', 'FAIL callee bounds=', lb, ub
    end if
    channels(:,:,1) = 1.0_dp
    channels(:,:,2) = 2.0_dp
    channels(:,:,3) = 3.0_dp
    channels(:,:,4) = 4.0_dp
  end subroutine fill_channels
end module m_pauli_lbound

program gap_assumed_shape_dummy_lbound_reset
  use m_pauli_lbound
  implicit none
  integer, parameter :: n = 4
  real(dp), allocatable :: tmp(:,:,:)
  integer :: k
  logical :: ok

  allocate(tmp(n, n, 0:3), source=0.0_dp)
  call fill_channels(tmp)

  ok = (lbound(tmp, 3) == 0 .and. ubound(tmp, 3) == 3)
  do k = 0, 3
    if (any(abs(tmp(:,:,k) - real(k + 1, dp)) > 1.0e-12_dp)) ok = .false.
  end do

  if (ok) then
    print '(A)', 'PASS'
  else
    print '(A,2I4,4F6.1)', 'FAIL caller=', lbound(tmp, 3), ubound(tmp, 3), &
        & tmp(1,1,0), tmp(1,1,1), tmp(1,1,2), tmp(1,1,3)
    stop 1
  end if
  deallocate(tmp)
end program gap_assumed_shape_dummy_lbound_reset
