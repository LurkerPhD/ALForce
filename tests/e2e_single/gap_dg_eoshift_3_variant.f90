! Discriminating variant test for gap_dg_eoshift_3:
! Verifies f2c::abi_call forwards VALUE parameters (integer, real, derived type)
! by value alongside void*-passed assumed-shape arrays and CHARACTER(LEN=*)
! arguments carrying hidden trailing lengths.
module eoshift_val_abi_m
  implicit none
  type :: pair_t
     integer :: a
     real :: b
  end type pair_t
contains
  subroutine shift_scale_tag(arr, shift, scale, tag)
    real, dimension(:,:), intent(inout) :: arr
    integer, value :: shift
    real, value :: scale
    character(len=*), intent(inout) :: tag
    arr = eoshift(arr, shift=shift, boundary=scale, dim=2) * scale
    shift = shift + 99
    scale = scale + 99.0
    if (len(tag) >= 4) then
       tag(1:4) = 'DONE'
    end if
  end subroutine shift_scale_tag

  subroutine apply_pair_value(arr, p, label)
    integer, dimension(:), intent(inout) :: arr
    type(pair_t), value :: p
    character(len=*), intent(in) :: label
    arr = eoshift(arr, shift=1, boundary=p%a + int(p%b) + len(label))
    p%a = -999
    p%b = -999.0
  end subroutine apply_pair_value
end module eoshift_val_abi_m

program main
  use eoshift_val_abi_m
  implicit none
  real :: mat(2, 3)
  integer :: vec(4)
  integer :: s
  real :: sc
  character(len=6) :: tag
  type(pair_t) :: pt

  mat = reshape([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], [2, 3])
  s = 1
  sc = 2.0
  tag = 'INIT__'
  call shift_scale_tag(mat, s, sc, tag)

  if (s /= 1) STOP 1
  if (abs(sc - 2.0) > 1.0e-6) STOP 2
  if (tag /= 'DONE__') STOP 3
  if (any(abs(mat - reshape([6.0, 8.0, 10.0, 12.0, 4.0, 4.0], [2, 3])) > 1.0e-5)) STOP 4

  vec = [10, 20, 30, 40]
  pt = pair_t(5, 3.0)
  call apply_pair_value(vec, pt, 'XYZ')

  if (pt%a /= 5 .or. abs(pt%b - 3.0) > 1.0e-6) STOP 5
  if (any(vec /= [20, 30, 40, 11])) STOP 6

  print '(A,1X,I2,1X,F4.1,1X,A)', 'OK', s, sc, tag
  print '(4I4)', vec
end program main
