! gap_dg_argument_checking_8_variant.f90
! Discriminating variant for gap_dg_argument_checking_8:
!   1. Partial host IMPLICIT override: host module has `implicit character(4) (a-b)`,
!      contained subroutine overrides only `(a)` with `implicit character(7) (a)`
!      and leaves `b_arg` to inherit `character(4)` from host. Rejects proxy
!      `if not custom_rules:` that drops host rules whenever a local rule exists.
!   2. Host IMPLICIT NONE overridden by non-constant specification expression
!      `implicit character(n+2) (x)` and chained `implicit character(len(x)+3) (y)`.
!      Rejects missing `rule.length_expr_node` reference collection in
!      ReferenceInventoryPass and broken `implicit_none_guard(scope)` calls.
!   3. Multi-level inheritance: host module has `implicit character(6) (p)`,
!      and contained function, nested `block`, and internal function all
!      inherit `p` as `character(6)`.

module partial_host_implicit_mod
   implicit character(4) (a-b)
contains
   subroutine check_partial(a_arg, b_arg, la, lb)
      implicit character(7) (a)
      intent(in) :: a_arg, b_arg
      integer, intent(out) :: la, lb
      la = len(a_arg)
      lb = len(b_arg)
   end subroutine check_partial
end module partial_host_implicit_mod

module dyn_implicit_none_mod
   implicit none
contains
   subroutine check_dyn_len(n, x, y, lx, ly)
      implicit character(n+2) (x)
      implicit character(len(x)+3) (y)
      integer, intent(in) :: n
      intent(in) :: x, y
      integer, intent(out) :: lx, ly
      lx = len(x)
      ly = len(y)
   end subroutine check_dyn_len
end module dyn_implicit_none_mod

module multilevel_implicit_mod
   implicit character(6) (p)
contains
   integer function check_multilevel(p_in)
      intent(in) :: p_in
      integer :: b_len, i_len

      b_len = 0
      block
         p_blk = 'abcdef'
         b_len = len(p_blk)
      end block
      i_len = inner_p(p_in)
      check_multilevel = len(p_in) * 100 + b_len * 10 + i_len
   contains
      integer function inner_p(p_arg)
         intent(in) :: p_arg
         inner_p = len(p_arg)
      end function inner_p
   end function check_multilevel
end module multilevel_implicit_mod

program gap_dg_argument_checking_8_variant
   use partial_host_implicit_mod, only: check_partial
   use dyn_implicit_none_mod, only: check_dyn_len
   use multilevel_implicit_mod, only: check_multilevel
   implicit none

   integer :: la, lb, lx, ly, ml
   logical :: ok

   call check_partial('1234567', 'abcd', la, lb)
   call check_dyn_len(3, '12345', '12345678', lx, ly)
   ml = check_multilevel('123456')

   ok = (la == 7) .and. (lb == 4) .and. (lx == 5) .and. (ly == 8) .and. (ml == 666)
   print '(A,I2,A,I2,A,I2,A,I2,A,I4)', 'la=', la, ' lb=', lb, ' lx=', lx, ' ly=', ly, ' ml=', ml
   if (ok) then
      print '(A)', 'PASS'
   else
      print '(A)', 'FAIL'
      stop 1
   end if
end program gap_dg_argument_checking_8_variant
