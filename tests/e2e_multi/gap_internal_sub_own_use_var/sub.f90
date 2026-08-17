! gap_internal_sub_own_use_var — converted unit whose CONTAINS internal
! subroutine has its OWN `USE <mod>, ONLY:` statement (not host association).
!
! Source: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90
!   SUBROUTINE ELDT_PROC_FOR_RESTART ( CHK_ELDT_BIT )   ! internal proc
!     USE IOUNT1, ONLY : WRT_BUG, WRT_FIJ              ! own USE — WRT_FIJ
!                                                        not used by host LINK0
!   WRT_FIJ(JJ) = 0   ;   WRT_FIJ(1) = 1   ;   ...
! Prod cycle: LINK0  Failure: BUILD_FAIL
!   LINK0.cpp: error: '__iount1_MOD_wrt_fij' was not declared in this scope
!   (inside the lambda lowering the internal subroutine)
!
! Root cause: the generated .h collects extern declarations from the TOP-LEVEL
! USE statements only (host LINK0's `USE IOUNT1, ONLY : ..., WRT_BUG` — no
! WRT_FIJ).  The internal subroutine's own USE variable is lowered with the
! correct F2C_ABI_MODULE mangling in the lambda, but no matching extern
! declaration is emitted into the header → undeclared identifier → BUILD_FAIL.
subroutine gap_iuse
  use gap_iuse_mod, only: marker
  implicit none
  marker = 1
  call inner()
contains
  subroutine inner
    use gap_iuse_mod, only: wrt_flag
    implicit none
    wrt_flag(1) = 2
    wrt_flag(2) = 3
  end subroutine inner
end subroutine gap_iuse
