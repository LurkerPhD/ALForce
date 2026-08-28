module gap_ev_mod
  type eig_params_type
    real(8), allocatable :: eigen_vec(:, :)
  end type eig_params_type
  type(eig_params_type), allocatable :: eig_params(:)
  real(8), allocatable :: eigen_vec(:, :)
end module gap_ev_mod
