! gap_separate_module_proc_use_assoc — driver
!
! Sources `fftfreq`/`rfftfreq` from module separate_proc_mod by USE, ONLY —
! the use-association of a separate module procedure (F2018 15.4.3.2).  The
! bodies live in the submodule (separate_proc_sub.f90), so a correct tool must
! both EXPORT the names from the module and resolve the CALL to the module
! procedure's ABI symbol `F2C_ABI_MODULE(separate_proc_mod, fftfreq)`.
!
! Fortran: builds and prints the frequency tables below, then PASS.
! alforce: 'fftfreq' is PRIVATE or missing in MODULE 'separate_proc_mod' ->
!          builds nothing.
program gap_separate_module_proc_use_assoc
    use separate_proc_mod, only: fftfreq, rfftfreq
    implicit none
    integer :: i
    integer :: a8(8), a9(9), r8(8), r9(9)

    a8 = fftfreq(8)
    a9 = fftfreq(9)
    r8 = rfftfreq(8)
    r9 = rfftfreq(9)

    print '(A,8(I4))', 'fftfreq(8)  =', (a8(i), i = 1, 8)
    print '(A,9(I4))', 'fftfreq(9)  =', (a9(i), i = 1, 9)
    print '(A,8(I4))', 'rfftfreq(8) =', (r8(i), i = 1, 8)
    print '(A,9(I4))', 'rfftfreq(9) =', (r9(i), i = 1, 9)
    print '(A)', 'PASS'
end program gap_separate_module_proc_use_assoc
