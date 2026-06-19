! Cray Pointer + F90 POINTER mixed usage
! This pattern appears when legacy F77 Cray pointer code
! is partially modernized to F90
module ptr_mix_mod
  implicit none

  ! F90 POINTER and TARGET
  real, pointer :: f90_ptr_arr(:)
  real, target  :: static_data(5) = (/10.0, 20.0, 30.0, 40.0, 50.0/)

contains

  subroutine mix_cray_and_f90()
    ! Cray pointer declarations (DEC extension in F90 code)
    real, target :: arr(5)
    real cpointee(5)
    integer*8 cptr
    integer i
    pointer (cptr, cpointee)

    ! Initialize local array
    arr = (/1.0, 2.0, 3.0, 4.0, 5.0/)

    ! Cray pointer points to F90 TARGET
    cptr = loc(static_data)
    write(6, '(a)') 'Cray ptr -> F90 TARGET:'
    write(6, '(5f6.1)') (cpointee(i), i=1,5)

    ! Modify via Cray pointer, observe via F90 pointer
    f90_ptr_arr => static_data
    cpointee(2) = 99.0
    write(6, '(a)') 'After Cray modification, via F90 ptr:'
    write(6, '(5f6.1)') f90_ptr_arr

    ! F90 pointer points to same array accessed by Cray pointer
    cptr = loc(arr)
    f90_ptr_arr => arr  ! F90 ptr aliases Cray pointee target
    write(6, '(a)') 'F90 ptr -> Cray pointee target:'
    write(6, '(5f6.1)') f90_ptr_arr

    ! Modify via F90 pointer, observe via Cray pointee
    f90_ptr_arr(3) = 77.0
    write(6, '(a)') 'After F90 ptr modification:'
    write(6, '(5f6.1)') (cpointee(i), i=1,5)
    write(6, '(5f6.1)') arr
  end subroutine mix_cray_and_f90

end module ptr_mix_mod

program test_ptr_mix
  use ptr_mix_mod
  implicit none
  call mix_cray_and_f90()
end program test_ptr_mix
