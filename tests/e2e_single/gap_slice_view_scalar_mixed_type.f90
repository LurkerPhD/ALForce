! gap_slice_view_scalar_mixed_type.f90
! Provenance: benchmark/032-openfast/openfast/modules/inflowwind/src/InflowWind_IO.f90
!             (Bladed_ReadGrids, line 2324:
!              G3D%Vel(IC, :, :, IT) = real(FF_Offset(IC) + FF_Scale(IC)*raw_ff(IC, CFirst:CLast:CStep, :), SiKi))
! Failure:    RUNTIME DIFF — fortran_descriptor.h slice_view<R> (R >= 2) scalar
!             binary operators (+, -, *, /) cast the scalar operand S to the
!             slice's element type T via static_cast<T>(s) instead of promoting
!             to std::common_type_t<T, S> (F2018 10.1.5.2.1). A real(8) scalar
!             like 0.02d0 multiplied by a rank-2 slice of an allocatable
!             integer(2) array is truncated to int16_t(0), zeroing out all
!             turbulence fluctuations.
! Fortran:    PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce:    FAIL (runtime wrong answer / diff)
program gap_slice_view_scalar_mixed_type
  use iso_fortran_env, only: int16, real32, real64
  implicit none

  integer(int16), allocatable :: raw(:, :, :)
  real(real32), allocatable :: vel(:, :, :, :)
  real(real64) :: ff_scale(2), ff_offset(2)
  real(real64) :: res(2, 2)
  integer :: ic, cfirst, clast, cstep

  allocate(raw(2, 2, 2))
  allocate(vel(2, 2, 2, 1))

  raw(1, 1, 1) = 100_int16
  raw(1, 2, 1) = -50_int16
  raw(1, 1, 2) = 200_int16
  raw(1, 2, 2) = -150_int16

  raw(2, 1, 1) = 300_int16
  raw(2, 2, 1) = -250_int16
  raw(2, 1, 2) = 400_int16
  raw(2, 2, 2) = -350_int16

  ff_scale  = [0.02_real64, -0.02_real64]
  ff_offset = [12.0_real64,  0.0_real64]

  ! Exact Bladed_ReadGrids pattern: real(8) scalar * rank-2 slice_view of integer(2)
  cfirst = 1
  clast  = 2
  cstep  = 1
  do ic = 1, 2
    vel(ic, :, :, 1) = real(ff_offset(ic) + ff_scale(ic) * raw(ic, cfirst:clast:cstep, :), real32)
  end do

  write(*, '(A,4F8.2)') 'VEL1:', vel(1, 1, 1, 1), vel(1, 2, 1, 1), vel(1, 1, 2, 1), vel(1, 2, 2, 1)
  write(*, '(A,4F8.2)') 'VEL2:', vel(2, 1, 1, 1), vel(2, 2, 1, 1), vel(2, 1, 2, 1), vel(2, 2, 2, 1)

  ! Reverse-stride section (CWise = .true. path)
  cfirst = 2
  clast  = 1
  cstep  = -1
  vel(1, :, :, 1) = real(ff_offset(1) + ff_scale(1) * raw(1, cfirst:clast:cstep, :), real32)
  write(*, '(A,4F8.2)') 'VEL1_REV:', vel(1, 1, 1, 1), vel(1, 2, 1, 1), vel(1, 1, 2, 1), vel(1, 2, 2, 1)

  ! Other scalar-slice_view mixed-type operators (a*s, s+a, a+s, a-s, a/s)
  res = raw(1, :, :) * 0.25_real64
  write(*, '(A,4F8.2)') 'MUL_R:', res(1, 1), res(2, 1), res(1, 2), res(2, 2)

  res = 0.5_real64 + raw(1, :, :)
  write(*, '(A,4F8.2)') 'ADD_L:', res(1, 1), res(2, 1), res(1, 2), res(2, 2)

  res = raw(1, :, :) + 0.5_real64
  write(*, '(A,4F8.2)') 'ADD_R:', res(1, 1), res(2, 1), res(1, 2), res(2, 2)

  res = raw(1, :, :) - 0.5_real64
  write(*, '(A,4F8.2)') 'SUB_R:', res(1, 1), res(2, 1), res(1, 2), res(2, 2)

  res = raw(1, :, :) / 2.5_real64
  write(*, '(A,4F8.2)') 'DIV_R:', res(1, 1), res(2, 1), res(1, 2), res(2, 2)

  deallocate(raw, vel)
end program gap_slice_view_scalar_mixed_type
