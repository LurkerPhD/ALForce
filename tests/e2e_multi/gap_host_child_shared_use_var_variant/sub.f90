! gap_host_child_shared_use_var_variant — converted unit whose CONTAINS
! internal subroutine has its OWN `USE <mod>, ONLY: my_arr => arr` import of a
! module array the HOST ALSO imports (same (module, arr)) under a different
! local spelling.  Host association (F2018 8.4.2) binds arr once in the host
! scope; the child's own-USE re-import must NOT create a second alias, and the
! WRITE implied-DO capture must reference the HOST alias `arr`.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG3/BAR1.f90 (DEBUG_BAR1 own-USE of
! ERR/F06 that the host also imports) — extended with a bare-C-array + WRITE
! implied-DO + USE-rename to pin the capture-name resolution.
subroutine gap_hcs_v
  use gap_hcsv_mod, only: arr
  implicit none
  arr(1) = 0.0d0
  arr(2) = 0.0d0
  arr(3) = 0.0d0
  call inner_v()
contains
  subroutine inner_v
    use gap_hcsv_mod, only: my_arr => arr
    implicit none
    integer :: i
    my_arr(1) = 1.5d0
    my_arr(2) = 2.5d0
    my_arr(3) = 3.5d0
    write(6, '(a,3(1x,es14.6))') 'vals=', (my_arr(i), i=1,3)
  end subroutine inner_v
end subroutine gap_hcs_v
