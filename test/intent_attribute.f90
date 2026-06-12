! INTENT attribute test
module intent_test
  implicit none
contains

  ! INTENT(IN): input only, cannot be modified
  subroutine sub_in(x, n)
    integer, intent(in) :: n
    real, intent(in) :: x(n)
    write(6, '(a)') 'sub_in called'
    write(6, '(3f5.1)') x
  end subroutine sub_in

  ! INTENT(OUT): output only, undefined on entry
  subroutine sub_out(y, n)
    integer, intent(in) :: n
    real, intent(out) :: y(n)
    integer i
    do i=1,n
      y(i) = real(i * 10)
    enddo
  end subroutine sub_out

  ! INTENT(INOUT): both input and output
  subroutine sub_inout(z, n)
    integer, intent(in) :: n
    real, intent(inout) :: z(n)
    integer i
    do i=1,n
      z(i) = z(i) * 2.0
    enddo
  end subroutine sub_inout

end module intent_test

program test_intent
  use intent_test
  real :: a(3), b(3), c(3)
  a = (/1.0, 2.0, 3.0/)
  c = (/1.0, 2.0, 3.0/)

  call sub_in(a, 3)
  call sub_out(b, 3)
  write(6, '(3f5.1)') b
  call sub_inout(c, 3)
  write(6, '(3f5.1)') c
end program test_intent
