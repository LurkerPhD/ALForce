module native_mod
   implicit none
   private
   public :: holder_t, init_holder, get_mat_ptr, check_mat, check_mat_ptr, check_target_value

   type :: holder_t
      real(8), pointer :: mat(:,:) => null()
   end type holder_t

contains

   subroutine init_holder(this, nrows, ncols)
      type(holder_t), intent(inout) :: this
      integer, intent(in) :: nrows, ncols
      integer :: i, j

      allocate(this%mat(nrows, ncols))
      do j = 1, ncols
         do i = 1, nrows
            this%mat(i, j) = dble(10 * j + i)
         end do
      end do
   end subroutine init_holder

   subroutine get_mat_ptr(this, d2)
      type(holder_t), intent(in) :: this
      real(8), pointer, intent(out) :: d2(:,:)

      d2 => this%mat
   end subroutine get_mat_ptr

   subroutine check_mat(d2, nrows, ncols, ok)
      real(8), intent(in) :: d2(:,:)
      integer, intent(in) :: nrows, ncols
      logical, intent(out) :: ok
      integer :: i, j

      ok = .true.
      if (size(d2, dim=1) /= nrows .or. size(d2, dim=2) /= ncols) then
         print '(a,i0,a,i0,a,i0,a,i0)', 'BAD shape: ', &
            size(d2, dim=1), 'x', size(d2, dim=2), ' expected ', nrows, 'x', ncols
         ok = .false.
         return
      end if
      do j = 1, ncols
         do i = 1, nrows
            if (d2(i, j) /= dble(10 * j + i)) then
               print '(a,i0,a,i0,a,f6.1)', 'BAD elem(', i, ',', j, ')=', d2(i, j)
               ok = .false.
               return
            end if
         end do
      end do
   end subroutine check_mat

   subroutine check_mat_ptr(d2, nrows, ncols, ok)
      real(8), pointer, intent(in) :: d2(:,:)
      integer, intent(in) :: nrows, ncols
      logical, intent(out) :: ok

      if (.not. associated(d2)) then
         print '(a)', 'BAD ptr: not associated'
         ok = .false.
         return
      end if
      call check_mat(d2, nrows, ncols, ok)
   end subroutine check_mat_ptr

   subroutine check_target_value(this, i, j, expected, ok)
      type(holder_t), intent(in) :: this
      integer, intent(in) :: i, j
      real(8), intent(in) :: expected
      logical, intent(out) :: ok

      ok = associated(this%mat) .and. (this%mat(i, j) == expected)
      if (.not. ok) then
         print '(a,i0,a,i0)', 'BAD target write-through at ', i, ',', j
      end if
   end subroutine check_target_value

end module native_mod
