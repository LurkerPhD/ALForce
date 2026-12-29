! Derived-type explicit-shape array components with >4096 elements and a scalar
! default initializer (e.g. `REAL(R8Ki), DIMENSION(1:100,1:200) :: Props = 0.0_R8Ki`
! in OpenFAST `SoilDyn_Types.f90`, `REDWINdllType` and `REDWINdllStates`).
!
! In `src/alforce/lowering/bound_unit.py`, scalar broadcast into a
! `CppInitializerList` is capped at `dim_cnt <= 4096`, leaving `init_expr` as
! the bare scalar `0.0` for larger arrays. In `src/alforce/cpp_ir/_emit_header.py`,
! `_member_init_fits_inline_storage` then returns False, falling back from inline
! `f2c::array<T, N, f2c::ext<...>, f2c::own>` to dynamic `f2c::array<T, N>` with
! `= 0.0;`, which breaks inline struct layout and fails C++ compilation:
!   error: could not convert '0.0' from 'double' to 'f2c::array<double, 2>'
module gap_dt_large_arr_init_mod
  implicit none
  integer, parameter :: dp = selected_real_kind(15, 307)

  type, public :: large_state_t
    real(dp), dimension(1:100, 1:200) :: props = 0.0_dp
    real(dp), dimension(1:64, 1:80)   :: bias  = 2.5_dp
    real(dp), dimension(1:12, 1:100)  :: stvar = 0.0_dp
  end type large_state_t

contains

  subroutine reset_state(s)
    type(large_state_t), intent(out) :: s
    ! Default initialization of INTENT(OUT) dummy resets all components.
    s%stvar(1, 1) = 1.0_dp
  end subroutine reset_state

end module gap_dt_large_arr_init_mod

program gap_derived_large_array_scalar_default_init
  use gap_dt_large_arr_init_mod
  implicit none

  type(large_state_t) :: obj
  real(dp) :: s_props0, s_bias0, s_stvar0
  real(dp) :: s_props1, s_bias1
  real(dp) :: s_props2, s_bias2, s_stvar2
  logical :: ok

  s_props0 = sum(obj%props)
  s_bias0  = sum(obj%bias)
  s_stvar0 = sum(obj%stvar)

  ok = (size(obj%props, 1) == 100) .and. (size(obj%props, 2) == 200) .and. &
       (size(obj%bias, 1) == 64)   .and. (size(obj%bias, 2) == 80)   .and. &
       (abs(obj%props(1, 1)) < 1.0e-12_dp) .and. &
       (abs(obj%props(100, 200)) < 1.0e-12_dp) .and. &
       (abs(s_props0) < 1.0e-12_dp) .and. &
       (abs(obj%bias(1, 1) - 2.5_dp) < 1.0e-12_dp) .and. &
       (abs(obj%bias(64, 80) - 2.5_dp) < 1.0e-12_dp) .and. &
       (abs(s_bias0 - 12800.0_dp) < 1.0e-9_dp) .and. &
       (abs(s_stvar0) < 1.0e-12_dp)

  obj%props(1, 1) = 3.5_dp
  obj%props(100, 200) = -1.5_dp
  obj%bias(64, 80) = 7.5_dp
  s_props1 = sum(obj%props)
  s_bias1  = sum(obj%bias)

  ok = ok .and. (abs(s_props1 - 2.0_dp) < 1.0e-12_dp) .and. &
       (abs(s_bias1 - 12805.0_dp) < 1.0e-9_dp)

  call reset_state(obj)
  s_props2 = sum(obj%props)
  s_bias2  = sum(obj%bias)
  s_stvar2 = sum(obj%stvar)

  ok = ok .and. (abs(s_props2) < 1.0e-12_dp) .and. &
       (abs(s_bias2 - 12800.0_dp) < 1.0e-9_dp) .and. &
       (abs(s_stvar2 - 1.0_dp) < 1.0e-12_dp)

  print '(F6.1,1X,F8.1,1X,F6.1,1X,F8.1,1X,F6.1,1X,F8.1,1X,F5.1)', &
      s_props0, s_bias0, s_props1, s_bias1, s_props2, s_bias2, s_stvar2
  if (ok) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_derived_large_array_scalar_default_init
