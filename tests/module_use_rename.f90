! USE with rename
module rename_mod
  implicit none
  integer, parameter :: long_variable_name = 100
  real :: long_data_name = 3.14
contains
  subroutine long_subroutine_name(x)
    real, intent(inout) :: x
    x = x * 2.0
  end subroutine long_subroutine_name
end module rename_mod

program test_use_rename
  use rename_mod, only: n => long_variable_name, &
                        val => long_data_name, &
                        process => long_subroutine_name
  real :: v

  write(6, '(i4)') n
  write(6, '(f5.2)') val

  v = 5.0
  call process(v)
  write(6, '(f5.1)') v
end program test_use_rename
