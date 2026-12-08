! gap_spacing_intrinsic_variant.f90
! Discriminating variant test for SPACING(X) (F2018 16.9.180):
!   1. Near-TINY normal and subnormal values clamp to TINY(X)
!   2. Signed negative zero (-0.0) returns TINY(X)
!   3. Large boundary (HUGE(X))
!   4. PARAMETER scalar, array-bound, and array constant expressions
!   5. Keyword argument SPACING(X=...)
!   6. COMMON block variables (common_ref<T> overload resolution)

program gap_spacing_intrinsic_variant
  implicit none
  integer, parameter :: sp = kind(1.0)
  integer, parameter :: dp = kind(1.0d0)

  ! Compile-time PARAMETER expressions (scalar, array bound, array constructor)
  real(sp), parameter :: p_sp = spacing(3.0_sp)
  real(dp), parameter :: p_dp0 = spacing(0.0_dp)
  real(dp), parameter :: p_dp_small = spacing(tiny(1.0_dp))
  integer, parameter :: n_const = int(spacing(8388608.0_sp))
  real(dp), parameter :: p_arr(3) = spacing([1.0_dp, 2.0_dp, -4.0_dp])

  real(sp) :: c_sp
  real(dp) :: c_dp
  common /spblk/ c_sp, c_dp

  real(sp) :: s_tiny, s_sub, s_near, s_nz, s_huge
  real(dp) :: d_tiny, d_sub, d_near, d_nz, d_huge, dx
  real(dp) :: sized(n_const)
  integer :: nbad

  nbad = 0

  ! 1. Near-TINY normal and subnormal clamping
  s_tiny = tiny(1.0_sp)
  s_sub = s_tiny / 2.0_sp
  s_near = 2.0_sp**(-103)
  if (spacing(s_tiny) /= s_tiny) nbad = nbad + 1
  if (spacing(s_sub) /= s_tiny) nbad = nbad + 1
  if (spacing(2.0_sp**(-120)) /= s_tiny) nbad = nbad + 1
  if (spacing(s_near) /= s_tiny) nbad = nbad + 1
  if (spacing(2.0_sp**(-102)) /= 2.0_sp * s_tiny) nbad = nbad + 1

  d_tiny = tiny(1.0_dp)
  d_sub = d_tiny / 2.0_dp
  d_near = 2.0_dp**(-970)
  if (spacing(d_tiny) /= d_tiny) nbad = nbad + 1
  if (spacing(d_sub) /= d_tiny) nbad = nbad + 1
  if (spacing(2.0_dp**(-1010)) /= d_tiny) nbad = nbad + 1
  if (spacing(d_near) /= d_tiny) nbad = nbad + 1
  if (spacing(2.0_dp**(-969)) /= 2.0_dp * d_tiny) nbad = nbad + 1

  ! 2. Negative zero
  s_nz = -0.0_sp
  d_nz = -0.0_dp
  if (spacing(s_nz) /= s_tiny) nbad = nbad + 1
  if (spacing(d_nz) /= d_tiny) nbad = nbad + 1

  ! 3. HUGE boundary
  s_huge = huge(1.0_sp)
  d_huge = huge(1.0_dp)
  if (spacing(s_huge) /= 2.0_sp**104) nbad = nbad + 1
  if (spacing(d_huge) /= 2.0_dp**971) nbad = nbad + 1

  ! 4. PARAMETER constant expressions
  if (p_sp /= 2.0_sp * epsilon(1.0_sp)) nbad = nbad + 1
  if (p_dp0 /= d_tiny) nbad = nbad + 1
  if (p_dp_small /= d_tiny) nbad = nbad + 1
  if (size(sized) /= 1) nbad = nbad + 1
  if (p_arr(1) /= epsilon(1.0_dp) .or. &
      p_arr(2) /= 2.0_dp * epsilon(1.0_dp) .or. &
      p_arr(3) /= 4.0_dp * epsilon(1.0_dp)) nbad = nbad + 1

  ! 5. Keyword argument
  dx = 3.0_dp
  if (spacing(x=dx) /= 2.0_dp * epsilon(1.0_dp)) nbad = nbad + 1

  ! 6. COMMON block variables (common_ref<T>)
  c_sp = 3.0_sp
  c_dp = -0.5_dp
  if (spacing(c_sp) /= 2.0_sp * epsilon(1.0_sp)) nbad = nbad + 1
  if (spacing(c_dp) /= 0.5_dp * epsilon(1.0_dp)) nbad = nbad + 1

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
    stop 1
  end if
end program gap_spacing_intrinsic_variant
