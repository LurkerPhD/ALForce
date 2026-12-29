! test_m3_array_matrix.f90
! W2-M3 / W5-B end-to-end Fortran array mixed-ops & numeric promotion matrix.
! Covers E3 (int8 + int16 -> kind 2 value & byte width), real32 + int64 -> real32,
! complex(4) + real(8) -> complex(8) double precision, allocatable/slice_view,
! derived-type part_ref_view, pointer arrays, mixed relational comparisons,
! and mixed logical operations across all 4 compiler/width configs.
program test_m3_array_matrix
  use iso_fortran_env, only: int8, int16, int32, int64, real32, real64
  implicit none

  type :: item_t
    integer(int8) :: k1
    logical :: ok
  end type

  integer(int8),  allocatable :: da1(:, :)
  integer(int16), allocatable :: da2(:, :)
  integer(int16) :: rd2(2, 2)
  integer(int8),  target :: t1(3)
  integer(int16), target :: t2(3)
  integer(int8),  pointer :: p1(:)
  integer(int16), pointer :: p2(:)
  real(real32) :: r4(3), res_r4(3)
  integer(int64) :: i8(3)
  complex(real32) :: c8(2)
  complex(real64) :: c16(2)
  real(real64) :: tiny_d
  type(item_t) :: items(3)
  logical, allocatable :: la(:, :)
  integer :: u, pos1, pos2

  ! 1. E3 on allocatable 2D arrays & rank-2 slices (both value and kind=2 byte width)
  allocate(da1(2, 2), da2(2, 2))
  da1 = reshape([1_int8, 2_int8, 3_int8, 4_int8], [2, 2])
  da2 = reshape([10_int16, 20_int16, 30_int16, 40_int16], [2, 2])

  open(newunit=u, status='scratch', access='stream', form='unformatted')
  write(u) da1(:, :) + da2(:, :)
  inquire(u, pos=pos1)
  write(u) da1(:, :) + 1_int16
  inquire(u, pos=pos2)
  rewind(u)
  read(u) rd2
  if (pos1 /= 9) stop 1      ! 4 elements * 2 bytes = 8 -> pos = 9
  if (pos2 /= 17) stop 2     ! +8 -> pos = 17
  if (any(rd2 /= reshape([11_int16, 22_int16, 33_int16, 44_int16], [2, 2]))) stop 3
  read(u) rd2
  if (any(rd2 /= reshape([2_int16, 3_int16, 4_int16, 5_int16], [2, 2]))) stop 4
  close(u)

  ! 2. Pointer arrays mixed int8 + int16
  t1 = [1_int8, 2_int8, 3_int8]
  t2 = [100_int16, 200_int16, 300_int16]
  p1 => t1
  p2 => t2
  if (any((p1 + p2) /= [101_int16, 202_int16, 303_int16])) stop 5
  if (any((p1 + 5_int16) /= [6_int16, 7_int16, 8_int16])) stop 6

  ! 3. real32 + int64 -> real32 (value & byte width = 4)
  r4 = [1.5_real32, 2.5_real32, 3.5_real32]
  i8 = [10_int64, 20_int64, 30_int64]
  open(newunit=u, status='scratch', access='stream', form='unformatted')
  write(u) r4 + i8
  inquire(u, pos=pos1)
  rewind(u)
  read(u) res_r4
  close(u)
  if (pos1 /= 13) stop 7     ! 3 elements * 4 bytes = 12 -> pos = 13
  if (any(abs(res_r4 - [11.5_real32, 22.5_real32, 33.5_real32]) > 1.0e-5_real32)) stop 8

  ! 4. complex(4) + real(8) -> complex(8) preserves full double precision
  c8 = [(1.0_real32, 2.0_real32), (3.0_real32, -4.0_real32)]
  tiny_d = 1.0e-12_real64
  c16 = c8 + tiny_d
  if (abs(real(c16(1), real64) - (1.0_real64 + tiny_d)) > 1.0e-15_real64) stop 9
  if (abs(aimag(c16(2)) - (-4.0_real64)) > 1.0e-15_real64) stop 10

  ! 5. part_ref_view arithmetic, comparison, and logical ops
  items(1) = item_t(1_int8, .true.)
  items(2) = item_t(2_int8, .false.)
  items(3) = item_t(3_int8, .true.)
  if (any((items%k1 + 1_int16) /= [2_int16, 3_int16, 4_int16])) stop 11
  if (.not. all((items%k1 < 2.5_real64) .eqv. [.true., .true., .false.])) stop 12
  if (.not. all((.not. items%ok) .eqv. [.false., .true., .false.])) stop 13
  if (.not. all((items%ok .and. .true.) .eqv. [.true., .false., .true.])) stop 14

  ! 6. Allocatable logical 2D slice_view logical ops
  allocate(la(2, 2))
  la = reshape([.true., .false., .false., .true.], [2, 2])
  if (.not. all((.not. la(:, :)) .eqv. reshape([.false., .true., .true., .false.], [2, 2]))) stop 15
  if (.not. all((la(:, :) .or. .false.) .eqv. la)) stop 16
  if (.not. all((.true. .and. la(:, :)) .eqv. la)) stop 17

  deallocate(da1, da2, la)
  write(*, '(A)') 'M3_ARRAY_PASS'
end program test_m3_array_matrix
