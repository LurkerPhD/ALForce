program gap_same_name_type_across_modules
    use mod_alpha, only: alpha_param => param_type, init_alpha
    use mod_beta, only: beta_param => param_type, init_beta
    implicit none
    type(alpha_param) :: a
    type(beta_param) :: b

    call init_alpha(a, 1.5d0, 3)
    call init_beta(b, 2.5d0, 4, 0.25d0)

    print *, a%scale, a%count
    print *, b%scale, b%count, b%extra
    if (abs(a%scale - 1.5d0) > 1.0d-12 .or. a%count /= 3) stop 1
    if (abs(b%scale - 2.5d0) > 1.0d-12 .or. b%count /= 4) stop 2
    if (abs(b%extra - 0.25d0) > 1.0d-12) stop 3
    print *, 'PASS'
end program gap_same_name_type_across_modules
