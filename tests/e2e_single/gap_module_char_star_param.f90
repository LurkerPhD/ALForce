! A module-scope CHARACTER(LEN=*), PARAMETER takes its length from its value
! (F2018 7.4.4.2), so the constant is a f2c::fstring<N> of that width and its
! name is part of the module's export set.
!
! The program is a separate unit in the same file that references the
! constant through USE association.
module gap_char_star_param
  implicit none
  character(len=*),parameter :: slash = '/'
  character(len=*),parameter :: greet = 'hello'
end module gap_char_star_param

program gap_char_star_param_main
  use gap_char_star_param
  implicit none
  print '(A)', greet//slash
  print '(I0)', len(greet)
end program gap_char_star_param_main
