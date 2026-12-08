! gap_cond_kind_component_section_descriptor_variant.F90
! Discriminating variant for gap_cond_kind_component_section_descriptor.
! Exercises three axes that proxy fixes fail on:
!   1. Whole fixed-size component (MemberAccess, not MemberArrayRef) passed to
!      assumed-shape dummy argument fill_2d(b(:,:)).
!   2. Inherited component on an extended derived type passed as a section
!      hch%bcoef(:, 1) to fill_1d(b(:)) (fails if ancestor member lookup drops
!      guarded types).
!   3. Array constructor [hb%bcoef(1, 1), hb%bcoef(2, 1)] summed and checked to
!      1.0e-14_wp tolerance (fails under a runtime/from_strides-only proxy fix
!      because ArrayConstructor truncates to f2c_r4 when MemberArrayRef loses
!      its guarded_type).

module gap_ck_var_kinds_m
  use, intrinsic :: iso_fortran_env
  implicit none
#ifdef REAL32
  integer, parameter :: wp = real32
#elif REAL64
  integer, parameter :: wp = real64
#else
  integer, parameter :: wp = real64
#endif
end module gap_ck_var_kinds_m

module gap_ck_var_sub_m
  use gap_ck_var_kinds_m
  implicit none

  type :: holder_base
    real(wp), allocatable :: bcoef(:,:)
    real(wp) :: fixed(2, 2) = 0.0_wp
  end type holder_base

  type, extends(holder_base) :: holder_child
  end type holder_child

contains

  subroutine fill_1d(b)
    real(wp), intent(inout) :: b(:)
    b(1) = 1.0_wp + 1.0e-12_wp
    b(2) = 2.0_wp + 2.0e-12_wp
  end subroutine fill_1d

  subroutine fill_2d(b)
    real(wp), intent(inout) :: b(:,:)
    b(1, 1) = 3.0_wp + 3.0e-12_wp
    b(2, 1) = 4.0_wp + 4.0e-12_wp
  end subroutine fill_2d

end module gap_ck_var_sub_m

program gap_cond_kind_component_section_descriptor_variant
  use gap_ck_var_kinds_m
  use gap_ck_var_sub_m
  implicit none
  type(holder_base) :: hb
  type(holder_child) :: hch
  real(wp) :: s
  logical :: ok1, ok2, ok3

  allocate(hb%bcoef(2, 1))
  hb%bcoef = 0.0_wp
  call fill_1d(hb%bcoef(:, 1))
  call fill_2d(hb%fixed)

  allocate(hch%bcoef(2, 1))
  hch%bcoef = 0.0_wp
  call fill_1d(hch%bcoef(:, 1))

  s = sum([hb%bcoef(1, 1), hb%bcoef(2, 1)])

  ok1 = abs(hb%fixed(1, 1) - (3.0_wp + 3.0e-12_wp)) < 1.0e-14_wp .and. &
        abs(hb%fixed(2, 1) - (4.0_wp + 4.0e-12_wp)) < 1.0e-14_wp
  ok2 = abs(hch%bcoef(1, 1) - (1.0_wp + 1.0e-12_wp)) < 1.0e-14_wp .and. &
        abs(hch%bcoef(2, 1) - (2.0_wp + 2.0e-12_wp)) < 1.0e-14_wp
  ok3 = abs(s - (3.0_wp + 3.0e-12_wp)) < 1.0e-14_wp

  if (ok1 .and. ok2 .and. ok3) then
    print *, 'PASS'
  else
    print *, 'FAIL', ok1, ok2, ok3, s
    stop 1
  end if
end program gap_cond_kind_component_section_descriptor_variant
