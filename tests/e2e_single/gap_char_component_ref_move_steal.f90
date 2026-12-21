program gap_char_component_ref_move_steal
   implicit none
   type :: rec_t
      character(len=:), allocatable :: label
   end type rec_t

   type(rec_t) :: r
   character(len=:), allocatable :: out1, out2

   r%label = "hello"
   out1 = r%label

   if (.not. allocated(r%label)) then
      print *, "FAIL: r%label was cleared"
      stop 1
   end if

   out2 = r%label
   if (out1 /= "hello" .or. out2 /= "hello" .or. r%label /= "hello") then
      print *, "FAIL: mismatch", out1, out2, r%label
      stop 2
   end if

   print *, "PASS:", out1, out2, r%label
end program gap_char_component_ref_move_steal
