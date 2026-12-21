program gap_maxval_part_ref_stride
   implicit none
   type :: item_t
      integer :: nsh = 0
      integer :: pad1 = 0
      integer :: pad2 = 0
   end type item_t

   type(item_t), allocatable :: items(:)
   integer, allocatable :: irc(:)
   integer :: m1, m2

   allocate(items(4))
   items(1) = item_t(1, 999, -50)
   items(2) = item_t(3, 888, -40)
   items(3) = item_t(2, 777, -30)
   items(4) = item_t(4, 666, -20)

   allocate(irc(3))
   irc = [1, 3, 2]

   m1 = maxval(items%nsh)
   m2 = maxval(items(irc)%nsh)

   if (m1 /= 4 .or. m2 /= 3) then
      print *, "FAIL", m1, m2
      stop 1
   end if
   print *, "PASS", m1, m2
end program gap_maxval_part_ref_stride
