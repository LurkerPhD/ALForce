! gap_internal_own_use_var_ido_write — converted unit whose CONTAINS internal
! subroutine has its OWN `USE <mod>, ONLY:` import of module arrays (t1m/t1t),
! referenced inside a WRITE implied-DO.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG1/SHELL_ABD_MATRICES.f90
!   SUBROUTINE BUG_SHELL_ABD_MATRICES ( JPLY, WHAT )
!     USE MODEL_STUF, ONLY : T1M, T1T        ! own USE — host does not import
!     ...
!     WRITE(BUG,92202) I, (T1M(I,J),J=1,3), I, (T1T(I,J),J=1,2)
!
! Prod cycle: SHELL_ABD_MATRICES  Failure: BUILD_FAIL
!   SHELL_ABD_MATRICES.cpp:265: error: 't1m' was not declared in this scope
!   (did you mean 'tm'?)  — inside the f2c::ido lambda of the WRITE implied-DO.
!
! Root cause: the internal subroutine lowers to a lambda; its own USE module
! array is referenced via F2C_ABI_MODULE(mod, t1m) but no local reference
! alias is bound inside that lambda scope.  The implied-DO capture logic then
! emits `[=, &t1m]` (C++ forbids capturing a bare C array by value), and the
! `&t1m` capture refers to an undeclared name → BUILD_FAIL.  Host-imported
! arrays (like em/et in the prod file) compile fine because their aliases
! live in the host scope and are visible through the enclosing lambda capture.
subroutine gap_iow
  use gap_iow_mod, only: marker
  implicit none
  marker = 0
  call inner()
contains
  subroutine inner
    use gap_iow_mod, only: t1m, t1t
    implicit none
    integer :: i, j
    t1m(1,1) = 1.5d0
    t1m(1,2) = 2.5d0
    t1m(1,3) = 3.5d0
    t1t(1,1) = 4.5d0
    t1t(1,2) = 5.5d0
    do i = 1, 2
      write(6, "(i2,3(1es14.6),i2,2(1es14.6))") i, (t1m(i,j), j=1,3), i, (t1t(i,j), j=1,2)
    end do
  end subroutine inner
end subroutine gap_iow
