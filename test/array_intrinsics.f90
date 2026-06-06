! Array intrinsic functions
program test_array_intrinsics
  implicit none
  real :: a(5)
  integer :: idx(1)

  a = (/3.0, 1.0, 4.0, 1.0, 5.0/)

  ! SUM
  write(6, '(f6.1)') sum(a)

  ! PRODUCT
  write(6, '(f6.1)') product(a)

  ! MAXVAL / MINVAL
  write(6, '(f6.1)') maxval(a)
  write(6, '(f6.1)') minval(a)

  ! MAXLOC / MINLOC (returns index)
  idx = maxloc(a)
  write(6, '(i3)') idx(1)
  idx = minloc(a)
  write(6, '(i3)') idx(1)

  ! SIZE
  write(6, '(i3)') size(a)

  ! DOT_PRODUCT
  real :: v1(3), v2(3)
  v1 = (/1.0, 2.0, 3.0/)
  v2 = (/4.0, 5.0, 6.0/)
  write(6, '(f6.1)') dot_product(v1, v2)

  ! MATMUL (matrix multiply)
  real :: m1(2,3), m2(3,2), mr(2,2)
  m1(1,:) = (/1.0, 2.0, 3.0/)
  m1(2,:) = (/4.0, 5.0, 6.0/)
  m2(:,1) = (/1.0, 0.0, 0.0/)
  m2(:,2) = (/0.0, 1.0, 0.0/)
  mr = matmul(m1, m2)
  write(6, '(2f6.1)') mr(1,:)
  write(6, '(2f6.1)') mr(2,:)

  ! TRANSPOSE
  real :: mt(3,2)
  mt = transpose(m1)
  write(6, '(3f6.1)') mt(1,:)
  write(6, '(3f6.1)') mt(2,:)

  ! ANY / ALL
  logical :: mask(5)
  mask = a > 2.0
  write(6, '(l1)') any(mask)
  write(6, '(l1)') all(mask)

  ! COUNT
  write(6, '(i3)') count(mask)

  ! CSHIFT / EOSHIFT
  integer :: arr(5)
  arr = (/1, 2, 3, 4, 5/)
  write(6, '(5i3)') cshift(arr, 2)
  write(6, '(5i3)') eoshift(arr, 2)

  ! PACK / UNPACK
  write(6, '(3i3)') pack(arr, arr > 2)
  write(6, '(5i3)') unpack(pack(arr, arr > 2), arr < 3, 0)
end program test_array_intrinsics
