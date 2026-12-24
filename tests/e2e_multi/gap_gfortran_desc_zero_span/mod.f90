! gap_gfortran_desc_zero_span — native Fortran module exposing an allocatable
! integer array populated by pack() into an intent(out) allocatable dummy.
!
! Mirrors dftbplus src/dftbp/io/hsdutils.F90 (getSelectedIndices:1932 and
! getSelectedAtomIndices:1890) called by app/modes/initmodes.F90 to populate
! modesToPlot and iMovedAtoms.  Under gfortran 15, this sequence leaves the
! descriptor's dtype.elem_len set to sizeof(integer) while span stays 0.
module gap_desc_span_mod
  implicit none
  integer, allocatable :: sel(:)
contains
  subroutine make_sel(x)
    integer, allocatable, intent(out) :: x(:)
    logical, allocatable :: mask(:)
    integer :: ii

    allocate(mask(5))
    mask = [.false., .true., .true., .true., .false.]
    x = pack([(ii, ii = 1, 5)], mask)
  end subroutine make_sel

  subroutine init_sel()
    call make_sel(sel)
  end subroutine init_sel
end module gap_desc_span_mod
