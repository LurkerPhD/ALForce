! Fortran 90 POINTER and TARGET
module ptr_mod
  implicit none
contains

  subroutine pointer_swap(p1, p2)
    real, pointer :: p1, p2
    real, pointer :: tmp
    tmp => p1
    p1 => p2
    p2 => tmp
  end subroutine pointer_swap

end module ptr_mod

program test_pointer
  use ptr_mod
  implicit none

  ! TARGET variables (can be pointed to)
  real, target :: a = 1.0, b = 2.0, c = 3.0
  real, target :: arr(5) = (/10.0, 20.0, 30.0, 40.0, 50.0/)

  ! POINTER variables
  real, pointer :: p, q
  real, pointer :: parr(:)

  ! Pointer assignment
  p => a
  write(6, '(f5.1)') p

  ! Changing target changes what pointer sees
  a = 99.0
  write(6, '(f5.1)') p

  ! Nullify pointer
  nullify(p)

  ! ASSOCIATED intrinsic
  p => b
  write(6, '(l1)') associated(p)
  write(6, '(l1)') associated(p, b)
  write(6, '(l1)') associated(p, c)

  ! Swap pointers
  p => a
  q => b
  call pointer_swap(p, q)
  write(6, '(2f5.1)') p, q

  ! Pointer to array
  parr => arr(2:4)
  write(6, '(3f5.1)') parr

  ! NULLIFY and test
  nullify(parr)
  write(6, '(l1)') associated(parr)
end program test_pointer
