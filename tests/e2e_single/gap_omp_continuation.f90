! CODEGEN_CHECK
!
! gap_omp_continuation — a sentinelled directive continued over two physical
! lines must be joined into ONE pragma.
!
! Each continued physical line repeats the sentinel (`!$omp ... &` then
! `!$omp if (...)`), which is the free-form form the test-drive corpus uses
! (`src/testdrive.F90`'s `parallel do ... &` / `if (parallel_)` pair).  The
! sentinel is not part of the payload, so the join must drop BOTH sentinels
! and keep a single payload — emitting two pragmas, or one with the second
! sentinel still in it, would not compile.
!
! CHECK: HAS #pragma omp parallel for if (n > 0)
! CHECK: NOT #pragma omp !$omp
program gap_omp_continuation
  implicit none
  integer :: i, n, acc
  n = 4
  acc = 0
  !$omp parallel do &
  !$omp if (n > 0)
  do i = 1, n
    acc = acc + i
  end do
  print *, acc
end program
