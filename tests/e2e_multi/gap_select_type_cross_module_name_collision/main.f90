program gap_select_type_cross_module_name_collision
    use mod_a, only: a_rat => rat_param
    use mod_b, only: b_rat => rat_param
    use mod_a_out, only: eval_a
    use mod_b_out, only: eval_b
    implicit none
    type(a_rat) :: pa
    type(b_rat) :: pb
    real(8) :: ra, rb

    pa%s6 = 1.0d0
    pa%a1 = 0.25d0
    pb%s6 = 2.0d0
    pb%a1 = 0.5d0
    pb%extra = 0.125d0

    call eval_a(pa, ra)
    call eval_b(pb, rb)

    print *, ra, rb
    if (abs(ra - 1.25d0) > 1.0d-12) stop 1
    if (abs(rb - 2.625d0) > 1.0d-12) stop 2
    print *, 'PASS'
end program gap_select_type_cross_module_name_collision
