! CODEGEN_CHECK
!
! Source: benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/csrlist/linal.f90
!         (spgemv_csr: `!$omp parallel do default(none) schedule(guided) &`
!          followed by `!$omp& private(...) shared(...)`)
! Production failure: BUILD_FAIL — g++ reports `'x' not specified in enclosing
! 'parallel'` because every `default(none)` pragma lost its continuation
! clauses.
!
! Free-form OpenMP continuation uses the `!$omp&` spelling (F2018 6.2: the
! sentinel's `$` is followed by the continuation marker `&`).  The lexer's
! omp_directive() only accepts `!$omp$` or whitespace after the sentinel, so
! it returned None for `!$omp& ...`; the line then fell into the comment
! branch and was dropped, and the flushed pragma kept only its first physical
! line — leaving `default(none)` with no private/shared clauses, which g++
! rejects.
!
! CHECK: HAS #pragma omp parallel for default(none) schedule(guided) private(i, y_tmp_i) shared(n, a, ia, _do_end_1)
! CHECK: NOT $omp&
program gap_omp_ampersand_continuation_clauses
  implicit none
  integer :: i, n
  real :: y_tmp_i
  real, allocatable :: a(:), ia(:)
  n = 4
  allocate(a(n), ia(n))
  a = 1.0
  ia = 2.0
  !$omp parallel do default(none) schedule(guided) &
  !$omp& private(i, y_tmp_i) shared(n, a, ia)
  do i = 1, n
    y_tmp_i = a(i) + ia(i)
    a(i) = y_tmp_i
  end do
  !$omp end parallel do
  print *, sum(a)
end program gap_omp_ampersand_continuation_clauses
