module gap_ev3_mod
  type eig3_type
    real(8), allocatable :: m3(:, :, :)
  end type eig3_type
  type(eig3_type), allocatable :: p3(:)
  real(8), allocatable :: a3(:, :, :)
end module gap_ev3_mod
