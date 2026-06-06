! KIND parameter for type selection
program test_kind
  implicit none

  ! KIND values (implementation-dependent but these are common)
  integer, parameter :: sp = kind(1.0)       ! single precision
  integer, parameter :: dp = kind(1.0d0)     ! double precision
  integer, parameter :: i4 = kind(1)         ! default integer
  integer, parameter :: i8 = selected_int_kind(12)  ! at least 12 digits

  ! Using KIND in declarations
  real(kind=sp) :: x
  real(kind=dp) :: y, z
  integer(kind=i4) :: n
  integer(kind=i8) :: big_n
  complex(kind=sp) :: c1
  complex(kind=dp) :: c2

  ! KIND with character
  integer, parameter :: ck = kind('a')
  character(kind=ck, len=10) :: str

  x = 1.0_sp
  y = 2.0_dp
  z = 3.14159265358979_dp
  n = 42_i4
  big_n = 10000000000_i8
  c1 = (1.0_sp, 2.0_sp)
  c2 = (1.0_dp, 2.0_dp)
  str = 'hello'

  write(6, '(f8.5)') x
  write(6, '(f12.8)') z
  write(6, '(i3, i12)') n, big_n
  write(6, '(2f5.1)') c1
  write(6, '(a)') str
end program test_kind
