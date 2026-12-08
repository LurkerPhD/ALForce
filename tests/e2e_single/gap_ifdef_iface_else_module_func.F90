! gap_ifdef_iface_else_module_func.F90
! Extracted from:
!   benchmark/026-bspline-fortran/bspline-fortran/src/bspline_blas_module.F90
!   benchmark/026-bspline-fortran/bspline-fortran/src/bspline_defc_module.F90
! Failure mode: F2C_FAIL (no output from pipeline; transpile aborts with
!   E_UNBOUND [analysis_incomplete] unbound reference '<fn>': guard not covered
!   by visible declaration, and E_UNBOUND/E_CONFLICT: function '<fn>' has
!   incomplete or conflicting result facts)
! Root cause:
!   In bspline_blas_module.F90, procedures (ddot, dnrm2, dasum, idamax, dcopy, ...)
!   are declared via an explicit `interface ... end interface` block under
!   `#ifdef HAS_BLAS` and defined as module procedures under `#else ... contains`.
!   When a consumer module (`bspline_defc_module`) USEs the module and calls these
!   functions unconditionally (guard = true):
!     1) The `#ifdef HAS_BLAS` interface-block procedure declarations are not
!        exported as visible declarations in the module namespace, so
!        resolve_name_in_scope returns only the `#else` module procedure
!        (guard = !HAS_BLAS) with unresolved_guard = HAS_BLAS. Inside a
!        `BLOCK ... END BLOCK` construct (ScopeKind.BLOCK), implicit_none_guard
!        is false (not inherited from enclosing module/subroutine), causing
!        CollectionValidationPass (src/alforce/passes/collection_validation.py)
!        to emit E_UNBOUND [analysis_incomplete].
!     2) In SemanticSolvePass (src/alforce/passes/_solve_call.py), _solve_call_expr
!        selects `target` (the `#else` module function, guard = !HAS_BLAS) and
!        skips `iface_proc` (`#ifdef HAS_BLAS`) whenever `target is not None`,
!        leaving guarded_type.missing = HAS_BLAS satisfiable and emitting
!        E_UNBOUND / E_CONFLICT "function '<fn>' has incomplete or conflicting
!        result facts".
! Fortran:   PASS (all 4 suite configs: gfortran/ifort x i4/i8, empty stderr)
! alforce:   FAIL (CONVERT_FAIL: E_UNBOUND / E_CONFLICT, no .cpp generated)

module gap_ifdef_iface_blas_mod
   use, intrinsic :: iso_fortran_env, only: wp => real64
   implicit none
   private

#ifdef HAS_BLAS
   interface
      subroutine dcopy(n, dx, dy)
         import
         implicit none
         integer :: n
         real(wp) :: dx(*), dy(*)
      end subroutine dcopy
      real(wp) function ddot(n, dx, dy)
         import
         implicit none
         integer :: n
         real(wp) :: dx(*), dy(*)
      end function ddot
      real(wp) function dnrm2(n, x)
         import
         implicit none
         integer :: n
         real(wp) :: x(*)
      end function dnrm2
      integer function idamax(n, dx)
         import
         implicit none
         integer :: n
         real(wp) :: dx(*)
      end function idamax
   end interface
   public :: dcopy, ddot, dnrm2, idamax
#else
   public :: dcopy, ddot, dnrm2, idamax
contains
   subroutine dcopy(n, dx, dy)
      integer :: n
      real(wp) :: dx(*), dy(*)
      integer :: i
      do i = 1, n
         dy(i) = dx(i)
      end do
   end subroutine dcopy

   real(wp) function ddot(n, dx, dy)
      integer :: n
      real(wp) :: dx(*), dy(*)
      integer :: i
      ddot = 0.0_wp
      do i = 1, n
         ddot = ddot + dx(i) * dy(i)
      end do
   end function ddot

   function dnrm2(n, x)
      real(wp) :: dnrm2
      integer :: n
      real(wp) :: x(*)
      integer :: i
      real(wp) :: s
      s = 0.0_wp
      do i = 1, n
         s = s + x(i) * x(i)
      end do
      dnrm2 = sqrt(s)
   end function dnrm2

   integer function idamax(n, dx)
      integer :: n
      real(wp) :: dx(*)
      integer :: i
      real(wp) :: dmax
      idamax = 1
      dmax = abs(dx(1))
      do i = 2, n
         if (abs(dx(i)) > dmax) then
            idamax = i
            dmax = abs(dx(i))
         end if
      end do
   end function idamax
#endif
end module gap_ifdef_iface_blas_mod

module gap_ifdef_iface_consumer_mod
   use, intrinsic :: iso_fortran_env, only: wp => real64
   use gap_ifdef_iface_blas_mod
   implicit none
   private
   public :: run_blas_check
contains
   subroutine run_blas_check(dot_sum, norm_val, max_idx)
      real(wp), intent(out) :: dot_sum, norm_val
      integer, intent(out) :: max_idx
      real(wp) :: a(2), b(2), c(2)

      a = [3.0_wp, 4.0_wp]
      b = [1.0_wp, 2.0_wp]
      call dcopy(2, a, c)

      ! Calls directly inside module subroutine (inherits implicit none)
      dot_sum = ddot(2, c, b)
      norm_val = dnrm2(2, c)

      ! Calls inside a BLOCK construct (mirrors bspline_defc_module.F90)
      main: block
         max_idx = idamax(2, c)
         dot_sum = dot_sum + ddot(2, c, b)
      end block main
   end subroutine run_blas_check
end module gap_ifdef_iface_consumer_mod

program gap_ifdef_iface_else_module_func
   use, intrinsic :: iso_fortran_env, only: wp => real64
   use gap_ifdef_iface_consumer_mod, only: run_blas_check
   implicit none

   real(wp) :: dot_sum, norm_val
   integer :: max_idx
   logical :: ok

   call run_blas_check(dot_sum, norm_val, max_idx)
   ok = (abs(dot_sum - 22.0_wp) < 1.0e-12_wp) .and. &
        (abs(norm_val - 5.0_wp) < 1.0e-12_wp) .and. &
        (max_idx == 2)

   print '(A,F6.2,A,F6.2,A,I2)', 'dot_sum=', dot_sum, ' norm=', norm_val, ' idx=', max_idx
   if (ok) then
      print '(A)', 'PASS'
   else
      print '(A)', 'FAIL'
      stop 1
   end if
end program gap_ifdef_iface_else_module_func
