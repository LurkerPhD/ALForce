! gap_macro_block_comment_leaks_into_expansion
!
! Source: corpus 023-prima (PRIMA).  Stem ``c/cintrf.f90`` and 61 other
! primitives reported "no output from pipeline" in the full-corpus
! conversion.  The batch is poisoned by ``fortran/common/consts.F90``,
! whose first line includes ``ppf.h``.  There:
!
!     #define PRIMA_MAX_HIST_MEM_MB 300  (slash-star) 1MB > 10^5*DOUBLE (star-slash)
!
! is used as ``MHM = PRIMA_MAX_HIST_MEM_MB * 10**6``.  Translation phase 3
! removes a C block comment from the body of a macro definition (C11 6.4/3;
! flang's Preprocessing.md: "old style C comments are ignored in
! directives and removed from the bodies of macro definitions").  alforce
! keeps the comment text in the replacement list, so the macro expands to
! ``300  (slash-star) 1MB > 10^5*DOUBLE. 100 can be too small.(star-slash)``
! and the prose re-lexes as Fortran: the ``1`` in ``1MB`` is read as an
! INTEGER literal in a variable list, and ``10^5`` / ``100`` become further
! numeric tokens with no exact contiguous source span.  No SourceProgram is
! produced for the file, so consts_mod never exists; every unit that USEs it
! (cintrf included) then reports "unresolved module" and produces no .cpp
! (BUILD_FAIL).
!
! The real block comment lives in the include header, not in this .f90, so
! the Fortran reference builds cleanly: gfortran's -cpp removes the comment
! before the Fortran tokenizer runs.
!
! Fortran:   passes (prints "MHM=300000000 N=300 SUM=45150").
! alforce:   fails — no .cpp produced (the comment body leaks into the
!            replacing text instead of being removed with the comment).
#include "ppf_like.h"

program macro_comment_leak
  implicit none
  integer, parameter :: N   = PRIMA_MAX_HIST_MEM_MB
  integer, parameter :: MHM = PRIMA_MAX_HIST_MEM_MB * 10**6
  integer :: a(N)
  integer :: i
  do i = 1, N
    a(i) = i
  end do
  print '(A,I0,A,I0,A,I0)', 'MHM=', MHM, ' N=', N, ' SUM=', sum(a)
end program macro_comment_leak
