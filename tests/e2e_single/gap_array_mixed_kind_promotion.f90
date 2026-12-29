! gap_array_mixed_kind_promotion.f90
! E3 + W5-B:
! 1. Fortran F2018 10.1.5.2.1 Table 10.2 numeric promotion:
!    INTEGER(1) + INTEGER(2) -> INTEGER(2) (2 bytes per element, NOT C++ int 4 bytes).
!    Unformatted stream write of (a1 + a2) and (a1 + 1_int16) must write 2 bytes/elem
!    and read back exact INTEGER(2) values.
! 2. Mixed-type array-scalar relational comparison promotes both operands to their
!    Fortran common type (e.g. INTEGER(4) vs REAL(8) -> REAL(8)), never truncating
!    the scalar 2.5_real64 down to INTEGER(4) 2.
program gap_array_mixed_kind_promotion
  use iso_fortran_env, only: int8, int16, int32, int64, real32, real64
  implicit none
  integer(int8)  :: a1(3)
  integer(int16) :: a2(3), r_arr(3), r_scl(3)
  integer(int32) :: iv(3)
  real(real64)   :: rv(3)
  logical        :: m1(3), m2(3), m3(3), m4(3)
  integer        :: u, p_arr, p_scl

  a1 = [1_int8, 2_int8, 3_int8]
  a2 = [10_int16, 20_int16, 30_int16]

  ! E3: unformatted stream write measures exact runtime element byte size of (a1 + a2) and (a1 + 1_int16)
  open(newunit=u, status='scratch', access='stream', form='unformatted')
  write(u) a1 + a2
  inquire(u, pos=p_arr)
  write(u) a1 + 1_int16
  inquire(u, pos=p_scl)
  rewind(u)
  read(u) r_arr
  read(u) r_scl
  close(u)

  ! 3 elements * 2 bytes = 6 bytes -> pos after 1st write = 7, after 2nd write = 13
  write(*, '(A,I0,1X,I0)') 'POS:', p_arr, p_scl
  write(*, '(A,3(1X,I0))') 'R_ARR:', r_arr
  write(*, '(A,3(1X,I0))') 'R_SCL:', r_scl

  if (p_arr /= 7) stop 1
  if (p_scl /= 13) stop 2
  if (any(r_arr /= [11_int16, 22_int16, 33_int16])) stop 3
  if (any(r_scl /= [2_int16, 3_int16, 4_int16])) stop 4

  ! Mixed-type array vs scalar relational comparison (must promote to real64, not truncate 2.5 -> 2)
  iv = [1, 2, 3]
  m1 = (iv < 2.5_real64)
  m2 = (2.5_real64 > iv)
  m3 = (iv == 2.5_real64)
  m4 = (2.5_real64 == iv)

  write(*, '(A,3L2)') 'M1:', m1
  write(*, '(A,3L2)') 'M2:', m2
  write(*, '(A,3L2)') 'M3:', m3
  write(*, '(A,3L2)') 'M4:', m4

  if (.not. (m1(1) .and. m1(2) .and. .not. m1(3))) stop 5
  if (.not. (m2(1) .and. m2(2) .and. .not. m2(3))) stop 6
  if (any(m3)) stop 7
  if (any(m4)) stop 8

  ! Mixed-type array vs array relational comparison
  rv = [1.5_real64, 2.0_real64, 2.5_real64]
  if (.not. all((iv < rv) .eqv. [.true., .false., .false.])) stop 9
  if (.not. all((iv <= rv) .eqv. [.true., .true., .false.])) stop 10
  if (.not. all((iv > rv) .eqv. [.false., .false., .true.])) stop 11

  write(*, '(A)') 'PASS'
end program gap_array_mixed_kind_promotion
