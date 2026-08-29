! gap_internal_own_use_var_ido_write_variant — converted unit whose CONTAINS
! internal subroutine has its OWN `USE <mod>, ONLY:` import of module arrays
! (t1m/t1t) referenced inside a WRITE implied-DO, AND reads the HOST's own USE
! import (marker) via host association in the same WRITE list.
!
! Discriminates the authoritative fix (child own-USE aliases bound in the
! child lambda scope; host-association marker resolved through the host's
! recursive alias walk + `[&]` capture) from the half-proxy fix that keeps the
! parent-import merge in _bind_module_aliases: the merge emits
! `auto marker = marker;` (self-initialization) inside the child → garbage
! marker column → DIFF.
subroutine gap_iow
  use gap_iow_vmod, only: marker
  implicit none
  marker = 7
  call inner()
contains
  subroutine inner
    use gap_iow_vmod, only: t1m, t1t
    implicit none
    integer :: i, j
    t1m(1,1) = 1.5d0
    t1m(1,2) = 2.5d0
    t1m(1,3) = 3.5d0
    t1t(1,1) = 4.5d0
    t1t(1,2) = 5.5d0
    do i = 1, 2
      write(6, "(i2,3(1es14.6),i2)") i, (t1m(i,j), j=1,3), marker
    end do
  end subroutine inner
end subroutine gap_iow
