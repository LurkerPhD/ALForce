! gap_param_contains_dummy_extent — converted unit. 外层 routine 与内部过程
! 都 USE PARAMETER meldts；内部过程数组假参 CHK_ELDT_BIT(0:MELDTS-1) 的 shape
! 在 alforce 生成的 C++ 里引用裸名 meldts → BUILD_FAIL。
!
! Source: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90 (SUBROUTINE LINK0 +
!         CONTAINS SUBROUTINE ELDT_PROC_FOR_RESTART)
subroutine gap_param_outer
  use gap_param_ext_mod, only : meldts
  implicit none
  integer :: chk_eldt_bit(0:meldts-1)
  chk_eldt_bit = 0
  chk_eldt_bit(0) = 1
  chk_eldt_bit(meldts-1) = 2
  call gap_param_inner(chk_eldt_bit)
  if (chk_eldt_bit(0) == 1 .and. chk_eldt_bit(meldts-1) == 2) then
    write(6,'(a)') 'PASS'
  else
    write(6,'(a)') 'FAIL'
  endif
contains
  subroutine gap_param_inner(chk_eldt_bit)
    use gap_param_ext_mod, only : meldts
    implicit none
    integer, intent(in) :: chk_eldt_bit(0:meldts-1)
    integer :: i
    do i = 0, meldts-1
      if (chk_eldt_bit(i) < 0 .or. chk_eldt_bit(i) > 2) then
        write(6,'(a)') 'BAD'
      endif
    enddo
  end subroutine gap_param_inner
end subroutine gap_param_outer
