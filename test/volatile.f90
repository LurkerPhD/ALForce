! VOLATILE attribute
program test_volatile
  implicit none
  integer, volatile :: shared_flag
  real, volatile :: sensor_reading

  shared_flag = 0
  sensor_reading = 25.0

  ! VOLATILE ensures every access is from memory (no caching)
  if (shared_flag == 0) then
    sensor_reading = sensor_reading + 1.0
    shared_flag = 1
  endif

  write(6, '(i3)') shared_flag
  write(6, '(f6.1)') sensor_reading
end program test_volatile
