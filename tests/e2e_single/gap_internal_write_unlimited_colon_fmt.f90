program gap_internal_write_unlimited_colon_fmt
   implicit none
   integer :: major, minor, patch
   character(len=5) :: ver

   major = 0
   minor = 5
   patch = 1
   ver = ""
   write(ver, '(*(i0:, "."))') major, minor, patch
   write(*, '(a)') ver
   if (ver /= "0.5.1") then
      write(*, '(a)') "MISMATCH"
      error stop 1
   end if
   write(*, '(a)') "OK"
end program gap_internal_write_unlimited_colon_fmt
