! gap_host_child_shared_use_var — converted unit whose CONTAINS internal
! subroutine has its OWN `USE <mod>, ONLY:` import of module variables (err,
! f06) that the HOST also imports from the SAME module (host association
! would already make them visible to the child).
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG3/BAR1.f90
!   SUBROUTINE BAR1
!     USE IOUNT1, ONLY : WRT_ERR, ERR, F06     ! host imports ERR/F06
!     ...
!   CONTAINS
!     SUBROUTINE DEBUG_BAR1 (WHAT)
!       USE IOUNT1, ONLY : ERR, F06            ! child ALSO imports ERR/F06
!
! Prod cycle: SHELL_ABD_MATRICES (re-verify after purge)  Failure: BUILD_FAIL
!   BAR1.cpp:125-126:
!     error: use of 'err'/'f06' before deduction of 'auto'
!     (auto err = err;  auto f06 = f06;  inside the debug_bar1 lambda)
!
! Root cause: the internal subroutine lowers to a lambda.  Fix 89523661
! (gap_internal_own_use_var_ido_write) binds the child's OWN USE imports as
! local aliases `auto x = F2C_ABI_MODULE(mod, x);` in the lambda scope, but the
! HOST's alias rewrite walk (_bind_refs) descends recursively into the child
! lambda and rewrites the child's alias initializer F2C_ABI_MODULE(mod, x)
! to the host-scope alias `x`, producing `auto x = x;` — self-initialization,
! which g++ rejects: 'use of x before deduction of auto'.  The child needs NO
! child-side alias at all here: host association already binds x through the
! host's own alias + the lambda's `[&]` capture.
subroutine gap_hcs
  use gap_hcs_mod, only: marker, err, f06
  implicit none
  marker = 0
  err = 1
  f06 = 0
  call inner()
contains
  subroutine inner
    use gap_hcs_mod, only: err, f06
    implicit none
    f06 = err + 10
    write(6, '(a,i0)') 'inner f06=', f06
  end subroutine inner
end subroutine gap_hcs
