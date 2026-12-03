! F2C_EXPECT_EXIT 41 -- gfortran reports STOP 2345 as 2345 mod 256.
program stop_integer_code_m2
  implicit none
  print *, 'before stop'
  stop 2345
end program stop_integer_code_m2
