module native_mod
   implicit none
   private
   public :: holder_t, init_holder, get_mat_ptrs, scale_mat, &
      check_hess, check_scaled, touch_pad

   type :: holder_t
      real(8), pointer :: hess(:,:) => null()
      real(8), pointer :: dip(:,:) => null()
   end type holder_t

   integer, save :: pad_sink = 0

contains

   subroutine touch_pad()
      ! Write non-zero odd words (bit 0 set) onto the stack frame released on
      ! return so a subsequent uninitialized sret descriptor cannot accidentally
      ! land on zeroed OS stack pages (gfortran checks data /= null; ifort
      ! checks flags bit 0).
      integer, volatile :: buf(512)
      buf = 3
      pad_sink = buf(1) + buf(512)
   end subroutine touch_pad

   subroutine init_holder(this, nhess, mhess, ndip, mdip)
      type(holder_t), intent(inout) :: this
      integer, intent(in) :: nhess, mhess, ndip, mdip
      integer :: i, j

      allocate(this%hess(nhess, mhess))
      do j = 1, mhess
         do i = 1, nhess
            this%hess(i, j) = dble(1000 + 100 * j + i)
         end do
      end do
      allocate(this%dip(ndip, mdip))
      do j = 1, mdip
         do i = 1, ndip
            this%dip(i, j) = -dble(10000 + 10 * j + i)
         end do
      end do
   end subroutine init_holder

   subroutine get_mat_ptrs(this, d2, dip)
      type(holder_t), intent(in) :: this
      real(8), pointer, intent(out) :: d2(:,:)
      real(8), pointer, intent(out) :: dip(:,:)

      d2 => this%hess
      dip => this%dip
   end subroutine get_mat_ptrs

   pure function scale_mat(mu0) result(mu)
      real(8), intent(in) :: mu0(:,:)
      real(8), allocatable :: mu(:,:)

      mu = mu0
      mu(:,:) = 2.0d0 * mu
   end function scale_mat

   subroutine check_hess(mat, nr, nc, ok)
      real(8), intent(in) :: mat(:,:)
      integer, intent(in) :: nr, nc
      logical, intent(out) :: ok
      integer :: i, j

      ok = .true.
      if (size(mat, 1) /= nr .or. size(mat, 2) /= nc) then
         print '(a,i0,a,i0)', 'BAD hess shape: ', size(mat, 1), 'x', size(mat, 2)
         ok = .false.
         return
      end if
      do j = 1, nc
         do i = 1, nr
            if (mat(i, j) /= dble(1000 + 100 * j + i)) then
               print '(a,i0,a,i0,a,es16.8)', 'BAD hess(', i, ',', j, ')=', mat(i, j)
               ok = .false.
               return
            end if
         end do
      end do
   end subroutine check_hess

   subroutine check_scaled(mat, nr, nc, ok)
      real(8), intent(in) :: mat(:,:)
      integer, intent(in) :: nr, nc
      logical, intent(out) :: ok
      integer :: i, j

      ok = .true.
      if (size(mat, 1) /= nr .or. size(mat, 2) /= nc) then
         print '(a,i0,a,i0)', 'BAD scaled shape: ', size(mat, 1), 'x', size(mat, 2)
         ok = .false.
         return
      end if
      do j = 1, nc
         do i = 1, nr
            if (mat(i, j) /= -2.0d0 * dble(10000 + 10 * j + i)) then
               print '(a,i0,a,i0,a,es16.8)', 'BAD scaled(', i, ',', j, ')=', mat(i, j)
               ok = .false.
               return
            end if
         end do
      end do
   end subroutine check_scaled

end module native_mod
