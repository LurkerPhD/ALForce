! A PARAMETER array whose shape is not a compile-time fact is emitted as a
! bare C array (`static T name[N]`), so its element must be a C subscript.
! The subscript path classified the name as bare and then rendered it with
! operator() anyway, so a CHARACTER parameter table came out as
! `chars(code%style)` against `static f2c::fstring<1> chars[(9)-(0)+1]` —
! "'chars' cannot be used as a function".  gfortran builds and runs the case.
program gap_param_char_array_subscript
  implicit none
  character, parameter :: chars(0:9) = &
    ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"]
  integer, parameter :: decade = 1
  character(len=16) :: s
  integer :: i
  i = 7
  s = chars(0)//"-"//chars(9)
  print '(A)', s
  s = "v" // chars(i)
  print '(A)', s
  s = chars(i - decade)//"+"//chars(i)
  print '(A)', s
  print '(I0)', len(chars(3))
end program gap_param_char_array_subscript
