! gap_logical1_farrs_view_not.f90 — 来源: 024-nceplibs-w3emc/nceplibs-w3emc/tests/test_putgb.F90
! 生产周期: baseline (test_putgb)  失败: BUILD_FAIL
! 根因: explicit-shape logical*1 dummy argument lowers to f2c::farrs_view<signed char, N, 1>;
!       operator! has no overload for farrs_view, and array_v2.h's operator!(const arr<T, N>&)
!       is gated on is_f2c_logical<T> which excludes f2c_l1 (int8_t / signed char).
! Fortran:   通过 (编译并运行)
! alforce:   失败 (BUILD_FAIL: no match for 'operator!' on farrs_view<signed char, 6, 1>)
program gap_logical1_farrs_view_not
  implicit none

  integer, parameter :: kf = 6

  call check_case((/ .true._1, .true._1, .true._1, .true._1, .true._1, .true._1 /), .false., 1)
  call check_case((/ .true._1, .false._1, .true._1, .false._1, .true._1, .true._1 /), .true., 2)
  call check_case((/ .false._1, .false._1, .false._1, .false._1, .false._1, .false._1 /), .true., 3)

  print *, 'PASS'

contains

  subroutine check_case(lb_in, expected, id)
    logical*1, intent(in) :: lb_in(kf)
    logical, intent(in) :: expected
    integer, intent(in) :: id
    logical :: got

    got = any(.not. lb_in)
    if (got .neqv. expected) then
      print *, 'FAIL case=', id, 'got=', got, 'expected=', expected
      stop 10
    end if
  end subroutine check_case

end program gap_logical1_farrs_view_not
