! CODEGEN_CHECK
!
! gap_omp_free_format — an OpenMP sentinelled directive must survive into the
! generated C++, not be dropped as a comment.
!
! F2018 6.2: `!$omp` is a sentinel that turns the rest of the line into a
! DIRECTIVE, not a comment.  The free-format lexer's comment branch
! (`src/lexer/lexer.py`, `stripped.startswith("!")`) matched every `!` line,
! so the whole directive disappeared and the generated translation unit had
! no `#pragma omp` at all: the loop that the source asked to be parallel ran
! serially, silently.
!
! The fix carries the directive through as a statement-level node and emits
! it as the C pragma with the mechanically-translated payload
! (`parallel do` -> `parallel for`).  A matching `end ...` directive has no
! C spelling (a C pragma's region ends at the closing brace), so it must be
! OMITTED rather than emitted as `#pragma omp end parallel do`.
!
! CHECK: HAS #pragma omp parallel for reduction(+:acc)
! CHECK: NOT #pragma omp end
program gap_omp_free_format
  implicit none
  integer :: i, n, acc
  n = 10
  acc = 0
  !$omp parallel do reduction(+:acc)
  do i = 1, n
    acc = acc + i
  end do
  !$omp end parallel do
  print *, acc
end program
