program array_shape_expression_source
  integer, parameter :: n = 2
  integer :: values(n + 1)

  values = 0
  values(3) = 7
  print *, size(values), values(3)
end program array_shape_expression_source
