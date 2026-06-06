! FORALL construct
program test_forall
  implicit none
  integer :: i, j
  real :: a(5), b(5)
  real :: mat(3, 3)

  ! Simple FORALL
  forall(i=1:5) a(i) = real(i * i)
  write(6, '(5f6.1)') a

  ! FORALL with multiple indices
  forall(i=1:3, j=1:3) mat(i,j) = real(i + j)
  do j=1,3
    write(6, '(3f6.1)') (mat(i,j), i=1,3)
  enddo

  ! FORALL with mask
  a = 0.0
  forall(i=1:5, a(i) == 0.0) a(i) = real(i * 10)
  write(6, '(5f6.1)') a

  ! FORALL with stride
  b = 0.0
  forall(i=1:9:2) b(i) = real(i)  ! stride 2
  write(6, '(5f6.1)') b(1:9:2)

  ! FORALL block (multiple statements)
  forall(i=1:5)
    a(i) = real(i)
    b(i) = real(i) * 2.0
  end forall
  write(6, '(5f6.1)') a
  write(6, '(5f6.1)') b

  ! FORALL with computed index
  integer :: idx(4)
  idx = (/4, 3, 2, 1/)
  forall(i=1:4) a(idx(i)) = real(i * 100)
  write(6, '(5f6.1)') a
end program test_forall
