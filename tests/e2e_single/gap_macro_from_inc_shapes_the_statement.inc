! Function-like macros that shape the FORTRAN the parser must read.
!
! Mirrors json-fortran's json_macros.inc: brought in by #include, and used
! where the expansion decides what the statement MEANS.  The C++ compiler
! cannot cover for an unexpanded one — what it would have to preprocess is
! Fortran source, which is exactly the text this file is part of.
#define PAIR(N) N, N
#define TWICE(N) (2 * (N))
