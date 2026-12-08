! gap_ifdef_iface_else_module_func_variant.F90
! Discriminating variant for gap_ifdef_iface_else_module_func:
!   1. Exercises the `#ifndef USE_LOCAL_IMPL` INTERFACE branch at runtime
!      (with external procedure definitions at file scope) so a proxy fix
!      that drops the interface branch fails at compile/link/run time.
!   2. Calls both the function and subroutine inside a BLOCK construct
!      (inheriting host IMPLICIT NONE).
!   3. Passes the guarded interface/module function as a procedure actual
!      argument (`apply_dot(ext_dot, ...)`), verifying module export &
!      renamed intrinsic-module kind (`wp => real64`) resolution.

module gap_ifdef_iface_var_mod
   use, intrinsic :: iso_fortran_env, only: wp => real64
   implicit none
   private

#ifndef USE_LOCAL_IMPL
   interface
      subroutine ext_scale(n, alpha, x)
         import
         implicit none
         integer :: n
         real(wp) :: alpha, x(*)
      end subroutine ext_scale
      real(wp) function ext_dot(n, dx, dy)
         import
         implicit none
         integer :: n
         real(wp) :: dx(*), dy(*)
      end function ext_dot
   end interface
   public :: ext_scale, ext_dot
#else
   public :: ext_scale, ext_dot
contains
   subroutine ext_scale(n, alpha, x)
      integer :: n
      real(wp) :: alpha, x(*)
      integer :: i
      do i = 1, n
         x(i) = alpha * x(i)
      end do
   end subroutine ext_scale

   real(wp) function ext_dot(n, dx, dy)
      integer :: n
      real(wp) :: dx(*), dy(*)
      integer :: i
      ext_dot = 0.0_wp
      do i = 1, n
         ext_dot = ext_dot + dx(i) * dy(i)
      end do
   end function ext_dot
#endif
end module gap_ifdef_iface_var_mod

module gap_ifdef_iface_var_consumer
   use, intrinsic :: iso_fortran_env, only: wp => real64
   use gap_ifdef_iface_var_mod, only: ext_scale, ext_dot
   implicit none
   private
   public :: run_variant_check
contains
   real(wp) function apply_dot(fn, n, a, b)
      interface
         real(wp) function fn_iface(n, dx, dy)
            import
            implicit none
            integer :: n
            real(wp) :: dx(*), dy(*)
         end function fn_iface
      end interface
      procedure(fn_iface) :: fn
      integer :: n
      real(wp) :: a(*), b(*)
      apply_dot = fn(n, a, b)
   end function apply_dot

   subroutine run_variant_check(direct_val, indirect_val)
      real(wp), intent(out) :: direct_val, indirect_val
      real(wp) :: a(2), b(2)

      a = [1.0_wp, 2.0_wp]
      b = [3.0_wp, 4.0_wp]

      blk: block
         call ext_scale(2, 2.0_wp, a)
         direct_val = ext_dot(2, a, b)
         indirect_val = apply_dot(ext_dot, 2, a, b)
      end block blk
   end subroutine run_variant_check
end module gap_ifdef_iface_var_consumer

subroutine ext_scale(n, alpha, x)
   use, intrinsic :: iso_fortran_env, only: wp => real64
   implicit none
   integer :: n
   real(wp) :: alpha, x(*)
   integer :: i
   do i = 1, n
      x(i) = alpha * x(i) + 1.0_wp
   end do
end subroutine ext_scale

real(wp) function ext_dot(n, dx, dy)
   use, intrinsic :: iso_fortran_env, only: wp => real64
   implicit none
   integer :: n
   real(wp) :: dx(*), dy(*)
   integer :: i
   ext_dot = 0.0_wp
   do i = 1, n
      ext_dot = ext_dot + dx(i) * dy(i)
   end do
end function ext_dot

program gap_ifdef_iface_else_module_func_variant
   use, intrinsic :: iso_fortran_env, only: wp => real64
   use gap_ifdef_iface_var_consumer, only: run_variant_check
   implicit none

   real(wp) :: d_val, i_val
   logical :: ok

   ! With USE_LOCAL_IMPL undefined, ext_scale computes [2*1+1, 2*2+1] = [3, 5]
   ! so ext_dot([3,5], [3,4]) = 9 + 20 = 29.0
   call run_variant_check(d_val, i_val)
   ok = (abs(d_val - 29.0_wp) < 1.0e-12_wp) .and. (abs(i_val - 29.0_wp) < 1.0e-12_wp)

   print '(A,F6.2,A,F6.2)', 'direct=', d_val, ' indirect=', i_val
   if (ok) then
      print '(A)', 'PASS'
   else
      print '(A)', 'FAIL'
      stop 1
   end if
end program gap_ifdef_iface_else_module_func_variant
