program p
  integer, parameter :: ck = kind('a')
  character(4) :: v
  integer :: k
  k = 1
  select case (k)
  case (1)
    v = ck_'()'
  end select
  print *, len_trim(v), '|', trim(v), '|'
end program p
