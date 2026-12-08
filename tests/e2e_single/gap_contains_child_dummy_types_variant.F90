! gap_contains_child_dummy_types_variant.F90
! Discriminating variant for contains_child_dummy_types:
!   1. Generic interface with explicit external interface bodies
!      (is_module_procedure=.false.) whose definitions are in the same file:
!      rejects proxy fixes that only filter is_module_procedure.
!   2. Generic interface under #ifdef USE_EXT_MIX (external interface) vs
!      #else (module procedure with nested CONTAINS child using wp => dp):
!      rejects proxy fixes that drop guard partitioning in generic calls.
!   3. Internal CONTAINS procedure shadowing a host module procedure of the
!      same name: rejects missing !proc_covered_g / !covered_by_targets.
! Uses explicit kind literals (sp=4, dp=8) so all 4 configs (including i8
! with --real8) keep generic interfaces unambiguous.

module var_kinds
   integer, parameter :: sp = 4
   integer, parameter :: dp = 8
end module var_kinds

module var_ext_generic_mod
   use var_kinds, only: sp, dp
   implicit none
   interface eval_scaled
      real(sp) function ext_scale_r4(x)
         import :: sp
         real(sp), intent(in) :: x
      end function ext_scale_r4
      real(dp) function ext_scale_r8(x)
         import :: dp
         real(dp), intent(in) :: x
      end function ext_scale_r8
   end interface
end module var_ext_generic_mod

module var_guard_mix_mod
   use var_kinds, only: sp, dp
   implicit none
#ifdef USE_EXT_MIX
   interface guard_mix
      real(sp) function mix_r4(x)
         import :: sp
         real(sp), intent(in) :: x
      end function mix_r4
      real(dp) function mix_r8(x)
         import :: dp
         real(dp), intent(in) :: x
      end function mix_r8
   end interface
#else
   interface guard_mix
      module procedure mix_r4
      module procedure mix_r8
   end interface
contains
   real(sp) function mix_r4(x)
      use var_kinds, only: wp => sp
      real(wp), intent(in) :: x
      mix_r4 = inner_mix_s(x)
   contains
      real(wp) function inner_mix_s(a)
         use var_kinds, only: wp => sp
         real(wp), intent(in) :: a
         inner_mix_s = a + 1.0_wp
      end function inner_mix_s
   end function mix_r4

   real(dp) function mix_r8(x)
      use var_kinds, only: wp => dp
      real(wp), intent(in) :: x
      mix_r8 = inner_mix_d(x)
   contains
      real(wp) function inner_mix_d(a)
         use var_kinds, only: wp => dp
         real(wp), intent(in) :: a
         inner_mix_d = a + 2.0_wp
      end function inner_mix_d
   end function mix_r8
#endif
end module var_guard_mix_mod

module var_shadow_mod
   implicit none
contains
   integer function helper_val(k)
      integer, intent(in) :: k
      helper_val = k + 10
   end function helper_val

   integer function outer_calc(k)
      integer, intent(in) :: k
      outer_calc = helper_val(k)
   contains
      integer function helper_val(m)
         integer, intent(in) :: m
         helper_val = m + 20
      end function helper_val
   end function outer_calc
end module var_shadow_mod

real(4) function ext_scale_r4(x)
   implicit none
   real(4), intent(in) :: x
   ext_scale_r4 = 2.0_4 * x
end function ext_scale_r4

real(8) function ext_scale_r8(x)
   implicit none
   real(8), intent(in) :: x
   ext_scale_r8 = 3.0_8 * x
end function ext_scale_r8

program gap_contains_child_dummy_types_variant
   use var_kinds, only: sp, dp
   use var_ext_generic_mod, only: eval_scaled
   use var_guard_mix_mod, only: guard_mix
   use var_shadow_mod, only: helper_val, outer_calc
   implicit none

   real(sp) :: s1, s2
   real(dp) :: d1, d2
   integer :: h_mod, h_int
   logical :: ok

   s1 = eval_scaled(1.5_sp)
   d1 = eval_scaled(1.5_dp)
   s2 = guard_mix(4.0_sp)
   d2 = guard_mix(4.0_dp)
   h_mod = helper_val(5)
   h_int = outer_calc(5)

   ok = (abs(s1 - 3.0_sp) < 1.0e-5_sp) &
      .and. (abs(d1 - 4.5_dp) < 1.0e-12_dp) &
      .and. (abs(s2 - 5.0_sp) < 1.0e-5_sp) &
      .and. (abs(d2 - 6.0_dp) < 1.0e-12_dp) &
      .and. (h_mod == 15) &
      .and. (h_int == 25)

   print '(A,F6.2,A,F6.2,A,F6.2,A,F6.2,A,I3,A,I3)', &
      's1=', s1, ' d1=', d1, ' s2=', s2, ' d2=', d2, ' h_mod=', h_mod, ' h_int=', h_int
   if (ok) then
      print '(A)', 'PASS'
   else
      print '(A)', 'FAIL'
      stop 1
   end if
end program gap_contains_child_dummy_types_variant
