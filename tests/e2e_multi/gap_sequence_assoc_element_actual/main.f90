! gap_sequence_assoc_element_actual — main
!
! `caller(a, 2, s)` makes `a(2)` the element actual; sequence association
! reads a(2)+a(3)+a(4) = 2+3+4 = 9.
program gap_sequence_assoc_element_actual
    implicit none
    external :: caller
    real(8) :: a(6), s
    integer :: i
    do i = 1, 6
        a(i) = real(i, 8)
    end do
    call caller(a, 2, s)
    print '(A,I0)', 'sum=', nint(s)
    print '(A)', 'PASS'
end program gap_sequence_assoc_element_actual
