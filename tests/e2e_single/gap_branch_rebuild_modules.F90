module m5e_mod
  implicit none
  private
  public :: mod_val, compute_val
#ifdef ALT_VAL
  integer, parameter :: mod_val = 100
#else
  integer, parameter :: mod_val = 10
#endif
contains
  integer function compute_val(x)
    integer, intent(in) :: x
    compute_val = x + mod_val
  end function compute_val
end module m5e_mod

program gap_branch_rebuild_modules
  use m5e_mod
  implicit none
  integer :: k, res
  k = 5
  call run_inner(res)
  print *, res, compute_val(2)
contains
  subroutine run_inner(out_v)
    integer, intent(out) :: out_v
#ifdef SHADOW_K
    integer :: k
    k = 50
#endif
    blk: block
      integer :: loc
      loc = k + mod_val
      if (loc > 0) then
        out_v = loc
        exit blk
      end if
      out_v = -1
    end block blk
  end subroutine run_inner
end program gap_branch_rebuild_modules
