! gap_module_var_slice_range_bound — the converted unit.  The OUTER routine
! does NOT import ELGP (mirrors PARAM_CORDS_ACT_CORDS importing only TYPE/XEL
! from MODEL_STUF); only the internal subroutine GET_QUAD_COORDS imports it.
! The colon-range section PSH_MAT(:,1) is passed as an actual argument, which
! triggers the broken slice lowering (bare `elgp`).
subroutine gap_slice_outer(xep, xea)
  implicit none
  real :: xep(4, 2), xea(4, 2)

  call get_quad_coords

contains

  subroutine get_quad_coords
    use gap_slice_bound_mod, only: elgp
    implicit none
    real :: psh_mat(elgp, 4)
    integer :: i, j
    do j = 1, 4
      do i = 1, elgp
        psh_mat(i, j) = dble(i) * 10.0 + dble(j)
      enddo
    enddo
    call gap_slice_calc(psh_mat(:, 1))
    do i = 1, elgp
      xea(i, 1) = psh_mat(i, 1)
    enddo
  end subroutine get_quad_coords

end subroutine gap_slice_outer
