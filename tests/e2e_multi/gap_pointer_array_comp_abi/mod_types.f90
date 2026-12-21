module mod_types
   implicit none
   private
   public :: elem_t, holder_t, check_holder

   type :: elem_t
      integer :: id = 0
      real(8) :: val = 0.0d0
   end type elem_t

   type :: holder_t
      integer :: tag = 0
      type(elem_t), pointer :: ref(:) => null()
      integer :: tail = 0
   end type holder_t

contains

   subroutine check_holder(h, expected_tag, expected_n, expected_tail, ok)
      type(holder_t), intent(in) :: h
      integer, intent(in) :: expected_tag, expected_n, expected_tail
      logical, intent(out) :: ok
      integer :: i
      real(8) :: total

      ok = .true.
      if (h%tag /= expected_tag) then
         print *, 'BAD tag:', h%tag, expected_tag
         ok = .false.
      end if
      if (h%tail /= expected_tail) then
         print *, 'BAD tail:', h%tail, expected_tail
         ok = .false.
      end if
      if (.not. associated(h%ref)) then
         print *, 'BAD assoc'
         ok = .false.
         return
      end if
      if (size(h%ref) /= expected_n) then
         print *, 'BAD size:', size(h%ref), expected_n
         ok = .false.
         return
      end if
      total = 0.0d0
      do i = 1, size(h%ref)
         total = total + h%ref(i)%val
      end do
      print '(A,I0,A,I0,A,F6.1)', 'size=', size(h%ref), ' tail=', h%tail, ' sum=', total
      if (abs(total - 60.0d0) > 1.0d-9) ok = .false.
   end subroutine check_holder

end module mod_types
