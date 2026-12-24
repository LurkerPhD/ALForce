! gap_gfortran_desc_zero_span — C++ consumer reading a native gfortran
! module allocatable descriptor whose span field is 0 while dtype.elem_len
! is sizeof(integer).
!
! Mirrors dftbplus app/modes/modes.F90 reading modesToPlot and iMovedAtoms
! from native Fortran module modes_initmodes:
!   - write(env%stdOut, "(16I5)") modesToPlot(:)
!   - dynMatrix(:, modesToPlot)
!   - iAt = iMovedAtoms(ii)
program gap_gfortran_desc_zero_span
  use gap_desc_span_mod, only: sel, init_sel
  implicit none
  integer :: i, j
  integer, allocatable :: mat(:,:), picked(:,:)
  logical :: ok

  call init_sel()

  allocate(mat(2, 5))
  do j = 1, 5
    do i = 1, 2
      mat(i, j) = j * 10 + i
    end do
  end do

  write(*, '(3I5)') sel(:)
  write(*, '(3I5)') sel(1), sel(2), sel(3)

  picked = mat(:, sel)
  write(*, '(6I5)') picked

  ok = (size(sel) == 3) .and. (sel(1) == 2) .and. (sel(2) == 3) .and. (sel(3) == 4)
  ok = ok .and. (picked(1, 1) == 21) .and. (picked(1, 2) == 31) .and. (picked(1, 3) == 41)
  if (ok) then
    write(*, '(A)') 'PASS'
  else
    write(*, '(A)') 'FAIL'
  end if
end program gap_gfortran_desc_zero_span
